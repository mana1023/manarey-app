"""
Migración 0003 — encargos sin stock.

Agrega a ``detalle_ventas`` las columnas con las que se marca y se cierra un encargo
(producto vendido sin stock, pendiente de mercadería). Ver models/encargos_model.py.

Es aditiva e idempotente: las filas existentes quedan con ``encargado = 0`` y
``encargo_estado = NULL`` y se siguen comportando exactamente igual.

La app aplica este mismo cambio sola al arrancar (``ensure_encargos_schema``),
igual que el resto de las ``ensure_*_schema``. Este archivo y
``0003_encargos_sin_stock.sql`` existen para poder aplicarlo a mano y a conciencia
(por ejemplo desde el SQL editor de Supabase)
ANTES de publicar la versión, en vez de que lo haga el primer usuario que la abra.
"""

import sqlite3

COLUMNAS = [
    ("encargado", "INTEGER DEFAULT 0"),
    ("encargo_estado", "TEXT"),
    ("encargo_ingreso_fecha", "TIMESTAMP"),
    ("encargo_cierre_fecha", "TIMESTAMP"),
]


def upgrade(conn):
    cur = conn.cursor()
    if isinstance(conn, sqlite3.Connection):
        cur.execute("PRAGMA table_info(detalle_ventas)")
        existentes = {r[1] for r in cur.fetchall()}
        if not existentes:
            # base SQLite sin detalle_ventas (ej. recién creada): nada que migrar
            return
        for nombre, tipo in COLUMNAS:
            if nombre not in existentes:
                cur.execute(f"ALTER TABLE detalle_ventas ADD COLUMN {nombre} {tipo}")
    else:
        # PostgreSQL / Supabase
        cur.execute("SET LOCAL lock_timeout = '4s'")
        for nombre, tipo in COLUMNAS:
            cur.execute(
                f"ALTER TABLE detalle_ventas ADD COLUMN IF NOT EXISTS {nombre} {tipo}"
            )
        cur.execute(
            "CREATE INDEX IF NOT EXISTS idx_detalle_ventas_encargo_abierto "
            "ON detalle_ventas (encargo_estado) "
            "WHERE encargo_estado IN ('pendiente','ingresado')"
        )
    conn.commit()
