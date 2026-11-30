"""Con qué precio se imprimió el último cartel de cada producto.

Sirve para avisar qué carteles quedaron viejos cuando cambia un precio.
La clave es nombre + material + medida + color (igual en los 5 locales).
"""
from __future__ import annotations

import logging
import unicodedata
from typing import Dict, Iterable, Optional, Tuple

from models.db import get_connection, put_connection

logger = logging.getLogger(__name__)


def _norm(t) -> str:
    s = unicodedata.normalize("NFKD", str(t or "").strip().lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def clave(p: dict) -> str:
    return "|".join(_norm(p.get(k)) for k in ("nombre", "material", "medida", "color"))


def _ensure(cur) -> None:
    cur.execute(
        "CREATE TABLE IF NOT EXISTS carteles_impresos ("
        " clave TEXT PRIMARY KEY,"
        " precio_lista NUMERIC,"
        " precio_contado NUMERIC,"
        " impreso_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,"
        " usuario TEXT)"
    )


def leer() -> Dict[str, Tuple[int, Optional[int], str]]:
    """{clave: (precio_lista, precio_contado o None, fecha dd/mm)}; {} si falla."""
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        _ensure(cur)
        conn.commit()
        cur.execute(
            "SELECT clave, precio_lista, precio_contado, impreso_at FROM carteles_impresos"
        )
        out = {}
        for k, lista, contado, fecha in cur.fetchall():
            out[k] = (
                int(float(lista or 0)),
                int(float(contado)) if contado is not None else None,
                fecha.strftime("%d/%m") if fecha else "",
            )
        return out
    except Exception as exc:
        logger.warning("No se pudieron leer los carteles impresos: %s", exc)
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


def registrar(
    filas: Iterable[Tuple[str, int, Optional[int]]], usuario: str = ""
) -> int:
    """Anota (clave, precio_lista, precio_contado) de los carteles recién impresos."""
    filas = list(filas)
    if not filas:
        return 0
    conn = None
    try:
        conn = get_connection()
        cur = conn.cursor()
        _ensure(cur)
        for k, lista, contado in filas:
            cur.execute(
                "INSERT INTO carteles_impresos (clave, precio_lista, precio_contado, impreso_at, usuario)"
                " VALUES (%s,%s,%s,CURRENT_TIMESTAMP,%s)"
                " ON CONFLICT (clave) DO UPDATE SET precio_lista=EXCLUDED.precio_lista,"
                " precio_contado=EXCLUDED.precio_contado, impreso_at=CURRENT_TIMESTAMP,"
                " usuario=EXCLUDED.usuario",
                (
                    k,
                    int(lista),
                    contado if contado is None else int(contado),
                    usuario or "",
                ),
            )
        conn.commit()
        return len(filas)
    except Exception as exc:
        logger.warning("No se pudieron anotar los carteles impresos: %s", exc)
        try:
            if conn is not None:
                conn.rollback()
        except Exception:
            pass
        return 0
    finally:
        if conn is not None:
            try:
                put_connection(conn)
            except Exception:
                pass


def estado(actual: Tuple[int, Optional[int]], impreso) -> str:
    """ "Nunca", "Al día" o "Reimprimir" comparando el cartel de hoy con el impreso."""
    if not impreso:
        return "Nunca"
    lista, contado = actual
    if int(impreso[0]) == int(lista) and impreso[1] == contado:
        return "Al día"
    return "Reimprimir"
