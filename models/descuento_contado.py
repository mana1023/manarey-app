"""Descuento por pago contado (efectivo, QR / transferencia y débito).

Desde noviembre 2026 el precio de la app es el de lista (tarjeta de crédito,
3 cuotas sin interés). Los productos marcados llevan un descuento cuando se
pagan con un medio "contado":

- ``desc_contado_pct``: porcentaje (10 = 10%) sobre el precio de lista.
- ``desc_contado_monto``: monto fijo por unidad (ej. ventiladores: $10.000).

El importe con descuento de cada grupo se redondea al mil, igual que los
flyers (lista $183.000 -> contado $165.000).
"""
from __future__ import annotations

import logging
import math
import unicodedata
from typing import Dict, Iterable, List, Tuple

from models.db import get_connection, put_connection

logger = logging.getLogger(__name__)

PCT_POR_DEFECTO = 10

# Medios que llevan descuento (normalizados: minúsculas y sin acentos).
_METODOS_CONTADO = {
    "efectivo",
    "qr / transferencia",
    "qr/transferencia",
    "qr",
    "transferencia",
    "tarjeta de debito",
    "debito",
}


def _norm(texto: str) -> str:
    s = unicodedata.normalize("NFKD", (texto or "").strip().lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def es_metodo_contado(metodo: str) -> bool:
    return _norm(metodo) in _METODOS_CONTADO


def todos_contado(metodos: Iterable[str]) -> bool:
    """True si hay al menos un método y todos son contado."""
    lista = [m for m in metodos if (m or "").strip()]
    return bool(lista) and all(es_metodo_contado(m) for m in lista)


def redondear_mil(valor: float) -> int:
    """Redondea al mil más cercano (la mitad para arriba)."""
    return int(math.floor(float(valor) / 1000.0 + 0.5) * 1000)


def item_tiene_descuento(item: dict) -> bool:
    return (
        float(item.get("desc_contado_pct") or 0) > 0
        or float(item.get("desc_contado_monto") or 0) > 0
    )


JUEGO = 6  # las sillas se venden por juego de 6
TOPE_JUEGO = 0.05  # el juego puede ser hasta 5% más barato que 6 sueltas


def _qty_precio(it: dict) -> Tuple[int, int]:
    try:
        return int(it.get("cantidad") or 0), int(float(it.get("precio_unitario") or 0))
    except Exception:
        return 0, 0


def descuento_juego_item(it: dict) -> int:
    """Lo que baja una línea por llevar juegos completos de 6.

    ``precio_juego`` es el precio de 6 juntas (ej. sillas: $34.000 c/u,
    6 por $200.000). Por cada 6 se cobra el precio del juego; las que
    sobran, sueltas.
    """
    qty, precio = _qty_precio(it)
    juego = _juego_vigente(it)
    if qty < JUEGO or not juego:
        return 0
    return (qty // JUEGO) * (precio * JUEGO - juego)


def _juego_vigente(it: dict) -> int:
    """Precio del juego de 6 si sirve; 0 si no hay o quedó viejo.

    Si el precio por unidad cambió mucho y el del juego no, no se usa
    (mejor cobrar 6 sueltas que regalar plata).
    """
    _qty, precio = _qty_precio(it)
    juego = int(float(it.get("precio_juego") or 0))
    if precio <= 0 or juego <= 0 or juego > precio * JUEGO:
        return 0
    if juego < precio * JUEGO * (1 - TOPE_JUEGO):
        return 0
    return juego


def descuento_juego(items: List[dict]) -> int:
    return int(sum(descuento_juego_item(it) for it in items or []))


def _base_item(it: dict) -> int:
    """Total de la línea ya con el precio de juego aplicado."""
    qty, precio = _qty_precio(it)
    if qty <= 0 or precio <= 0:
        return 0
    return qty * precio - descuento_juego_item(it)


def calcular_descuento(items: List[dict]) -> int:
    """Descuento contado total para los items del carrito.

    Cada item: ``cantidad``, ``precio_unitario`` y opcionalmente
    ``desc_contado_pct`` / ``desc_contado_monto`` / ``precio_juego``. El
    porcentaje se aplica sobre el total de la línea ya con precio de juego;
    se agrupa por porcentaje y el total de cada grupo se redondea al mil.
    """
    grupos: Dict[float, int] = {}
    fijo = 0
    for it in items or []:
        qty, precio = _qty_precio(it)
        if qty <= 0 or precio <= 0:
            continue
        monto = float(it.get("desc_contado_monto") or 0)
        pct = float(it.get("desc_contado_pct") or 0)
        if monto > 0:
            fijo += qty * int(min(monto, precio))
        elif pct > 0:
            juego = _juego_vigente(it)
            juego_contado = int(float(it.get("precio_juego_contado") or 0))
            if juego and 0 < juego_contado < juego and qty >= JUEGO:
                # Juegos completos al precio de contado del flyer; las sueltas, al 10%.
                n = qty // JUEGO
                fijo += n * (juego - juego_contado)
                grupos[pct] = grupos.get(pct, 0) + (qty - n * JUEGO) * precio
            else:
                grupos[pct] = grupos.get(pct, 0) + _base_item(it)
    desc = fijo
    for pct, sub in grupos.items():
        con_desc = redondear_mil(sub * (1 - pct / 100.0))
        desc += max(0, sub - con_desc)
    return int(desc)


def subtotal_con_descuento(items: List[dict]) -> int:
    """Suma (con precio de juego) de los items que llevan descuento contado."""
    return int(sum(_base_item(it) for it in items or [] if item_tiene_descuento(it)))


def descuento_por_pagos(
    items: List[dict], subtotal: int, metodos: List[str], montos: List[int]
) -> int:
    """Descuento contado cuando el cliente paga con uno o varios medios.

    El descuento es por producto: solo baja el precio de los productos que
    quedan cubiertos por la parte que se paga en contado.

    ``subtotal``: total de productos ya con precio de juego aplicado.
    ``metodos``: en orden; el último se lleva el resto.
    ``montos``: lo que el vendedor escribió para cada método menos el último.

    - Todo contado: descuento completo.
    - El resto es contado: lo que se paga con otros medios (a precio de lista)
      cubre primero los productos SIN descuento; lo que queda con descuento
      lo cubre el contado.
    - El resto NO es contado: lo pagado en contado cubre primero los productos
      con descuento, a su precio de contado.
    """
    completo = calcular_descuento(items)
    elegible = subtotal_con_descuento(items)
    metodos = [m or "" for m in metodos]
    if completo <= 0 or elegible <= 0 or not metodos:
        return 0
    if all(es_metodo_contado(m) for m in metodos):
        return completo
    if not any(es_metodo_contado(m) for m in metodos):
        return 0
    montos = [max(0, int(m or 0)) for m in montos][: len(metodos) - 1]
    explicitos = list(zip(metodos[:-1], montos))
    if es_metodo_contado(metodos[-1]):
        otros = sum(m for met, m in explicitos if not es_metodo_contado(met))
        cubierto = min(elegible, max(0, int(subtotal) - otros))
        fraccion = cubierto / elegible
    else:
        contado = sum(m for met, m in explicitos if es_metodo_contado(met))
        precio_contado = elegible - completo
        fraccion = 1.0 if precio_contado <= 0 else min(1.0, contado / precio_contado)
    return int(round(completo * fraccion))


def get_flags(
    ids: Iterable[int], lanzar: bool = False
) -> Dict[int, Tuple[float, float]]:
    """{producto_id: (pct, monto)} solo de los productos con descuento.

    Si la columna todavía no existe o falla la consulta devuelve {} (sin
    descuento automático, la venta sigue funcionando).
    """
    ids = sorted({int(i) for i in ids if i})
    if not ids:
        return {}
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT id, COALESCE(desc_contado_pct,0), COALESCE(desc_contado_monto,0) "
            "FROM productos WHERE id = ANY(%s) "
            "AND (COALESCE(desc_contado_pct,0) > 0 OR COALESCE(desc_contado_monto,0) > 0)",
            (ids,),
        )
        return {int(r[0]): (float(r[1] or 0), float(r[2] or 0)) for r in cur.fetchall()}
    except Exception as exc:
        logger.warning("No se pudo leer descuento contado: %s", exc)
        try:
            if conn is not None:
                conn.rollback()
        except Exception:
            pass
        if lanzar:
            raise
        return {}
    finally:
        if conn is not None:
            try:
                put_connection(conn)
            except Exception:
                pass


def clave_producto(nombre, medida, fabricante, material="") -> tuple:
    """Identidad para heredar la marca: mismo nombre, material, medida y fabricante.

    El color no cuenta: cuando en un local se crea un color nuevo o se
    replica un producto a los otros locales, la ficha nueva nace sin marca.
    El material sí: "cucheta" de pino y "cucheta" de caño son otra cosa.
    """
    return (_norm(nombre), _norm(material), _norm(medida), _norm(fabricante))


def get_flags_por_clave() -> Dict[tuple, Tuple[float, float]]:
    """{clave_producto: (pct, monto)} de todo lo marcado."""
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT nombre, COALESCE(medida,''), COALESCE(fabricante,''), "
            "COALESCE(material,''), "
            "MAX(COALESCE(desc_contado_pct,0)), MAX(COALESCE(desc_contado_monto,0)) "
            "FROM productos "
            "WHERE COALESCE(desc_contado_pct,0) > 0 OR COALESCE(desc_contado_monto,0) > 0 "
            "GROUP BY 1,2,3,4"
        )
        out: Dict[tuple, Tuple[float, float]] = {}
        for nom, med, fab, mat, pct, monto in cur.fetchall():
            key = clave_producto(nom, med, fab, mat)
            prev = out.get(key, (0.0, 0.0))
            out[key] = (max(prev[0], float(pct or 0)), max(prev[1], float(monto or 0)))
        return out
    except Exception as exc:
        logger.warning("No se pudo leer descuento contado por producto: %s", exc)
        try:
            if conn is not None:
                conn.rollback()
        except Exception:
            pass
        return {}
    finally:
        if conn is not None:
            try:
                put_connection(conn)
            except Exception:
                pass


