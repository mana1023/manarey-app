"""Etiquetas del descuento, juego de 6 y carteles para reimprimir."""
from models import carteles_impresos as ci
from models import descuento_contado as dc
from models.boletas_model import _etiqueta_descuento_boleta


def test_etiqueta_descuento_dice_porcentaje_y_no_plata():
    assert dc.etiqueta_descuento([{"desc_contado_pct": 10}]) == "10%"
    assert dc.etiqueta_descuento([{"desc_contado_monto": 10000}]) == "$10.000 c/u"
    assert (
        dc.etiqueta_descuento([{"desc_contado_pct": 10}, {"desc_contado_monto": 10000}])
        == "10% + $10.000 c/u"
    )
    assert dc.etiqueta_descuento([{"desc_contado_pct": 0}]) == ""


def test_problema_juego():
    assert dc.problema_juego(34000, 0, 0) == ""
    assert dc.problema_juego(34000, 200000, 180000) == ""
    assert "más caro" in dc.problema_juego(34000, 210000, 0)
    assert "5%" in dc.problema_juego(34000, 150000, 0)
    assert "contado" in dc.problema_juego(34000, 200000, 200000)


def test_rotulo_de_la_boleta():
    assert _etiqueta_descuento_boleta({"notas": ""}) == "- Descuento:"
    assert (
        _etiqueta_descuento_boleta({"notas": "Descuento contado 10% | Redondeo: $50"})
        == "- Desc. contado 10%:"
    )
    assert (
        _etiqueta_descuento_boleta(
            {
                "notas": "Precio por juego de 6 | "
                "Descuento contado 10% (sobre lo pagado en contado)"
            }
        )
        == "- Desc. contado 10% y juego de 6:"
    )


def test_estado_de_cartel():
    assert ci.estado((100000, 90000), None) == "Nunca"
    assert ci.estado((100000, 90000), (100000, 90000, "28/11")) == "Al día"
    assert ci.estado((111000, 100000), (100000, 90000, "28/11")) == "Reimprimir"
    assert ci.estado((100000, None), (100000, 90000, "28/11")) == "Reimprimir"


def test_clave_de_cartel_ignora_mayusculas_y_tildes():
    a = {
        "nombre": "Placard  ",
        "material": "Pino",
        "medida": "1,20",
        "color": "Natural",
    }
    b = {"nombre": "placard", "material": "pino", "medida": "1,20", "color": "natural"}
    assert ci.clave(a) == ci.clave(b)
    assert ci.clave({"nombre": "Cañó"}) == ci.clave({"nombre": "cano"})
