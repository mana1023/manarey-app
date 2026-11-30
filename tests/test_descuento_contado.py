"""Descuento contado (efectivo, QR / transferencia, débito) en la boleta.

Corre con Qt "offscreen" y sin base de datos.
"""

import os
from unittest.mock import patch

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QApplication  # noqa: E402

from models import descuento_contado as dc  # noqa: E402
from views import boleta_view as bv  # noqa: E402


# ---------------------------------------------------------------- cálculo puro
def _item(precio, cantidad=1, pct=0, monto=0, pid=1):
    return {"producto_id": pid, "cantidad": cantidad, "precio_unitario": precio,
            "desc_contado_pct": pct, "desc_contado_monto": monto}  # fmt: skip


def test_seis_sillas_dan_el_precio_del_flyer():
    # 6u x $200.000 -> $33.333 c/u; contado del flyer: $180.000
    desc = dc.calcular_descuento([_item(33333, 6, pct=10)])
    assert 199998 - desc == 180000


@pytest.mark.parametrize(
    "lista,contado",
    [(183000, 165000), (52000, 47000), (82500, 74000), (263500, 237000),
     (522500, 470000), (175500, 158000), (378000, 340000)],  # fmt: skip
)
def test_redondeo_al_mil_como_los_flyers(lista, contado):
    assert lista - dc.calcular_descuento([_item(lista, pct=10)]) == contado


def test_monto_fijo_por_unidad_ventiladores():
    assert dc.calcular_descuento([_item(52000, 2, monto=10000)]) == 20000


def test_productos_sin_marca_no_llevan_descuento():
    items = [_item(100000, 1, pid=1), _item(78000, 1, pct=10, pid=2)]
    assert dc.calcular_descuento(items) == 8000  # 78.000 -> 70.200 -> 70.000


def test_once_coma_once_por_ciento_vuelve_al_precio_de_hoy():
    hoy = 70000
    lista = 78000  # 70.000 / 0,9 = 77.777 -> redondeado a $500
    assert lista - dc.calcular_descuento([_item(lista, pct=10)]) == hoy


@pytest.mark.parametrize(
    "metodo,esperado",
    [("Efectivo", True), ("QR / Transferencia", True), ("Tarjeta de debito", True),
     ("Tarjeta de Débito", True), ("QR", True), ("Transferencia", True),
     ("Tarjeta de credito", False), ("Financiera Boston Creed", False),
     ("Credito personal", False), ("", False)],  # fmt: skip
)
def test_metodos_contado(metodo, esperado):
    assert dc.es_metodo_contado(metodo) is esperado


_MESA = _item(100000, 1, pct=10, pid=1)  # con descuento: contado $90.000
_SILLON = _item(200000, 1, pid=2)  # sin descuento


@pytest.mark.parametrize(
    "metodos,montos,esperado",
    [
        (["Efectivo"], [], 10000),
        (["Tarjeta de credito"], [], 0),
        (["Efectivo", "Tarjeta de credito"], [90000], 10000),
        (["Efectivo", "Tarjeta de credito"], [45000], 5000),
        (["Efectivo", "Tarjeta de credito"], [300000], 10000),
        (["Tarjeta de credito", "Efectivo"], [200000], 10000),
        (["Tarjeta de credito", "Efectivo"], [250000], 5000),
        (["Tarjeta de credito", "Efectivo"], [300000], 0),
        (
            ["Efectivo", "Tarjeta de credito", "QR / Transferencia"],
            [45000, 100000],
            10000,
        ),
        (
            ["Efectivo", "QR / Transferencia", "Tarjeta de credito"],
            [45000, 45000],
            10000,
        ),
        (
            ["Efectivo", "QR / Transferencia", "Tarjeta de credito"],
            [20000, 25000],
            5000,
        ),
        (["Tarjeta de credito", "Financiera Boston Creed"], [100000], 0),
    ],
)
def test_descuento_por_producto_en_pago_dividido(metodos, montos, esperado):
    assert dc.descuento_por_pagos([_MESA, _SILLON], 300000, metodos, montos) == esperado