def get_precios_juego(ids: Iterable[int]) -> Dict[int, Tuple[float, float]]:
    """{producto_id: (precio juego de 6, precio juego de 6 en contado)}."""
    ids = sorted({int(i) for i in ids if i})
    if not ids:
        return {}
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        cur.execute(
            "SELECT id, precio_juego, COALESCE(precio_juego_contado,0) FROM productos "
            "WHERE id = ANY(%s) AND COALESCE(precio_juego,0) > 0",
            (ids,),
        )
        return {int(r[0]): (float(r[1] or 0), float(r[2] or 0)) for r in cur.fetchall()}
    except Exception as exc:
        logger.warning("No se pudo leer precio de juego: %s", exc)
        try:
            if conn is not None:
                conn.rollback()
        except Exception:
            pass
        return {}
    finally:
        if conn is not None:
            try:
                put_connection(conn)
            except Exception:
                pass


def aplicar_flags(productos: List[dict]) -> bool:
    """Agrega desc_contado_pct / desc_contado_monto a cada dict de producto.

    Primero por id; si la ficha no está marcada pero hay otra con el mismo
    nombre, material, medida y fabricante que sí, hereda esa marca.
    """
    if not productos:
        return True
    try:
        flags = get_flags((p.get("id") for p in productos), lanzar=True)
    except Exception:
        # Sin conexión: se marcan para que la caja avise que el descuento
        # no se aplica solo.
        for p in productos:
            p["_sin_datos_descuento"] = True
            p.setdefault("desc_contado_pct", 0.0)
            p.setdefault("desc_contado_monto", 0.0)
            p.setdefault("precio_juego", 0.0)
            p.setdefault("precio_juego_contado", 0.0)
        return False
    por_clave = get_flags_por_clave() if len(flags) < len(productos) else {}
    for p in productos:
        pct, monto = flags.get(int(p.get("id") or 0), (0.0, 0.0))
        if pct <= 0 and monto <= 0 and por_clave:
            pct, monto = por_clave.get(
                clave_producto(
                    p.get("nombre"),
                    p.get("medida"),
                    p.get("fabricante"),
                    p.get("material"),
                ),
                (0.0, 0.0),
            )
        p["desc_contado_pct"] = pct
        p["desc_contado_monto"] = monto
    juegos = get_precios_juego(p.get("id") for p in productos)
    for p in productos:
        jg, jc = juegos.get(int(p.get("id") or 0), (0.0, 0.0))
        p["precio_juego"] = jg
        p["precio_juego_contado"] = jc
        p.pop("_sin_datos_descuento", None)
    return True


