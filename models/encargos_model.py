"""Encargos: productos vendidos sin stock, pendientes de mercadería.

Cómo se marca y cómo se cierra un encargo
-----------------------------------------
* Un encargo es UNA LÍNEA de ``detalle_ventas`` con ``encargado = 1``. Si la boleta
  tenía 3 unidades y solo había 1 en stock, la venta guarda dos líneas: 1 normal y 2
  de encargo (mismo producto y precio, así el subtotal sigue cerrando).
* ``encargo_estado`` recorre: ``pendiente`` (se vendió, falta mercadería) ->
  ``ingresado`` (entró stock suficiente; queda reservado para ese cliente y el producto
  sale resaltado y primero en Gestión de stock) -> ``entregado`` (se le entregó al
  cliente; recién ahí se descuenta el stock) o ``cancelado`` (se canceló la venta o se
  devolvió el producto).
* Al vender NO se descuenta stock de la línea de encargo (no existe). El stock se
  descuenta cuando se entrega, por el mismo camino de siempre: envío
  (``marcar_entrega``), seña (``completar_pago_sena``) o retiro en el local
  (``ventas_model.entregar_encargo``).
* ``sincronizar_ingresos`` es quien pasa ``pendiente <-> ingresado``: mira el stock real
  del producto (menos lo que ya tienen reservado señas y envíos normales) y lo reparte
  por orden de venta (el encargo más viejo se cubre primero). Se llama al cargar la
  vista de stock y al abrir el diálogo de encargos, así no hace falta enganchar cada
  lugar donde puede entrar mercadería.
* La caja no se toca: el cobro de la venta sigue su camino habitual (completo, seña o
  domicilio); un encargo solo cambia cuándo sale el stock.
"""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from models.db import get_connection as get_conn
from models.db import is_postgres
from models.db import put_connection as put_conn

logger = logging.getLogger(__name__)

ESTADOS_ABIERTOS = ("pendiente", "ingresado")
_SQL_ABIERTOS = "('pendiente','ingresado')"

# Columnas nuevas de detalle_ventas (nombre -> tipo). Todas opcionales: las líneas
# normales las dejan en NULL / 0 y se comportan exactamente como antes.
_COLUMNAS = {
    "encargado": "INTEGER DEFAULT 0",
    "encargo_estado": "TEXT",
    "encargo_ingreso_fecha": "TIMESTAMP",
    "encargo_cierre_fecha": "TIMESTAMP",
}

_SCHEMA_OK: Optional[bool] = None


def _ph() -> str:
    return "%s" if is_postgres() else "?"


def _now_local() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ── Esquema ──────────────────────────────────────────────────────────────────


def schema_ok() -> bool:
    """True si ya se verificó (en este proceso) que las columnas existen."""
    return _SCHEMA_OK is True


def _detalle_columns(cur) -> set:
    if is_postgres():
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'detalle_ventas'"
        )
        return {r[0] for r in cur.fetchall()}
    cur.execute("PRAGMA table_info(detalle_ventas)")
    return {r[1] for r in cur.fetchall()}


