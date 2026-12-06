"""Boletas que arman en el celular (app Manarey Stock) y se imprimen en la PC.

El vendedor arma la boleta en el celular (productos, cantidades y datos del
cliente) y la manda a la compu de SU local. La venta la registra la PC desde
"Emitir Boleta", como siempre: ahí se elige cómo paga, se descuenta el stock
y se imprime. Así hay una sola forma de vender y la caja no se descuadra.

Estados:
    pendiente  la mandó el celular, ninguna compu la abrió todavía
    abierta    una compu la cargó en "Emitir Boleta"
    emitida    se registró la venta (queda el número de venta)
    anulada    la borraron (desde el celular o desde la PC)

Lo usan el servidor (api/stock_app.py) y el programa de la PC
(views/boletas_celular_view.py), con la misma base.
"""
import json
import logging
import unicodedata
from typing import Dict, List, Optional

from models.db import get_connection, put_connection

logger = logging.getLogger(__name__)

ESTADOS = ("pendiente", "abierta", "emitida", "anulada")
MAX_ITEMS = 60
MAX_CANTIDAD = 99

_TABLA_LISTA = False

_COLUMNAS = (
    "id, creada, local, usuario, cliente, nota, items, total, total_contado, "
    "estado, abierta_en, abierta_por, venta_id"
)


def clave_local(local: str) -> str:
    """'Estación ' -> 'estacion' (para comparar locales sin tildes ni espacios)."""
    s = unicodedata.normalize("NFKD", str(local or "")).encode("ascii", "ignore")
    return " ".join(s.decode("ascii").lower().split())