def test_todos_contado_en_pago_dividido():
    assert dc.todos_contado(["Efectivo", "QR / Transferencia"])
    assert not dc.todos_contado(["Efectivo", "Tarjeta de credito"])
    assert not dc.todos_contado(["", ""])


# ---------------------------------------------------------------- pantalla
@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture()
def boleta(app):
    with patch.object(bv.BoletaView, "_prewarm_product_cache", lambda self: None):
        view = bv.BoletaView("vendedor", "local", "Cane")
    items = [
        {"producto_id": 1, "nombre": "Silla Franchesca", "cantidad": 6,
         "precio_unitario": 33334.0, "desc_contado_pct": 10.0,
         "desc_contado_monto": 0.0, "stock_local": "Cane", "stock_actual": 10},
        {"producto_id": 2, "nombre": "Alacena melamina", "cantidad": 1,
         "precio_unitario": 129500.0, "desc_contado_pct": 0.0,
         "desc_contado_monto": 0.0, "stock_local": "Cane", "stock_actual": 3},
    ]  # fmt: skip
    view._set_cart_items(items)
    yield view
    view.close()


def _elegir(view, metodo):
    view.method1_cb.setCurrentText(metodo)
    view._on_values_changed()


def test_qr_y_transferencia_son_una_sola_opcion(boleta):
    opciones = [boleta.method1_cb.itemText(i) for i in range(boleta.method1_cb.count())]
    assert "QR / Transferencia" in opciones
    assert "QR" not in opciones and "Transferencia" not in opciones


def test_efectivo_aplica_solo_a_productos_marcados(boleta):
    _elegir(boleta, "Efectivo")
    subtotal = boleta._calc_subtotal()
    assert subtotal == 200004 + 129500
    assert boleta._calc_descuento(subtotal) == 20004
    assert boleta._get_total_base() == 180000 + 129500
    assert boleta.desc_contado_cb.isVisibleTo(boleta)


@pytest.mark.parametrize("metodo", ["QR / Transferencia", "Tarjeta de debito"])
def test_qr_transferencia_y_debito_tambien(boleta, metodo):
    _elegir(boleta, metodo)
    assert boleta._calc_descuento(boleta._calc_subtotal()) == 20004


def test_tarjeta_de_credito_no_lleva_descuento(boleta):
    _elegir(boleta, "Tarjeta de credito")
    # solo el redondeo: $329.504 -> $329.500
    assert boleta._calc_descuento(boleta._calc_subtotal()) == 4
    assert boleta._get_total_base() == 329500
    assert not boleta.desc_contado_cb.isVisibleTo(boleta)


def test_destildar_saca_el_descuento(boleta):
    _elegir(boleta, "Efectivo")
    boleta.desc_contado_cb.setChecked(False)
    assert boleta._calc_descuento(boleta._calc_subtotal()) == 4  # redondeo


def test_descuento_manual_se_suma_sobre_el_resto(boleta):
    _elegir(boleta, "Efectivo")
    boleta.descuento_input.setText("5%")
    subtotal = boleta._calc_subtotal()
    resto = subtotal - 20004
    manual = int(resto * 0.05)
    redondeo = (resto - manual) % 100
    assert boleta._calc_descuento(subtotal) == 20004 + manual + redondeo
    assert boleta._get_total_base() % 100 == 0


def _dividir(view, metodo1, monto1, metodo2):
    _elegir(view, metodo1)
    view.split_cb.setChecked(True)
    view._refresh_method_options()
    view.method2_cb.setCurrentText(metodo2)
    view.amount1_input.setText(str(monto1))
    view._on_values_changed()