def ensure_encargos_schema() -> Tuple[bool, str]:
    """Agrega las columnas de encargo a detalle_ventas si faltan (idempotente).

    Es el mismo mecanismo que usa el resto de la app (``ensure_*_schema``) y el mismo
    cambio que describe ``migrations/0003_encargos_sin_stock.py``. En el uso normal
    solo hace UNA consulta de lectura por arranque; el ALTER (con ``lock_timeout`` para
    no trabar las ventas en curso) corre una única vez, la primera.
    """
    global _SCHEMA_OK
    if _SCHEMA_OK is True:
        return True, "OK"
    conn = None
    try:
        conn = get_conn()
        cur = conn.cursor()
        faltan = [c for c in _COLUMNAS if c not in _detalle_columns(cur)]
        if faltan:
            if is_postgres():
                cur.execute("SET LOCAL lock_timeout = '4s'")
                for col in faltan:
                    cur.execute(
                        f"ALTER TABLE detalle_ventas ADD COLUMN IF NOT EXISTS "
                        f"{col} {_COLUMNAS[col]}"
                    )
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_detalle_ventas_encargo_abierto "
                    "ON detalle_ventas (encargo_estado) "
                    "WHERE encargo_estado IN ('pendiente','ingresado')"
                )
            else:
                for col in faltan:
                    cur.execute(
                        f"ALTER TABLE detalle_ventas ADD COLUMN {col} {_COLUMNAS[col]}"
                    )
            conn.commit()
        _SCHEMA_OK = True
        return True, "OK"
    except Exception as e:
        logger.exception("No se pudo asegurar el esquema de encargos")
        try:
            if conn:
                conn.rollback()
        except Exception:
            pass
        _SCHEMA_OK = False
        return False, str(e)
    finally:
        if conn is not None:
            try:
                put_conn(conn)
            except Exception:
                pass


# ── Alta (usado por ventas_model al registrar la venta) ──────────────────────


def units_encargo_for_item(item: Dict, local: str) -> int:
    """Cuántas unidades del item se venden como encargo.

    Solo aplica a productos sueltos del stock del propio local: los combos y el stock
    de otro local siguen el camino de siempre (la boleta sigue bloqueándolos sin stock).
    """
    try:
        if int(item.get("is_combo") or 0) == 1:
            return 0
        stock_local = (item.get("stock_local") or "").strip() or local
        if stock_local != local:
            return 0
        qty = int(item.get("cantidad") or 0)
        enc = int(item.get("cantidad_encargada") or 0)
    except Exception:
        return 0
    return max(0, min(enc, qty))


def split_items_for_sale(items: List[Dict], local: str) -> List[Tuple[Dict, bool]]:
    """Separa cada item en su parte normal y su parte de encargo.

    Devuelve ``[(item, es_encargo), ...]``. Los items sin encargo salen idénticos
    (mismo objeto) para no alterar el camino habitual.
    """
    out: List[Tuple[Dict, bool]] = []
    for item in items:
        enc = units_encargo_for_item(item, local)
        if enc <= 0:
            out.append((item, False))
            continue
        total = int(item.get("cantidad") or 0)
        normal = total - enc
        if normal > 0:
            out.append((dict(item, cantidad=normal, cantidad_encargada=0), False))
        out.append((dict(item, cantidad=enc, cantidad_encargada=0), True))
    return out


def nota_encargo(partes: List[Tuple[Dict, bool]]) -> str:
    """Texto para ventas.notas (sale impreso en la boleta)."""
    prods = [
        f"{(it.get('nombre') or '').strip()} x{int(it.get('cantidad') or 0)}"
        for it, es_enc in partes
        if es_enc
    ]
    if not prods:
        return ""
    return "ENCARGADO (sin stock, pendiente de mercadería): " + "; ".join(prods)


# ── Cierre / reapertura (los llama ventas_model dentro de su transacción) ────


def venta_tiene_encargos_abiertos(cur, venta_id: int) -> bool:
    if not schema_ok():
        return False
    ph = _ph()
    cur.execute(
        f"SELECT COUNT(*) FROM detalle_ventas WHERE venta_id={ph} "
        f"AND COALESCE(encargado,0)=1 AND encargo_estado IN {_SQL_ABIERTOS}",
        (int(venta_id),),
    )
    row = cur.fetchone()
    return bool(row and int(row[0] or 0) > 0)


def cerrar_encargos_venta(cur, venta_id: int, nuevo_estado: str, fecha: str) -> int:
    """Cierra los encargos abiertos de una venta ('entregado' o 'cancelado')."""
    if not schema_ok():
        return 0
    ph = _ph()
    cur.execute(
        f"UPDATE detalle_ventas SET encargo_estado={ph}, encargo_cierre_fecha={ph} "
        f"WHERE venta_id={ph} AND COALESCE(encargado,0)=1 "
        f"AND encargo_estado IN {_SQL_ABIERTOS}",
        (nuevo_estado, fecha, int(venta_id)),
    )
    return int(cur.rowcount or 0)