def set_marca(producto_id: int, activo: bool, monto: float = 0) -> int:
    """Prende o apaga el descuento contado de un producto en todos los locales.

    Se aplica a todas las fichas con el mismo nombre, material, medida y
    fabricante (la misma regla con la que heredan la marca). Si ``monto`` > 0
    queda como descuento fijo por unidad; si no, 10%. Devuelve filas tocadas.
    """
    pct = 0 if (not activo or monto > 0) else PCT_POR_DEFECTO
    monto = float(monto or 0) if activo else 0
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE productos q SET desc_contado_pct=%s, desc_contado_monto=%s "
            "FROM productos p WHERE p.id=%s "
            "AND LOWER(TRIM(q.nombre))=LOWER(TRIM(p.nombre)) "
            "AND LOWER(TRIM(COALESCE(q.material,'')))=LOWER(TRIM(COALESCE(p.material,''))) "
            "AND LOWER(TRIM(COALESCE(q.medida,'')))=LOWER(TRIM(COALESCE(p.medida,''))) "
            "AND LOWER(TRIM(COALESCE(q.fabricante,'')))=LOWER(TRIM(COALESCE(p.fabricante,'')))",
            (pct, monto, int(producto_id)),
        )
        n = cur.rowcount
        conn.commit()
        return int(n or 0)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            put_connection(conn)
        except Exception:
            pass


