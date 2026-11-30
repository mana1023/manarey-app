"""Carteles de precios: datos y PDF (sin base de datos)."""
import os

import pytest

pytest.importorskip("reportlab")
from utils import carteles as ca  # noqa: E402


def _p(
    pid,
    nombre,
    precio,
    medida="",
    material="pino",
    fab="pinitos",
    pct=10,
    monto=0,
    color="",
):
    return {"id": pid, "nombre": nombre, "precio_venta": precio, "medida": medida,
            "material": material, "fabricante": fab, "desc_contado_pct": pct,
            "desc_contado_monto": monto, "color": color}  # fmt: skip


CATALOGO = [
    _p(1, "placard corredizo con espejo", 160000, "1,20m"),
    _p(2, "alzada corrediza", 85500, "1,20m"),
    _p(3, "alzada maciza", 78500, "1,20m"),
    _p(4, "placard puertas de abrir", 166500, "1,20m", material="pino macizo"),
    _p(5, "placard alto", 400000, "1,60m", fab="santa ana"),
    _p(6, "alzada", 123000, "1,60m", fab="santa ana"),
    _p(7, "alzada corrediza", 97000, "1,60m", fab="santa ana"),
    _p(8, "placard express 22", 213000, "", material="melamina", fab="mosconi", pct=0),
    _p(
        9,
        "ventilador 3 en 1",
        60000,
        material="paleta metal",
        fab="star track",
        pct=0,
        monto=10000,
    ),
    _p(10, "silla franchesca", 33333),
]


def test_placard_corredizo_lleva_alzada_corrediza():
    assert ca.buscar_alzada(CATALOGO[0], CATALOGO)["id"] == 2


def test_placard_de_abrir_lleva_alzada_maciza():
    assert ca.buscar_alzada(CATALOGO[3], CATALOGO)["id"] == 3


def test_placard_alto_lleva_la_alzada_comun():
    assert ca.buscar_alzada(CATALOGO[4], CATALOGO)["id"] == 6


def test_placard_de_melamina_no_lleva_alzada():
    assert ca.buscar_alzada(CATALOGO[7], CATALOGO) is None


def test_cartel_placard_suma_y_muestra_cada_parte():
    c = ca.construir_carteles([CATALOGO[0]], catalogo=CATALOGO)[0]
    assert c["titulo"].endswith("+ ALZADA")
    assert c["lista"] == 245500
    assert c["contado"] == 221000
    assert c["partes"] == [("Placard", 160000, 144000), ("Alzada", 85500, 77000)]


def test_sin_alzada_si_se_desactiva():
    c = ca.construir_carteles([CATALOGO[0]], con_alzada=False, catalogo=CATALOGO)[0]
    assert c["partes"] == [] and c["lista"] == 160000


def test_precios_contado_y_etiquetas():
    carteles = {c["titulo"]: c for c in ca.construir_carteles(CATALOGO[7:])}
    assert carteles["PLACARD EXPRESS 22"]["contado"] is None
    assert carteles["VENTILADOR 3 EN 1"]["contado"] == 50000
    assert carteles["VENTILADOR 3 EN 1"]["etiqueta"] == "$10.000 OFF"
    assert carteles["SILLA FRANCHESCA"]["etiqueta"] == "10% OFF"


def test_sillas_van_por_juego_de_6_como_el_flyer():
    c = ca.construir_carteles([CATALOGO[9]])[0]
    assert c["lista"] == 200000  # 6 x 33.333 = 199.998 -> como el flyer
    assert c["contado"] == 180000
    assert c["subtitulo"].startswith("Juego de 6 sillas")
    assert c["nota"] == "Precio por silla en contado: $30.000"  # 33.333 no es redondo


def test_olivia_por_juego_de_6():
    c = ca.construir_carteles(
        [_p(11, "silla olivia", 138000, material="paraiso", fab="lux")]
    )[0]
    assert (c["lista"], c["contado"]) == (828000, 745000)


def test_sillas_sueltas_no_van_por_juego():
    sueltas = [
        ("silla de comer de bebe", "pino"),
        ("silla plegable", "pino"),
        ("silla de oficina", "caño"),
        ("sillas", "plastico"),
        ("sillon", "pana"),
    ]
    for nombre, mat in sueltas:
        c = ca.construir_carteles([_p(12, nombre, 30000, material=mat)])[0]
        assert c["nota"] == "" and c["lista"] == 30000, nombre


def test_nota_de_silla_con_precio_redondo():
    c = ca.construir_carteles(
        [_p(11, "silla olivia", 138000, material="paraiso", fab="lux")]
    )[0]
    assert c["nota"] == "Precio por silla $138.000 · contado $124.000"


def test_todos_los_numeros_del_cartel_son_redondos(tmp_path):
    import re

    pymupdf = pytest.importorskip("pymupdf")
    ruta = ca.generar_pdf(
        ca.construir_carteles(CATALOGO, catalogo=CATALOGO), str(tmp_path / "c.pdf")
    )
    texto = " ".join(p.get_text() for p in pymupdf.open(ruta))
    precios = [int(m.replace(".", "")) for m in re.findall(r"\$([\d.]+)", texto)]
    assert precios and all(p % 100 == 0 for p in precios), precios