def asegurar_tabla(cur) -> None:
    global _TABLA_LISTA
    if _TABLA_LISTA:
        return
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS boletas_celular (
            id SERIAL PRIMARY KEY,
            creada TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            local TEXT NOT NULL,
            local_clave TEXT NOT NULL,
            usuario TEXT,
            cliente JSONB NOT NULL DEFAULT '{}'::jsonb,
            nota TEXT,
            items JSONB NOT NULL,
            total NUMERIC NOT NULL DEFAULT 0,
            total_contado NUMERIC NOT NULL DEFAULT 0,
            estado TEXT NOT NULL DEFAULT 'pendiente',
            abierta_en TIMESTAMPTZ,
            abierta_por TEXT,
            venta_id INTEGER,
            actualizada TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
        """
    )
    cur.execute(
        "CREATE INDEX IF NOT EXISTS boletas_celular_local_estado "
        "ON boletas_celular (local_clave, estado, creada)"
    )
    _TABLA_LISTA = True


def _ejecutar(fn):
    conn = get_connection()
    try:
        cur = conn.cursor()
        asegurar_tabla(cur)
        out = fn(cur)
        conn.commit()
        return out
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        put_connection(conn)


def _json(v):
    if v is None:
        return None
    if isinstance(v, (dict, list)):
        return v
    try:
        return json.loads(v)
    except Exception:
        return None


def _num(v) -> float:
    try:
        f = float(v or 0)
    except (TypeError, ValueError):
        return 0
    return int(f) if f.is_integer() else round(f, 2)


def _a_dict(r) -> dict:
    return {
        "id": int(r[0]),
        "creada": r[1].isoformat() if hasattr(r[1], "isoformat") else str(r[1] or ""),
        "local": r[2] or "",
        "usuario": r[3] or "",
        "cliente": _json(r[4]) or {},
        "nota": r[5] or "",
        "items": _json(r[6]) or [],
        "total": _num(r[7]),
        "total_contado": _num(r[8]),
        "estado": r[9] or "pendiente",
        "abierta_en": r[10].isoformat() if hasattr(r[10], "isoformat") else None,
        "abierta_por": r[11] or "",
        "venta_id": int(r[12]) if r[12] is not None else None,
    }


def precio_contado(precio: float, pct: float, monto: float) -> int:
    """Igual que la app y la PC: monto fijo, o % redondeado al mil."""
    precio = float(precio or 0)
    if float(monto or 0) > 0:
        return int(round(precio - float(monto)))
    if float(pct or 0) > 0:
        return int(round(precio * (1 - float(pct) / 100) / 1000)) * 1000
    return int(round(precio))


def _texto(v, largo: int) -> str:
    return " ".join(str(v or "").split())[:largo]


def limpiar_cliente(datos) -> dict:
    datos = datos if isinstance(datos, dict) else {}
    return {
        "nombre": _texto(datos.get("nombre"), 80),
        "telefono": _texto(datos.get("telefono"), 40),
        "calle": _texto(datos.get("calle"), 80),
        "numero": _texto(datos.get("numero"), 20),
        "localidad": _texto(datos.get("localidad"), 60),
    }


# ---------------------------------------------------------------------------
# Desde el celular (servidor)
# ---------------------------------------------------------------------------


def crear(
    local: str, usuario: str, items: List[dict], cliente: dict, nota: str
) -> dict:
    """Guarda la boleta. ``items`` = [{"id", "cantidad"}]: los precios y nombres
    se leen de la base (no se confía en lo que manda el celular)."""
    pedidos: Dict[int, int] = {}
    for it in items or []:
        try:
            pid = int(it.get("id"))
            cant = int(it.get("cantidad"))
        except (TypeError, ValueError, AttributeError):
            raise ValueError("Hay un producto mal cargado en la boleta.")
        if cant <= 0:
            continue
        pedidos[pid] = min(MAX_CANTIDAD, pedidos.get(pid, 0) + cant)
    if not pedidos:
        raise ValueError("La boleta está vacía.")
    if len(pedidos) > MAX_ITEMS:
        raise ValueError(f"Máximo {MAX_ITEMS} productos por boleta.")

    def hacer(cur):
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_name='productos'"
        )
        cols = {r[0] for r in cur.fetchall()}
        desc = (
            "COALESCE(desc_contado_pct,0), COALESCE(desc_contado_monto,0)"
            if {"desc_contado_pct", "desc_contado_monto"} <= cols
            else "0, 0"
        )
        cur.execute(
            "SELECT id, TRIM(nombre), COALESCE(medida,''), COALESCE(color,''), "
            "COALESCE(material,''), COALESCE(fabricante,''), COALESCE(local,''), "
            f"COALESCE(precio_venta,0), {desc}, COALESCE(cantidad,0) "
            "FROM productos WHERE id = ANY(%s)",
            (list(pedidos),),
        )
        filas = {int(r[0]): r for r in cur.fetchall()}
        faltan = [pid for pid in pedidos if pid not in filas]
        if faltan:
            raise LookupError(
                "Uno de los productos ya no existe. Actualizá la lista y armala de nuevo."
            )
        lista = []
        total = 0
        total_contado = 0
        for pid, cant in pedidos.items():
            r = filas[pid]
            precio = float(r[7] or 0)
            contado = precio_contado(precio, r[8], r[9])
            total += precio * cant
            total_contado += contado * cant
            lista.append(
                {
                    "producto_id": pid,
                    "cantidad": cant,
                    "nombre": r[1] or "",
                    "medida": r[2],
                    "color": r[3],
                    "material": r[4],
                    "fabricante": r[5],
                    "local": r[6],
                    "precio": _num(precio),
                    "precio_contado": contado,
                    "stock": int(r[10] or 0),
                }
            )
        cur.execute(
            "INSERT INTO boletas_celular (local, local_clave, usuario, cliente, nota, "
            "items, total, total_contado) VALUES (%s,%s,%s,%s,%s,%s,%s,%s) "
            f"RETURNING {_COLUMNAS}",
            (
                local,
                clave_local(local),
                _texto(usuario, 60),
                json.dumps(limpiar_cliente(cliente), ensure_ascii=False),
                _texto(nota, 300),
                json.dumps(lista, ensure_ascii=False),
                total,
                total_contado,
            ),
        )
        return _a_dict(cur.fetchone())

    return _ejecutar(hacer)


def del_local(local: Optional[str], limite: int = 40) -> List[dict]:
    """Las últimas boletas de un local (None = de todos), la más nueva primero."""

    def hacer(cur):
        if local:
            cur.execute(
                f"SELECT {_COLUMNAS} FROM boletas_celular WHERE local_clave=%s "
                "AND creada >= NOW() - INTERVAL '30 days' ORDER BY id DESC LIMIT %s",
                (clave_local(local), int(limite)),
            )
        else:
            cur.execute(
                f"SELECT {_COLUMNAS} FROM boletas_celular "
                "WHERE creada >= NOW() - INTERVAL '30 days' ORDER BY id DESC LIMIT %s",
                (int(limite),),
            )
        return [_a_dict(r) for r in cur.fetchall()]

    return _ejecutar(hacer)


def una(bid: int) -> Optional[dict]:
    def hacer(cur):
        cur.execute(f"SELECT {_COLUMNAS} FROM boletas_celular WHERE id=%s", (int(bid),))
        r = cur.fetchone()
        return _a_dict(r) if r else None

    return _ejecutar(hacer)


def anular(bid: int, quien: str, local: Optional[str] = None) -> Optional[dict]:
    """Anula una boleta que todavía no se emitió. ``local`` = solo si es de ese
    local (para que un local no borre las de otro). Devuelve None si no se pudo."""

    def hacer(cur):
        extra = ""
        params: list = [_texto(quien, 60), int(bid)]
        if local:
            extra = " AND local_clave=%s"
            params.append(clave_local(local))
        cur.execute(
            "UPDATE boletas_celular SET estado='anulada', actualizada=NOW(), "
            "abierta_por=COALESCE(abierta_por, %s) "
            f"WHERE id=%s AND estado IN ('pendiente','abierta'){extra} "
            f"RETURNING {_COLUMNAS}",
            tuple(params),
        )
        r = cur.fetchone()
        return _a_dict(r) if r else None

    return _ejecutar(hacer)


# ---------------------------------------------------------------------------
# Desde la PC del local
# ---------------------------------------------------------------------------


def por_abrir(local: str, dias: int = 3) -> List[dict]:
    """Las que llegaron a ese local y todavía no se emitieron (la más vieja primero)."""

    def hacer(cur):
        cur.execute(
            f"SELECT {_COLUMNAS} FROM boletas_celular WHERE local_clave=%s "
            "AND estado IN ('pendiente','abierta') "
            "AND creada >= NOW() - (%s || ' days')::interval ORDER BY id",
            (clave_local(local), str(int(dias))),
        )
        return [_a_dict(r) for r in cur.fetchall()]

    return _ejecutar(hacer)


def abrir(bid: int, quien: str) -> Optional[dict]:
    """La marca como abierta en esta PC. None si ya se emitió o se anuló."""

    def hacer(cur):
        cur.execute(
            "UPDATE boletas_celular SET estado='abierta', abierta_en=NOW(), "
            "abierta_por=%s, actualizada=NOW() "
            "WHERE id=%s AND estado IN ('pendiente','abierta') "
            f"RETURNING {_COLUMNAS}",
            (_texto(quien, 60), int(bid)),
        )
        r = cur.fetchone()
        return _a_dict(r) if r else None

    return _ejecutar(hacer)


def marcar_emitida(bid: int, venta_id: Optional[int]) -> None:
    def hacer(cur):
        cur.execute(
            "UPDATE boletas_celular SET estado='emitida', venta_id=%s, actualizada=NOW() "
            "WHERE id=%s AND estado IN ('pendiente','abierta')",
            (int(venta_id) if venta_id else None, int(bid)),
        )

    _ejecutar(hacer)