def reabrir_encargos_venta(cur, venta_id: int) -> int:
    """Al anular una entrega: lo entregado vuelve a 'ingresado' (sincronizar_ingresos
    lo corrige a 'pendiente' si el stock devuelto no alcanza)."""
    if not schema_ok():
        return 0
    ph = _ph()
    cur.execute(
        f"UPDATE detalle_ventas SET encargo_estado='ingresado', encargo_cierre_fecha=NULL "
        f"WHERE venta_id={ph} AND COALESCE(encargado,0)=1 AND encargo_estado='entregado'",
        (int(venta_id),),
    )
    return int(cur.rowcount or 0)


def cancelar_encargos_por_producto(
    cur, venta_id: int, qty_by_pid: Dict[int, int], fecha: str
) -> int:
    """Devolución parcial: cancela los encargos abiertos que cubre lo devuelto.

    Una línea de encargo solo se cancela entera (si lo devuelto la cubre completa).
    """
    if not schema_ok() or not qty_by_pid:
        return 0
    ph = _ph()
    cur.execute(
        f"SELECT id, producto_id, cantidad FROM detalle_ventas WHERE venta_id={ph} "
        f"AND COALESCE(encargado,0)=1 AND encargo_estado IN {_SQL_ABIERTOS} ORDER BY id",
        (int(venta_id),),
    )
    restante = {int(k): int(v) for k, v in qty_by_pid.items()}
    cerradas = 0
    for det_id, pid, qty in cur.fetchall():
        pid = int(pid or 0)
        qty = int(qty or 0)
        if restante.get(pid, 0) >= qty > 0:
            cur.execute(
                f"UPDATE detalle_ventas SET encargo_estado='cancelado', "
                f"encargo_cierre_fecha={ph} WHERE id={ph}",
                (fecha, int(det_id)),
            )
            restante[pid] -= qty
            cerradas += 1
    return cerradas


# ── Lectura ──────────────────────────────────────────────────────────────────

# Reservas "normales" (envío sin entregar / seña pendiente): misma regla que
# stock_model._fetch_reservas_rows. Sirve para no marcar como 'ingresado' stock que ya
# está comprometido con otra venta.
_SQL_VENTA_RETENIDA = (
    "((COALESCE(v.incluye_envio,0)=1 AND COALESCE(v.entrega_entregado,0)=0)"
    " OR (COALESCE(v.incluye_envio,0)=0 AND LOWER(COALESCE(v.tipo_pago,''))='sena'"
    " AND COALESCE(v.monto_pendiente,0) > 0))"
)


def _retenido_no_encargo(cur, pids: List[int]) -> Dict[int, int]:
    if not pids:
        return {}
    ph = _ph()
    marks = ",".join([ph] * len(pids))
    cur.execute(
        f"SELECT dv.producto_id, SUM(dv.cantidad) FROM detalle_ventas dv "
        f"JOIN ventas v ON v.id = dv.venta_id "
        f"WHERE v.estado = 'completada' AND {_SQL_VENTA_RETENIDA} "
        f"AND dv.producto_id IN ({marks}) "
        f"AND NOT (COALESCE(dv.encargado,0)=1 AND dv.encargo_estado IN {_SQL_ABIERTOS}) "
        f"GROUP BY dv.producto_id",
        tuple(int(p) for p in pids),
    )
    return {int(r[0]): int(r[1] or 0) for r in cur.fetchall()}