def test_pago_dividido_descuenta_solo_lo_que_cubre_el_contado(boleta):
    # $90.000 en efectivo cubren la mitad de las sillas a precio contado
    _dividir(boleta, "Efectivo", 90000, "Tarjeta de credito")
    assert boleta._calc_descuento(boleta._calc_subtotal()) == 10002 + 2  # + redondeo
    assert boleta._get_total_base() == 319500
    # el resto también contado: descuento completo
    boleta.method2_cb.setCurrentText("QR / Transferencia")
    boleta._on_values_changed()
    assert boleta._calc_descuento(boleta._calc_subtotal()) == 20004


def test_pago_dividido_credito_primero_cubre_lo_que_no_tiene_descuento(boleta):
    # La alacena ($129.500, sin descuento) va con tarjeta; las sillas en efectivo
    _dividir(boleta, "Tarjeta de credito", 129500, "Efectivo")
    subtotal = boleta._calc_subtotal()
    assert boleta._calc_descuento(subtotal) == 20004
    assert boleta._get_total_base() - 129500 == 180000


def test_pago_dividido_venta_cierra(boleta):
    capturado = {}

    class _FakeWorker:
        def __init__(self, payload, parent=None):
            capturado.update(payload)

            class _Sig:
                def connect(self, *_a):
                    pass

            self.finished_with_result = _Sig()

        def isRunning(self):
            return False

        def start(self):
            pass

    for campo, valor in [("cliente_nombre", "Ana"), ("cliente_tel", "11"),
                         ("cliente_calle", "French"), ("cliente_numero", "1"),
                         ("cliente_localidad", "San Fernando")]:  # fmt: skip
        getattr(boleta, campo).setText(valor)
    _dividir(boleta, "Efectivo", 90000, "Tarjeta de credito")
    with patch.object(bv, "VentaRegisterWorker", _FakeWorker):
        boleta._emit_boleta()
    subtotal = 200004 + 129500
    assert capturado["descuento_valor"] == 10004
    montos = [p["monto"] for p in capturado["pagos"]]
    assert montos[0] == 90000
    assert sum(montos) == subtotal - 10004 == 319500


def test_la_venta_manda_el_descuento_como_monto(boleta):
    capturado = {}

    class _FakeWorker:
        def __init__(self, payload, parent=None):
            capturado.update(payload)

            class _Sig:
                def connect(self, *_a):
                    pass

            self.finished_with_result = _Sig()

        def isRunning(self):
            return False

        def start(self):
            pass

    for campo, valor in [("cliente_nombre", "Ana"), ("cliente_tel", "11"),
                         ("cliente_calle", "French"), ("cliente_numero", "1"),
                         ("cliente_localidad", "San Fernando")]:  # fmt: skip
        getattr(boleta, campo).setText(valor)
    _elegir(boleta, "Efectivo")
    with patch.object(bv, "VentaRegisterWorker", _FakeWorker):
        boleta._emit_boleta()
    assert capturado["descuento_tipo"] == "monto"
    assert capturado["descuento_valor"] == 20004
    assert capturado["forma_pago"] == "Efectivo"
    assert capturado["pagos"][0]["monto"] == 180000 + 129500
    assert "Descuento contado 10%" in capturado["notas"]
    assert "20.004" not in capturado["notas"]


def test_ficha_nueva_hereda_la_marca_por_nombre_medida_y_fabricante():
    productos = [
        {"id": 1, "nombre": "Mesada", "medida": "1,60m", "fabricante": "horacio",
         "material": "granitex"},
        {"id": 2, "nombre": "mesada ", "medida": "1,60M", "fabricante": "Horacio",
         "material": "Granitex"},
        {"id": 3, "nombre": "alacena", "medida": "1,20m", "fabricante": "mosconi"},
        {"id": 4, "nombre": "cucheta", "medida": "1 plaza", "fabricante": "",
         "material": "caño"},
    ]  # fmt: skip
    with patch.object(
        dc, "get_flags", lambda ids, **kw: {1: (10.0, 0.0)}
    ), patch.object(
        dc,
        "get_flags_por_clave",
        lambda: {
            dc.clave_producto("mesada", "1,60m", "horacio", "granitex"): (10.0, 0.0),
            dc.clave_producto("cucheta", "1 plaza", "", "pino"): (10.0, 0.0),
        },
    ):
        dc.aplicar_flags(productos)
    assert [p["desc_contado_pct"] for p in productos] == [10.0, 10.0, 0.0, 0.0]