def test_juego_desactivado():
    c = ca.construir_carteles([CATALOGO[9]], sillas_por_juego=0)[0]
    assert (c["lista"], c["contado"]) == (33333, 30000)


@pytest.mark.parametrize(
    "tamanio,hojas", [("chico", 2), ("normal", 3), ("grande", 5), ("vidriera", 10)]
)
def test_pdf_hojas_por_tamanio(tmp_path, tamanio, hojas):
    carteles = ca.construir_carteles(CATALOGO)
    assert len(carteles) == 10
    ruta = ca.generar_pdf(carteles, str(tmp_path / "c.pdf"), tamanio)
    assert os.path.getsize(ruta) > 1000
    pymupdf = pytest.importorskip("pymupdf")
    assert len(pymupdf.open(ruta)) == hojas


def test_copias(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    carteles = ca.construir_carteles(CATALOGO[:1])
    ruta = ca.generar_pdf(carteles, str(tmp_path / "c.pdf"), "normal", copias=4)
    assert len(pymupdf.open(ruta)) == 1


def test_cartel_silla_con_precio_de_juego_guardado():
    p = _p(20, "silla franchesca", 34000)
    p.update(precio_juego=200000, precio_juego_contado=180000)
    c = ca.construir_carteles([p])[0]
    assert (c["lista"], c["contado"]) == (200000, 180000)
    assert c["nota"] == "Precio por silla $34.000 · contado $31.000"


# ---------------------------------------------------------------- tabla de medidas
def _fam(nombre, medidas, material="pino", fab="ramon", pct=10):
    return [
        {"id": i, "nombre": nombre, "material": material, "fabricante": fab,
         "medida": m, "precio_venta": pr, "desc_contado_pct": pct}
        for i, (m, pr) in enumerate(medidas, start=1)
    ]  # fmt: skip


def test_medidas_se_ordenan_y_se_leen_bien():
    assert ca.medida_legible("1,20m") == "1,20 m"
    assert ca.medida_legible("80cm") == "80 cm"
    assert ca.medida_legible("1,30") == "1,30 m"
    assert ca.medida_legible("70x70") == "70 x 70"
    assert ca.medida_legible("80 x 80") == "80 x 80"
    fam = _fam("mesa eco", [("2m", 101000), ("70x70", 52000), ("1,20m", 78000),
                            ("80cm", 55000)])  # fmt: skip
    c = ca.construir_carteles(fam[:1], catalogo=fam, tabla_medidas=True)
    assert len(c) == 1 and c[0]["tipo"] == "tabla"
    assert [f[0] for f in c[0]["filas"]] == ["70 x 70", "80 cm", "1,20 m", "2 m"]
    assert c[0]["filas"][-1] == ("2 m", 101000, 91000)


def test_tabla_misma_medida_con_dos_precios_queda_el_mas_caro():
    fam = _fam("mesa plegable", [("1,50", 76000), ("1,50m", 80000), ("2m", 88000)])
    c = ca.construir_carteles(fam[:1], catalogo=fam, tabla_medidas=True)
    assert [f[:2] for f in c[0]["filas"]] == [("1,50 m", 80000), ("2 m", 88000)]


def test_tabla_una_por_familia_y_sin_tabla_si_hay_una_sola_medida():
    fam = _fam("quesera", [("40cm", 41000), ("60cm", 45500)])
    sola = _fam("mesa ovalada", [("1,30", 133500)], fab="alvaro")
    for i, p in enumerate(sola):
        p["id"] = 100 + i
    cat = fam + sola
    c = ca.construir_carteles(cat, catalogo=cat, tabla_medidas=True)
    assert [k.get("tipo", "simple") for k in c] == ["tabla", "simple"]
    # sin la opción, un cartel por producto
    assert len(ca.construir_carteles(cat, catalogo=cat)) == 3


def test_tabla_no_toca_sillas_ni_placares_con_alzada():
    sillas = _fam(
        "silla franchesca", [("std", 34000), ("alta", 36000)], material="caño"
    )
    c = ca.construir_carteles(sillas[:1], catalogo=sillas, tabla_medidas=True)
    assert c[0].get("tipo") != "tabla"


def test_tabla_sin_descuento_y_pdf(tmp_path):
    fam = _fam("toallero", [("40cm", 31500), ("60cm", 40000)], pct=0)
    c = ca.construir_carteles(fam[:1], catalogo=fam, tabla_medidas=True)
    assert c[0]["contado"] is None and all(f[2] is None for f in c[0]["filas"])
    con = _fam("toallero", [("40cm", 31500), ("60cm", 40000), ("80cm", 46500),
                            ("1m", 53500)])  # fmt: skip
    c2 = ca.construir_carteles(con[:1], catalogo=con, tabla_medidas=True)
    for tam in ca.TAMANIOS:
        ruta = ca.generar_pdf(c + c2, str(tmp_path / f"t_{tam}.pdf"), tamanio=tam)
        assert os.path.getsize(ruta) > 1000