def sincronizar_ingresos() -> int:
    """Pasa encargos 'pendiente' <-> 'ingresado' según el stock real. Devuelve cuántas
    líneas cambiaron. Seguro de llamar seguido: sin encargos abiertos es una consulta.
    """
    ok, _ = ensure_encargos_schema()
    if not ok:
        return 0
    conn = None
    try:
        conn = get_conn()
        cur = conn.cursor()
        cur.execute(
            f"SELECT dv.id, dv.producto_id, dv.cantidad, dv.encargo_estado, "
            f"       p.id, COALESCE(p.cantidad,0) "
            f"FROM detalle_ventas dv "
            f"JOIN ventas v ON v.id = dv.venta_id "
            f"LEFT JOIN productos p ON p.id = dv.producto_id "
            f"WHERE COALESCE(dv.encargado,0)=1 AND dv.encargo_estado IN {_SQL_ABIERTOS} "
            f"AND v.estado = 'completada' "
            f"ORDER BY dv.producto_id, v.fecha, dv.id"
        )
        lineas = cur.fetchall()
        if not lineas:
            return 0
        pids = sorted({int(r[1]) for r in lineas if r[1] is not None})
        retenido = _retenido_no_encargo(cur, pids)
        libre: Dict[int, int] = {}
        cambios_ing: List[int] = []
        cambios_pend: List[int] = []
        for det_id, pid, cant, estado, prod_id, stock in lineas:
            pid = int(pid)
            if pid not in libre:
                libre[pid] = (
                    max(0, int(stock or 0) - retenido.get(pid, 0))
                    if prod_id is not None
                    else 0
                )
            cant = int(cant or 0)
            if cant > 0 and libre[pid] >= cant:
                libre[pid] -= cant
                if estado != "ingresado":
                    cambios_ing.append(int(det_id))
            elif estado != "pendiente":
                cambios_pend.append(int(det_id))
        ph = _ph()
        ahora = _now_local()
        for det_id in cambios_ing:
            cur.execute(
                f"UPDATE detalle_ventas SET encargo_estado='ingresado', "
                f"encargo_ingreso_fecha={ph} WHERE id={ph}",
                (ahora, det_id),
            )
        for det_id in cambios_pend:
            cur.execute(
                f"UPDATE detalle_ventas SET encargo_estado='pendiente', "
                f"encargo_ingreso_fecha=NULL WHERE id={ph}",
                (det_id,),
            )
        if cambios_ing or cambios_pend:
            conn.commit()
        return len(cambios_ing) + len(cambios_pend)
    except Exception:
        logger.exception("Error sincronizando ingresos de encargos")
        try:
            if conn:
                conn.rollback()
        except Exception:
            pass
        return 0
    finally:
        if conn is not None:
            try:
                put_conn(conn)
            except Exception:
                pass


def get_encargos_por_producto(local: Optional[str] = None) -> Dict[int, Dict[str, Any]]:
    """{producto_id: {"pendiente": u, "ingresado": u, "clientes": [..]}} (unidades).

    Con ``local`` solo trae productos de ese local (los ids son por local)."""
    ok, _ = ensure_encargos_schema()
    if not ok:
        return {}
    conn = None
    try:
        conn = get_conn()
        cur = conn.cursor()
        ph = _ph()
        params: List[Any] = []
        join_prod = ""
        where_local = ""
        if local and local not in ("Todos", "Todos los locales"):
            join_prod = "JOIN productos p ON p.id = dv.producto_id "
            where_local = f"AND LOWER(TRIM(p.local)) = LOWER(TRIM({ph})) "
            params.append(local)
        cur.execute(
            f"SELECT dv.producto_id, dv.encargo_estado, dv.cantidad, v.cliente_nombre "
            f"FROM detalle_ventas dv JOIN ventas v ON v.id = dv.venta_id "
            f"{join_prod}"
            f"WHERE COALESCE(dv.encargado,0)=1 AND dv.encargo_estado IN {_SQL_ABIERTOS} "
            f"AND v.estado = 'completada' {where_local}"
            f"ORDER BY v.fecha, dv.id",
            tuple(params),
        )
        out: Dict[int, Dict[str, Any]] = {}
        for pid, estado, cant, cliente in cur.fetchall():
            info = out.setdefault(
                int(pid), {"pendiente": 0, "ingresado": 0, "clientes": []}
            )
            info[estado if estado in ESTADOS_ABIERTOS else "pendiente"] += int(
                cant or 0
            )
            nombre = (cliente or "").strip()
            if nombre and nombre not in info["clientes"]:
                info["clientes"].append(nombre)
        return out
    except Exception:
        logger.exception("Error leyendo encargos por producto")
        return {}
    finally:
        if conn is not None:
            try:
                put_conn(conn)
            except Exception:
                pass


