"""Fotos de productos, compartidas entre la web, la app del jefe y la de stock.

Las fotos viven en Vercel Blob y se enlazan con el producto en la tabla
``productos_web_metadata`` con la misma clave que usa la web:
md5(nombre | medida | color), todo en minúsculas y sin espacios en los bordes.
"""
import hashlib
import json
import os
import time
from typing import Dict, Optional, Tuple

from fastapi import HTTPException

from models.db import get_connection, put_connection

MAX_BYTES = 12 * 1024 * 1024


def _token() -> str:
    return os.environ.get("BLOB_READ_WRITE_TOKEN", "")


def _limpio(v) -> str:
    # Igual que lower(trim(x)) de Postgres: trim solo saca espacios.
    return str(v or "").strip(" ").lower()


def clave_web(nombre, medida, color) -> str:
    """La clave con la que la web enlaza foto y producto."""
    texto = "|".join([_limpio(nombre), _limpio(medida), _limpio(color)])
    return hashlib.md5(texto.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------- lectura

_cache: Tuple[float, Dict[str, str]] = (0.0, {})


def mapa_fotos(refrescar: bool = False) -> Dict[str, str]:
    """{clave_web: url de la foto principal}. Se guarda 60 s en memoria."""
    global _cache
    if not refrescar and time.time() - _cache[0] < 60:
        return _cache[1]
    mapa: Dict[str, str] = {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT product_key, image_data FROM productos_web_metadata "
            "WHERE COALESCE(image_data,'') <> '' AND image_data NOT LIKE 'data:%%'"
        )
        mapa = {str(k): str(u) for k, u in cur.fetchall()}
        conn.rollback()
    except Exception:
        conn.rollback()
    finally:
        put_connection(conn)
    _cache = (time.time(), mapa)
    return mapa


def olvidar_cache() -> None:
    global _cache
    _cache = (0.0, {})


def seguir_foto(clave_vieja: str, clave_nueva: str) -> None:
    """Si a un producto le cambian el nombre, la medida o el color, su clave
    cambia y la foto (y lo que la web tenga cargado) quedaría huérfana: se
    copia a la clave nueva. La vieja se deja por si otro producto la usa."""
    if not clave_vieja or clave_vieja == clave_nueva:
        return
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT 1 FROM productos_web_metadata WHERE product_key = %s",
            (clave_nueva,),
        )
        if cur.fetchone():
            conn.rollback()
            return
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name = 'productos_web_metadata' AND column_name <> 'product_key'"
        )
        cols = ", ".join(f'"{c}"' for (c,) in cur.fetchall())
        cur.execute(
            f"INSERT INTO productos_web_metadata (product_key, {cols}) "
            f"SELECT %s, {cols} FROM productos_web_metadata WHERE product_key = %s",
            (clave_nueva, clave_vieja),
        )
        conn.commit()
    except Exception:
        conn.rollback()
    finally:
        put_connection(conn)
    olvidar_cache()


# ---------------------------------------------------------------- subida


def _subir_blob(ruta: str, contenido: bytes, tipo: str) -> str:
    """Sube el archivo a Vercel Blob y devuelve su dirección pública."""
    import requests

    resp = requests.put(
        f"https://blob.vercel-storage.com/{ruta}",
        data=contenido,
        headers={
            "Authorization": f"Bearer {_token()}",
            "x-content-type": tipo,
            "x-add-random-suffix": "0",
            "x-api-version": "7",
        },
        timeout=60,
    )
    if resp.status_code >= 300:
        raise HTTPException(502, f"No se pudo guardar la foto ({resp.status_code})")
    url = resp.json().get("url")
    if not url:
        raise HTTPException(502, "El guardado no devolvió la dirección")
    return url


def puede_subir() -> bool:
    return bool(_token())


def guardar_foto(producto_id: int, contenido: bytes, tipo: Optional[str]) -> str:
    """Guarda la foto como principal del producto y devuelve la dirección.

    Las otras fotos que ya tuviera en la web se conservan (quedan después).
    """
    if not puede_subir():
        raise HTTPException(
            503, "Falta configurar el guardado de fotos (BLOB_READ_WRITE_TOKEN)."
        )
    if not contenido:
        raise HTTPException(400, "La foto llegó vacía")
    if len(contenido) > MAX_BYTES:
        raise HTTPException(400, "La foto es demasiado grande (máx. 12 MB)")
    tipo = tipo or "image/jpeg"
    if not tipo.startswith("image/"):
        raise HTTPException(400, "Eso no es una foto")
    ext = tipo.split("/")[-1].split("+")[0] or "jpg"
    if ext == "jpeg":
        ext = "jpg"

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT nombre, medida, color FROM productos WHERE id = %s", (producto_id,)
        )
        fila = cur.fetchone()
        if not fila:
            raise HTTPException(404, "Producto no encontrado")
        clave = clave_web(*fila)

        # Nombre nuevo cada vez: así los celulares no muestran la foto vieja
        # guardada en memoria.
        url = _subir_blob(
            f"productos/{clave}-{int(time.time())}.{ext}", contenido, tipo
        )

        cur.execute(
            "SELECT images_data FROM productos_web_metadata WHERE product_key = %s",
            (clave,),
        )
        previa = cur.fetchone()
        otras = []
        try:
            otras = [
                u for u in json.loads((previa or [None])[0] or "[]") if u and u != url
            ]
        except Exception:
            otras = []
        todas = json.dumps([url] + otras[:7])
        cur.execute(
            """
            INSERT INTO productos_web_metadata (product_key, image_data,
                                                images_data, updated_at)
            VALUES (%s, %s, %s, now())
            ON CONFLICT (product_key) DO UPDATE
              SET image_data = EXCLUDED.image_data,
                  images_data = EXCLUDED.images_data,
                  updated_at = now()
            """,
            (clave, url, todas),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        put_connection(conn)
    olvidar_cache()
    return url