def set_precio_juego(producto_id: int, juego: float, juego_contado: float) -> int:
    """Guarda el precio del juego de 6 (tarjeta y contado) en todos los locales.

    Mismo criterio que ``set_marca``: todas las fichas con igual nombre,
    material, medida y fabricante. 0 lo borra. Devuelve filas tocadas.
    """
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE productos q SET precio_juego=%s, precio_juego_contado=%s "
            "FROM productos p WHERE p.id=%s "
            "AND LOWER(TRIM(q.nombre))=LOWER(TRIM(p.nombre)) "
            "AND LOWER(TRIM(COALESCE(q.material,'')))=LOWER(TRIM(COALESCE(p.material,''))) "
            "AND LOWER(TRIM(COALESCE(q.medida,'')))=LOWER(TRIM(COALESCE(p.medida,''))) "
            "AND LOWER(TRIM(COALESCE(q.fabricante,'')))=LOWER(TRIM(COALESCE(p.fabricante,'')))",
            (float(juego or 0), float(juego_contado or 0), int(producto_id)),
        )
        n = cur.rowcount
        conn.commit()
        return int(n or 0)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            put_connection(conn)
        except Exception:
            pass


def problema_juego(precio: float, juego: float, juego_contado: float) -> str:
    """Texto del problema si el precio de juego no se va a poder usar; "" si está bien."""
    precio, juego, juego_contado = (
        float(precio or 0),
        float(juego or 0),
        float(juego_contado or 0),
    )
    if juego <= 0:
        return ""
    seis = precio * JUEGO
    if juego > seis:
        return "El juego de 6 sale más caro que 6 sueltas."
    if juego < seis * (1 - TOPE_JUEGO):
        return (
            "El juego de 6 es más de 5% más barato que 6 sueltas: la caja no lo va "
            "a usar (pensado para cuando el precio quedó viejo)."
        )
    if juego_contado and juego_contado >= juego:
        return "El precio de contado del juego tiene que ser menor que el de tarjeta."
    return ""


def ensure_schema(conn) -> None:
    """Agrega las columnas a productos (idempotente). Lo corre el admin."""
    cur = conn.cursor()
    cur.execute(
        "ALTER TABLE productos ADD COLUMN IF NOT EXISTS desc_contado_pct NUMERIC DEFAULT 0"
    )
    cur.execute(
        "ALTER TABLE productos ADD COLUMN IF NOT EXISTS desc_contado_monto NUMERIC DEFAULT 0"
    )
    cur.execute(
        "ALTER TABLE productos ADD COLUMN IF NOT EXISTS precio_juego NUMERIC DEFAULT 0"
    )
    cur.execute(
        "ALTER TABLE productos ADD COLUMN IF NOT EXISTS precio_juego_contado NUMERIC DEFAULT 0"
    )


def etiqueta_descuento(items: List[dict]) -> str:
    """Cómo se nombra el descuento contado del carrito, sin decir cuánta plata es.

    "10%"; "$10.000 c/u" (ventiladores, reposeras); o los dos juntos.
    """
    pcts = sorted({float(it.get("desc_contado_pct") or 0) for it in items or []
                   if float(it.get("desc_contado_monto") or 0) <= 0
                   and float(it.get("desc_contado_pct") or 0) > 0})  # fmt: skip
    montos = sorted({float(it.get("desc_contado_monto") or 0) for it in items or []
                     if float(it.get("desc_contado_monto") or 0) > 0})  # fmt: skip
    partes = [f"{int(p) if float(p).is_integer() else p}%" for p in pcts]
    partes += ["$" + format(int(m), ",").replace(",", ".") + " c/u" for m in montos]
    return " + ".join(partes)
