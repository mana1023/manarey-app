"""Taurus: el precio cargado es el de contado; se pasa a precio de lista (tarjeta).

El nuevo precio de lista es el número redondo más chico cuyo 10% de descuento
(redondeado al mil, como en la caja) deja exactamente el precio de hoy.

Uso:
    python scripts/taurus_precio_lista_desde_contado.py          # solo muestra
    python scripts/taurus_precio_lista_desde_contado.py --aplicar
"""
import csv
import math
import os
import sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from models import descuento_contado as dc  # noqa: E402
from models.db import get_connection, put_connection  # noqa: E402

MOTIVO = "Taurus: precio cargado era contado -> lista (+10% contado)"


def contado(lista: int, pct: float) -> int:
    return lista - dc.calcular_descuento(
        [{"cantidad": 1, "precio_unitario": lista, "desc_contado_pct": pct}]
    )


def lista_para(actual: int, pct: float) -> int:
    """Lista redonda (mil, si no 500) cuyo contado da ``actual`` exacto."""
    ideal = actual / (1 - pct / 100.0)
    for paso in (1000, 500, 100):
        base = int(math.floor(ideal / paso)) * paso
        candidatos = sorted(
            (base + k * paso for k in range(-4, 6)), key=lambda v: abs(v - ideal)
        )
        for v in candidatos:
            if v > actual and contado(v, pct) == actual:
                return v
    raise ValueError(f"sin lista para {actual}")


def main(aplicar: bool) -> None:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT id, local, nombre, coalesce(medida,''), precio_venta, "
            "desc_contado_pct FROM productos WHERE fabricante ILIKE '%%taurus%%' "
            "AND coalesce(desc_contado_pct,0) > 0 AND precio_venta > 0 "
            "ORDER BY nombre, medida, local"
        )
        filas = cur.fetchall()
        cambios = []
        for pid, local, nombre, medida, precio, pct in filas:
            actual = int(round(float(precio)))
            nuevo = lista_para(actual, float(pct))
            assert contado(nuevo, float(pct)) == actual
            cambios.append((pid, local, nombre, medida, actual, nuevo))
        vistos = {}
        for _pid, _loc, nombre, medida, actual, nuevo in cambios:
            vistos[(nombre, medida)] = (actual, nuevo)
        for (nombre, medida), (actual, nuevo) in vistos.items():
            print(
                nombre.ljust(34),
                medida.ljust(14),
                "contado",
                format(actual, ",").replace(",", ".").rjust(10),
                " ->  tarjeta",
                format(nuevo, ",").replace(",", ".").rjust(10),
            )
        print(f"{len(vistos)} productos, {len(cambios)} fichas (5 locales)")
        if not aplicar:
            return
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        ruta = os.path.join("exports", f"backup_precios_taurus_{stamp}.csv")
        with open(ruta, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(
                ["id", "local", "nombre", "medida", "precio_anterior", "precio_nuevo"]
            )
            w.writerows(cambios)
        print("backup:", ruta)
        for pid, local, _n, _m, actual, nuevo in cambios:
            cur.execute(
                "UPDATE productos SET precio_venta=%s WHERE id=%s AND precio_venta=%s",
                (nuevo, pid, actual),
            )
            if cur.rowcount != 1:
                raise RuntimeError(f"la ficha {pid} cambió mientras tanto")
            cur.execute(
                "INSERT INTO precio_historial (producto_id, local, usuario, "
                "precio_costo_anterior, precio_costo_nuevo, precio_venta_anterior, "
                "precio_venta_nuevo, fecha, motivo) "
                "SELECT id, local, 'sistema', precio_costo, precio_costo, %s, %s, "
                "now(), %s FROM productos WHERE id=%s",
                (actual, nuevo, MOTIVO, pid),
            )
        conn.commit()
        print("aplicado")
    except Exception:
        conn.rollback()
        raise
    finally:
        put_connection(conn)


if __name__ == "__main__":
    main("--aplicar" in sys.argv)