def get_reservado_por_producto(local: Optional[str] = None) -> Dict[int, int]:
    """Unidades comprometidas con encargos abiertos (para no venderlas de nuevo)."""
    return {
        pid: int(i["pendiente"]) + int(i["ingresado"])
        for pid, i in get_encargos_por_producto(local).items()
    }


def via_entrega(row: Dict[str, Any]) -> str:
    """Por dónde se entrega: 'envio', 'sena' (hay que cobrar el saldo) o 'local'."""
    if int(row.get("incluye_envio") or 0) == 1:
        return "envio"
    if (
        str(row.get("tipo_pago") or "").strip().lower() == "sena"
        and float(row.get("monto_pendiente") or 0) > 0
    ):
        return "sena"
    return "local"


def listar_encargos(
    local: Optional[str] = None, estados: Tuple[str, ...] = ESTADOS_ABIERTOS
) -> List[Dict[str, Any]]:
    """Encargos para el diálogo: primero los que ya ingresaron, luego por antigüedad."""
    ok, _ = ensure_encargos_schema()
    if not ok:
        return []
    conn = None
    try:
        conn = get_conn()
        cur = conn.cursor()
        ph = _ph()
        marks = ",".join([ph] * len(estados))
        params: List[Any] = list(estados)
        where_local = ""
        if local and local not in ("Todos", "Todos los locales"):
            where_local = f"AND LOWER(TRIM(COALESCE(dv.stock_local, v.local))) = LOWER(TRIM({ph})) "
            params.append(local)
        cur.execute(
            f"SELECT dv.id, dv.venta_id, dv.producto_id, dv.producto_nombre, "
            f"       dv.producto_categoria, dv.producto_medida, dv.producto_color, "
            f"       dv.producto_fabricante, dv.cantidad, dv.stock_local, "
            f"       dv.encargo_estado, dv.encargo_ingreso_fecha, dv.encargo_cierre_fecha, "
            f"       v.numero_venta, v.fecha, v.local, v.cliente_nombre, v.cliente_telefono, "
            f"       v.incluye_envio, v.tipo_pago, v.monto_pendiente, v.vendedor, "
            f"       COALESCE(p.cantidad,0) "
            f"FROM detalle_ventas dv JOIN ventas v ON v.id = dv.venta_id "
            f"LEFT JOIN productos p ON p.id = dv.producto_id "
            f"WHERE COALESCE(dv.encargado,0)=1 AND dv.encargo_estado IN ({marks}) "
            f"AND v.estado = 'completada' {where_local}"
            f"ORDER BY CASE dv.encargo_estado WHEN 'ingresado' THEN 0 ELSE 1 END, "
            f"         v.fecha, dv.id",
            tuple(params),
        )
        cols = [
            "detalle_id", "venta_id", "producto_id", "producto_nombre",
            "producto_categoria", "producto_medida", "producto_color",
            "producto_fabricante", "cantidad", "stock_local", "encargo_estado",
            "encargo_ingreso_fecha", "encargo_cierre_fecha", "numero_venta", "fecha",
            "venta_local", "cliente_nombre", "cliente_telefono", "incluye_envio",
            "tipo_pago", "monto_pendiente", "vendedor", "stock_actual",
        ]  # fmt: skip
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        for r in rows:
            r["via_entrega"] = via_entrega(r)
        return rows
    except Exception:
        logger.exception("Error listando encargos")
        return []
    finally:
        if conn is not None:
            try:
                put_conn(conn)
            except Exception:
                pass