def test_sin_base_no_rompe_la_venta():
    productos = [{"id": 1, "nombre": "x"}]
    with patch.object(dc, "get_connection", side_effect=RuntimeError("sin red")):
        dc.aplicar_flags(productos)
    assert productos[0]["desc_contado_pct"] == 0.0
    assert productos[0]["_sin_datos_descuento"] is True


def test_venta_con_tarjeta_solo_redondeo(boleta):
    capturado = {}

    class _FakeWorker:
        def __init__(self, payload, parent=None):
            capturado.update(payload)

            class _Sig:
                def connect(self, *_a):
                    pass

            self.finished_with_result = _Sig()

        def isRunning(self):
            return False

        def start(self):
            pass

    for campo, valor in [("cliente_nombre", "Ana"), ("cliente_tel", "11"),
                         ("cliente_calle", "French"), ("cliente_numero", "1"),
                         ("cliente_localidad", "San Fernando")]:  # fmt: skip
        getattr(boleta, campo).setText(valor)
    _elegir(boleta, "Tarjeta de credito")
    with patch.object(bv, "VentaRegisterWorker", _FakeWorker):
        boleta._emit_boleta()
    assert capturado["descuento_tipo"] == "monto" and capturado["descuento_valor"] == 4
    assert capturado["pagos"][0]["monto"] == 329500
    assert "Redondeo: $4" in capturado["notas"]


# ---------------------------------------------------------------- juego de 6
def _silla(cantidad, precio=34000, juego=200000, juego_contado=180000, pct=10):
    return {"producto_id": 7, "cantidad": cantidad, "precio_unitario": precio,
            "desc_contado_pct": pct, "desc_contado_monto": 0,
            "precio_juego": juego, "precio_juego_contado": juego_contado}  # fmt: skip


@pytest.mark.parametrize(
    "cantidad,tarjeta,contado",
    [(1, 34000, 31000), (5, 170000, 153000), (6, 200000, 180000),
     (8, 268000, 241000), (12, 400000, 360000)],  # fmt: skip
)
def test_sillas_sueltas_redondas_y_juego_de_6(cantidad, tarjeta, contado):
    it = [_silla(cantidad)]
    lista = 34000 * cantidad
    assert lista - dc.descuento_juego(it) == tarjeta
    assert lista - dc.descuento_juego(it) - dc.calcular_descuento(it) == contado


def test_precio_contado_del_juego_es_el_del_flyer():
    # 845.000 x 0,9 = 760.500: el flyer dice 760.000
    it = [_silla(6, precio=141000, juego=845000, juego_contado=760000)]
    assert 846000 - dc.descuento_juego(it) - dc.calcular_descuento(it) == 760000


def test_precio_de_juego_viejo_no_se_usa():
    # subieron la silla a $40.000 y el juego quedó en $200.000: se cobran 6 sueltas
    it = [_silla(6, precio=40000)]
    assert dc.descuento_juego(it) == 0
    assert 240000 - dc.calcular_descuento(it) == 216000


def test_caja_cobra_el_juego(app):
    with patch.object(bv.BoletaView, "_prewarm_product_cache", lambda self: None):
        view = bv.BoletaView("vendedor", "local", "Cane")
    view._set_cart_items(
        [
            dict(
                _silla(6),
                nombre="silla franchesca",
                stock_local="Cane",
                stock_actual=10,
            )
        ]
    )
    _elegir(view, "Tarjeta de credito")
    assert view._get_total_base() == 200000
    assert view.desc_juego_label.isVisibleTo(view)
    _elegir(view, "Efectivo")
    assert view._get_total_base() == 180000
    view.close()
