"""Carteles de precios para exhibir (PDF listo para imprimir).

- Tamaños: chico (8 por hoja), normal (4 por hoja, 1/4 de A4), grande
  (2 por hoja) y vidriera (1 por hoja A4).
- Si el producto tiene descuento contado muestra los dos precios: el de
  contado (efectivo, QR / transferencia, débito) grande y el de tarjeta.
- Placares de pino: cartel con el precio del placard + alzada juntos y el
  de cada uno por separado, con y sin descuento.
- Productos con varias medidas (mesas, mesadas, toalleros, queseras...):
  opcionalmente un solo cartel con una tabla Medida / Tarjeta / Contado.
"""
from __future__ import annotations

import math
import os
import re
import sys
import unicodedata
from typing import Dict, List, Optional, Tuple

from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from models import descuento_contado as dc

# ---------------------------------------------------------------- tamaños
TAMANIOS: Dict[str, dict] = {
    "chico": {"nombre": "Chico", "detalle": "8 por hoja", "cols": 2, "filas": 4},
    "normal": {
        "nombre": "Normal",
        "detalle": "4 por hoja (1/4 de A4)",
        "cols": 2,
        "filas": 2,
    },
    "grande": {"nombre": "Grande", "detalle": "2 por hoja", "cols": 1, "filas": 2},
    "vidriera": {
        "nombre": "Vidriera",
        "detalle": "1 por hoja A4",
        "cols": 1,
        "filas": 1,
    },
}
TAMANIO_DEFECTO = "normal"
MARGEN_HOJA = 6 * mm  # las impresoras no llegan al borde

# ---------------------------------------------------------------- colores
CREMA = (1.0, 1.0, 1.0)
ORO = (0.788, 0.627, 0.251)
ORO_OSCURO = (0.47, 0.35, 0.10)
TINTA = (0.13, 0.13, 0.13)
GRIS = (0.40, 0.38, 0.35)
ROJO = (0.78, 0.12, 0.12)
BLANCO = (1, 1, 1)

TXT_CONTADO = "en efectivo, QR / transferencia o débito"
MIN_PT = 7.0  # letra más chica que se lee bien impresa


# ---------------------------------------------------------------- fuentes
def _registrar_fuentes() -> Dict[str, str]:
    """Usa fuentes de Windows si están; si no, las de base de reportlab."""
    fuentes = {"titulo": "Times-Bold", "precio": "Helvetica-Bold",
               "texto": "Helvetica", "negrita": "Helvetica-Bold"}  # fmt: skip
    win = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    candidatos = {
        "titulo": ("ManareyTitulo", "georgiab.ttf"),
        "precio": ("ManareyPrecio", "ariblk.ttf"),
        "texto": ("ManareyTexto", "arial.ttf"),
        "negrita": ("ManareyNegrita", "arialbd.ttf"),
    }
    for clave, (alias, archivo) in candidatos.items():
        ruta = os.path.join(win, archivo)
        try:
            if alias not in pdfmetrics.getRegisteredFontNames() and os.path.exists(
                ruta
            ):
                pdfmetrics.registerFont(TTFont(alias, ruta))
            if alias in pdfmetrics.getRegisteredFontNames():
                fuentes[clave] = alias
        except Exception:
            pass
    return fuentes


def _ruta_logo() -> Optional[str]:
    bases = [
        os.path.join(getattr(sys, "_MEIPASS", ""), "assets", "images"),
        os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "assets",
            "images",
        ),
    ]
    for b in bases:
        p = os.path.join(b, "logo_manarey_brand.png")
        if os.path.exists(p):
            return p
    return None


# ---------------------------------------------------------------- datos
def fmt_precio(v) -> str:
    return "$" + format(int(round(float(v or 0))), ",").replace(",", ".")


def _norm(t) -> str:
    s = unicodedata.normalize("NFKD", str(t or "").strip().lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def _norm_medida(m) -> str:
    return _norm(m).replace(" ", "").replace(".", ",")


def precio_contado(lista: int, pct: float, monto: float) -> Optional[int]:
    """Precio con descuento contado de UNA unidad (None si no tiene)."""
    if (pct or 0) <= 0 and (monto or 0) <= 0:
        return None
    desc = dc.calcular_descuento(
        [{"cantidad": 1, "precio_unitario": lista, "desc_contado_pct": pct,
          "desc_contado_monto": monto}]  # fmt: skip
    )
    return int(lista - desc) if desc > 0 else None


def _etiqueta_descuento(pct: float, monto: float) -> str:
    if (monto or 0) > 0:
        return f"{fmt_precio(monto)} OFF"
    return f"{int(pct) if float(pct).is_integer() else pct}% OFF"


def _es_pino(p: dict) -> bool:
    return "pino" in _norm(p.get("material"))


def es_placard_pino(p: dict) -> bool:
    return _norm(p.get("nombre")).startswith("placard") and _es_pino(p)


def buscar_alzada(placard: dict, productos: List[dict]) -> Optional[dict]:
    """La alzada que va con un placard de pino (misma medida y fabricante)."""
    if not es_placard_pino(placard):
        return None
    med = _norm_medida(placard.get("medida"))
    fab = _norm(placard.get("fabricante"))
    alzadas = [
        a for a in productos
        if _norm(a.get("nombre")).startswith("alzada") and _es_pino(a)
        and _norm_medida(a.get("medida")) == med and _norm(a.get("fabricante")) == fab
        and float(a.get("precio_venta") or 0) > 0
    ]  # fmt: skip
    if not alzadas:
        return None
    nom = _norm(placard.get("nombre"))
    if "corrediz" in nom:
        orden = ["corrediz"]
    elif "alto" in nom:
        orden = ["alzada$"]
    else:
        orden = ["maciza", "alzada$"]
    for clave in orden:
        for a in alzadas:
            an = _norm(a.get("nombre"))
            if (clave == "alzada$" and an == "alzada") or (
                clave != "alzada$" and clave in an
            ):
                return a
    return None


_NO_JUEGO = ("bebe", "oficina", "plegable", "apilable")


def es_silla_de_juego(p: dict) -> bool:
    """Sillas de comedor que se venden por juego (no bebé, oficina, plegable...)."""
    nom = _norm(p.get("nombre"))
    if not (nom.startswith("silla ") or nom.startswith("sillas ")):
        return False
    if any(x in nom for x in _NO_JUEGO):
        return False
    return "plastic" not in _norm(p.get("material"))


def _redondeo_juego(total: int, cantidad: int) -> int:
    """6 x $33.333 = $199.998: en el cartel va $200.000 (la diferencia es del
    redondeo del precio por unidad, a favor del cliente)."""
    mil = int(round(total / 1000.0) * 1000)
    return mil if abs(mil - total) <= cantidad else total


def _nota_silla(lista: int, contado: Optional[int], corta: bool) -> str:
    """Precio por silla, solo con números redondos (33.333 no se muestra)."""
    redondo = lista % 100 == 0
    if contado is not None:
        base = "c/u" if corta else "Precio por silla"
        if redondo:
            return f"{base} {fmt_precio(lista)} · contado {fmt_precio(contado)}"
        return f"{base} en contado: {fmt_precio(contado)}"
    return (
        f"{'c/u' if corta else 'Precio por silla:'} {fmt_precio(lista)}"
        if redondo
        else ""
    )


def _subtitulo(p: dict) -> str:
    partes = []
    med = str(p.get("medida") or "").strip()
    if med and med not in ("-",):
        partes.append(med)
    mat = str(p.get("material") or "").strip()
    if mat and mat not in ("-",):
        partes.append(mat.capitalize())
    col = str(p.get("color") or "").strip()
    if (
        col
        and col not in ("-",)
        and _norm(col) != _norm(p.get("fabricante"))
        and _norm(col) not in ("sin especificar", "sin color", "none")
    ):
        partes.append(col.capitalize())
    return "  ·  ".join(partes)


# ---------------------------------------------------------------- tablas
_NUM = r"(\d+(?:[.,]\d+)?)"


def _medida_cm(m) -> Optional[float]:
    """Primer número de la medida en cm ("1,20m" -> 120, "80cm" -> 80, "1,30" -> 130)."""
    t = _norm_medida(m)
    hallado = re.match(_NUM + r"(cm|mts?|m)?", t)
    if not hallado:
        return None
    v = float(hallado.group(1).replace(",", "."))
    unidad = hallado.group(2) or ""
    if unidad.startswith("m") or (not unidad and v < 10):
        v *= 100
    return v


def _clave_medida(m) -> str:
    """Igual para "1,50" y "1,50m"; distinta para "80cm" y "80x80"."""
    t = _norm_medida(m)
    if "x" in t:
        return t.replace("cm", "")
    cm = _medida_cm(m)
    return format(cm, "g") if cm is not None else t


def medida_legible(m) -> str:
    t = str(m or "").strip()
    n = _norm_medida(t)
    if "x" in n:
        partes = [x for x in n.replace("cm", "").split("x") if x]
        return " x ".join(partes) + (" cm" if "cm" in n else "")
    hallado = re.fullmatch(_NUM + r"(cm|mts?|m)?", n)
    if not hallado:
        return t
    num, unidad = hallado.group(1), hallado.group(2) or ""
    if not unidad:
        unidad = "m" if float(num.replace(",", ".")) < 10 else "cm"
    return f"{num} {'m' if unidad.startswith('m') else 'cm'}"


def clave_familia(p: dict) -> Tuple[str, str, str]:
    """Mismo producto en distintas medidas: nombre + material + fabricante.

    Tolera espacios de más y "reforsado"/"reforzado".
    """
    nom = " ".join(_norm(p.get("nombre")).split()).replace("z", "s")
    return nom, _norm(p.get("material")), _norm(p.get("fabricante"))


def _familias(catalogo: List[dict]) -> Dict[Tuple[str, str, str], List[dict]]:
    out: Dict[Tuple[str, str, str], List[dict]] = {}
    for p in catalogo:
        med = str(p.get("medida") or "").strip()
        if float(p.get("precio_venta") or 0) > 0 and med and med != "-":
            out.setdefault(clave_familia(p), []).append(p)
    return out


def _filas_por_medida(miembros: List[dict]) -> list:
    """(medida, tarjeta, contado, producto) por medida, de menor a mayor.

    Si una medida tiene dos precios distintos queda el más caro.
    """
    por_medida: Dict[str, dict] = {}
    for p in miembros:
        k = _clave_medida(p.get("medida"))
        if not k:
            continue
        actual = por_medida.get(k)
        if actual is None or float(p.get("precio_venta") or 0) > float(
            actual.get("precio_venta") or 0
        ):
            por_medida[k] = p
    filas = []
    for p in por_medida.values():
        lista = int(round(float(p.get("precio_venta") or 0)))
        contado = precio_contado(
            lista,
            float(p.get("desc_contado_pct") or 0),
            float(p.get("desc_contado_monto") or 0),
        )
        filas.append((medida_legible(p.get("medida")), lista, contado, p))

    def orden(f):
        cm = _medida_cm(f[3].get("medida"))
        return (cm if cm is not None else 1e9, _norm_medida(f[3].get("medida")))

    filas.sort(key=orden)
    return filas


def _cartel_tabla(p: dict, filas: list, miembros: Optional[List[dict]] = None) -> dict:
    con_desc = [f[3] for f in filas if f[2] is not None]
    # Todas las fichas (colores, repetidas) con el mismo precio que su fila quedan
    # anotadas como impresas; las de otro precio no.
    impresos = []
    for medida_k, lista, contado, prod in (
        (_clave_medida(f[3].get("medida")), f[1], f[2], f[3]) for f in filas
    ):
        iguales = [
            m
            for m in (miembros or [prod])
            if _clave_medida(m.get("medida")) == medida_k
            and int(round(float(m.get("precio_venta") or 0))) == lista
        ] or [prod]
        impresos += [(m, lista, contado) for m in iguales]
    ref = con_desc[0] if con_desc else p
    mat = str(p.get("material") or "").strip()
    return {
        "_producto": p,
        "_filas_productos": impresos,
        "tipo": "tabla",
        "titulo": " ".join(str(p.get("nombre") or "").split()).upper(),
        "subtitulo": mat.capitalize() if mat and mat != "-" else "",
        "filas": [(f[0], f[1], f[2]) for f in filas],
        "lista": min(f[1] for f in filas),
        "contado": min((f[2] for f in filas if f[2] is not None), default=None),
        "etiqueta": _etiqueta_descuento(
            float(ref.get("desc_contado_pct") or 0),
            float(ref.get("desc_contado_monto") or 0),
        ),
        "partes": [],
        "nota": "",
    }


def construir_carteles(
    productos: List[dict],
    con_alzada: bool = True,
    catalogo: Optional[List[dict]] = None,
    sillas_por_juego: int = 6,
    tabla_medidas: bool = False,
) -> List[dict]:
    """Arma la lista de carteles a partir de dicts de producto.

    Cada producto: nombre, material, medida, color, fabricante, precio_venta,
    desc_contado_pct, desc_contado_monto. ``con_alzada`` busca la alzada de
    los placares de pino en ``catalogo`` (todos los productos del local); si
    no viene, en la misma lista.
    """
    catalogo = catalogo or productos
    carteles = []
    familias = _familias(catalogo) if tabla_medidas else {}
    familias_hechas = set()
    for p in productos:
        lista = int(round(float(p.get("precio_venta") or 0)))
        if lista <= 0:
            continue
        if tabla_medidas and not (
            (int(sillas_por_juego or 0) > 1 and es_silla_de_juego(p))
            or (con_alzada and buscar_alzada(p, catalogo) is not None)
        ):
            fam = clave_familia(p)
            if fam in familias_hechas:
                continue
            miembros = familias.get(fam, [])
            filas = _filas_por_medida(miembros)
            if len(filas) >= 2:
                familias_hechas.add(fam)
                carteles.append(_cartel_tabla(p, filas, miembros))
                continue
        pct = float(p.get("desc_contado_pct") or 0)
        monto = float(p.get("desc_contado_monto") or 0)
        cartel = {
            "_producto": p,
            "titulo": str(p.get("nombre") or "").strip().upper(),
            "subtitulo": _subtitulo(p),
            "lista": lista,
            "contado": precio_contado(lista, pct, monto),
            "etiqueta": _etiqueta_descuento(pct, monto),
            "partes": [],
            "nota": "",
        }
        n = int(sillas_por_juego or 0)
        if n > 1 and es_silla_de_juego(p):
            juego = float(p.get("precio_juego") or 0) if n == dc.JUEGO else 0
            juego_contado = float(p.get("precio_juego_contado") or 0) if juego else 0
            item = [{"cantidad": n, "precio_unitario": lista, "desc_contado_pct": pct,
                     "desc_contado_monto": monto, "precio_juego": juego,
                     "precio_juego_contado": juego_contado}]  # fmt: skip
            total = lista * n - dc.descuento_juego(item)
            desc = dc.calcular_descuento(item)
            unidad = precio_contado(lista, pct, monto)
            cartel.update(
                {
                    "subtitulo": f"Juego de {n} sillas"
                    + (f"  ·  {cartel['subtitulo']}" if cartel["subtitulo"] else ""),
                    "lista": _redondeo_juego(total, n),
                    "contado": (total - desc) if desc > 0 else None,
                    "nota": _nota_silla(lista, unidad, corta=False),
                    "nota_corta": _nota_silla(lista, unidad, corta=True),
                }
            )
        alzada = buscar_alzada(p, catalogo) if con_alzada else None
        if alzada is not None:
            a_lista = int(round(float(alzada.get("precio_venta") or 0)))
            a_pct = float(alzada.get("desc_contado_pct") or 0)
            a_monto = float(alzada.get("desc_contado_monto") or 0)
            items = [
                {"cantidad": 1, "precio_unitario": lista, "desc_contado_pct": pct,
                 "desc_contado_monto": monto},
                {"cantidad": 1, "precio_unitario": a_lista, "desc_contado_pct": a_pct,
                 "desc_contado_monto": a_monto},
            ]  # fmt: skip
            total = lista + a_lista
            desc_total = dc.calcular_descuento(items)
            cartel.update(
                {
                    "titulo": str(p.get("nombre") or "").strip().upper() + " + ALZADA",
                    "lista": total,
                    "contado": (total - desc_total) if desc_total > 0 else None,
                    "partes": [
                        ("Placard", lista, precio_contado(lista, pct, monto)),
                        ("Alzada", a_lista, precio_contado(a_lista, a_pct, a_monto)),
                    ],
                }
            )
        carteles.append(cartel)
    return carteles


# ---------------------------------------------------------------- dibujo
class _Dibujante:
    def __init__(self, c: canvas.Canvas, mostrar_cuotas: bool):
        self.c = c
        self.f = _registrar_fuentes()
        self.mostrar_cuotas = mostrar_cuotas
        ruta = _ruta_logo()
        try:
            self.logo = ImageReader(ruta) if ruta else None
        except Exception:  # sin logo antes que sin carteles
            self.logo = None

    # -- utilidades de texto
    def _ancho(self, texto, fuente, tam):
        return pdfmetrics.stringWidth(texto, fuente, tam)

    def _ajustar(self, texto, fuente, tam_max, ancho_max, tam_min=4):
        w = self._ancho(texto, fuente, 1)
        if w <= 0:
            return tam_max
        return max(tam_min, min(tam_max, ancho_max / w))

    def _texto_centrado(self, texto, cx, y, fuente, tam, color):
        self.c.setFillColorRGB(*color)
        self.c.setFont(fuente, tam)
        self.c.drawCentredString(cx, y, texto)

    def _titulo(self, texto, cx, y_top, ancho, alto_max, tam_max):
        """Nombre del producto en 1 o 2 líneas, lo más grande que entre."""
        fuente = self.f["negrita"]
        t1 = self._ajustar(texto, fuente, tam_max, ancho)
        lineas = [texto]
        palabras = texto.split()
        if t1 < tam_max * 0.72 and len(palabras) > 1:
            mejor = None
            for i in range(1, len(palabras)):
                a, b = " ".join(palabras[:i]), " ".join(palabras[i:])
                t = min(self._ajustar(a, fuente, tam_max, ancho),
                        self._ajustar(b, fuente, tam_max, ancho))  # fmt: skip
                if mejor is None or t > mejor[0]:
                    mejor = (t, [a, b])
            if mejor and mejor[0] > t1:
                t1, lineas = mejor
        t1 = min(t1, alto_max / (len(lineas) * 1.1))
        y = y_top - t1 * 0.9
        for ln in lineas:
            self._texto_centrado(ln, cx, y, fuente, t1, TINTA)
            y -= t1 * 1.1
        return y + t1 * 1.1 - t1 * 0.3

    def _marco(self, x, y, w, h):
        """Hoja blanca, borde dorado fino y franja dorada abajo."""
        c = self.c
        u = min(w, h)
        pad = u * 0.025
        r = u * 0.025
        c.setFillColorRGB(*BLANCO)
        c.setStrokeColorRGB(*ORO)
        c.setLineWidth(max(1.2, u * 0.012))
        c.roundRect(x + pad, y + pad, w - 2 * pad, h - 2 * pad, r, stroke=1, fill=1)
        franja = max(3.0, u * 0.03)
        c.setFillColorRGB(*ORO)
        c.rect(x + pad, y + pad, w - 2 * pad, franja, stroke=0, fill=1)
        self._franja = franja
        return pad + u * 0.035

    def _logo(self, cx, y_top, alto, ancho_max=None):
        """Logo con la corona y "MANAREY" ocupando ``alto`` (el PNG tiene aire)."""
        if not self.logo or alto <= 0:
            return y_top
        lado = alto / 0.45  # el dibujo ocupa ~45% del alto de la imagen
        if ancho_max:
            lado = min(lado, ancho_max / 0.76)  # y ~76% del ancho
        self.c.drawImage(self.logo, cx - lado / 2, y_top + lado * 0.19 - lado, lado, lado,
                         mask="auto", preserveAspectRatio=True)  # fmt: skip
        return y_top - lado * 0.45

    def _filete(self, cx, y, ancho):
        c = self.c
        c.setStrokeColorRGB(*ORO)
        c.setLineWidth(0.8)
        c.line(cx - ancho / 2, y, cx + ancho / 2, y)

    def _etiqueta(self, cx, y, alto, texto):
        """Etiqueta roja "10% OFF" (rectángulo con punta, como las de precio)."""
        c = self.c
        fuente = self.f["precio"]
        t = alto * 0.62
        ancho = self._ancho(texto, fuente, t) + alto * 1.1
        x0 = cx - ancho / 2
        punta = alto * 0.35
        c.setFillColorRGB(*ROJO)
        p = c.beginPath()
        p.moveTo(x0 + punta, y)
        p.lineTo(x0 + ancho, y)
        p.lineTo(x0 + ancho, y + alto)
        p.lineTo(x0 + punta, y + alto)
        p.lineTo(x0, y + alto / 2)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
        c.setFillColorRGB(*BLANCO)
        c.circle(x0 + punta * 1.05, y + alto / 2, alto * 0.09, stroke=0, fill=1)
        self._texto_centrado(
            texto, cx + punta * 0.35, y + (alto - t * 0.72) / 2, fuente, t, BLANCO
        )

    # -- bloque de precios: centrado en el alto disponible; devuelve la y final
    def _precios(self, cartel, cx, y_top, ancho, alto):
        lista, contado = cartel["lista"], cartel["contado"]
        fp, fn, ft = self.f["precio"], self.f["negrita"], self.f["texto"]
        # Como en los flyers: sin el valor de la cuota (dividido por 3 no da redondo)
        cuota_txt = (
            "en 3 cuotas sin interés"
            if contado is not None
            else "Hasta 3 cuotas sin interés"
        )
        if contado is not None:
            et = alto * 0.12
            t_med = self._ajustar(TXT_CONTADO, ft, alto * 0.065, ancho * 0.95)
            txt = fmt_precio(contado)
            tp = self._ajustar(txt, fp, alto * 0.34, ancho * 0.96)
            txt2 = f"Con tarjeta de crédito  {fmt_precio(lista)}"
            t2 = self._ajustar(txt2, fn, alto * 0.085, ancho * 0.95)
            t3 = (
                self._ajustar(cuota_txt, ft, alto * 0.06, ancho * 0.9)
                if self.mostrar_cuotas
                else 0
            )
            total = (
                et
                + alto * 0.03
                + t_med
                + alto * 0.04
                + tp * 0.74
                + alto * 0.08
                + t2
                + t3 * 1.4
            )
            total += alto * 0.1 if cartel.get("nota") else 0
            y = y_top - max(0, (alto - total) / 2)
            self._etiqueta(cx, y - et, et, cartel["etiqueta"])
            y -= et + alto * 0.03 + t_med * 0.8
            self._texto_centrado(TXT_CONTADO, cx, y, ft, t_med, GRIS)
            y -= alto * 0.04 + tp * 0.74
            self._texto_centrado(txt, cx, y, fp, tp, ROJO)
            y -= alto * 0.045
            self.c.setStrokeColorRGB(0.82, 0.82, 0.82)
            self.c.setLineWidth(0.6)
            self.c.line(cx - ancho * 0.4, y, cx + ancho * 0.4, y)
            y -= alto * 0.035 + t2 * 0.8
            self._texto_centrado(txt2, cx, y, fn, t2, TINTA)
            if self.mostrar_cuotas:
                y -= t3 * 1.35
                self._texto_centrado(cuota_txt, cx, y, ft, t3, GRIS)
            return self._nota(cartel, cx, y, ancho, alto)
        txt = fmt_precio(lista)
        tp = self._ajustar(txt, fp, alto * 0.40, ancho * 0.96)
        t3 = (
            self._ajustar(cuota_txt, ft, alto * 0.07, ancho * 0.9)
            if self.mostrar_cuotas
            else 0
        )
        total = tp * 0.74 + t3 * 1.6 + (alto * 0.1 if cartel.get("nota") else 0)
        y = y_top - max(0, (alto - total) / 2) - tp * 0.74
        self._texto_centrado(txt, cx, y, fp, tp, TINTA)
        if self.mostrar_cuotas:
            y -= t3 * 1.6
            self._texto_centrado(cuota_txt, cx, y, ft, t3, GRIS)
        return self._nota(cartel, cx, y, ancho, alto)

    def _nota(self, cartel, cx, y, ancho, alto):
        nota = cartel.get("nota") or ""
        if not nota:
            return y
        t = self._ajustar(nota, self.f["negrita"], alto * 0.06, ancho * 0.96)
        if t < MIN_PT and cartel.get("nota_corta"):
            nota = cartel["nota_corta"]
            t = self._ajustar(nota, self.f["negrita"], alto * 0.06, ancho * 0.96)
        t = max(t, MIN_PT - 0.5)
        y -= t * 1.6
        self._texto_centrado(nota, cx, y, self.f["negrita"], t, ORO_OSCURO)
        return y

    def _partes(self, cartel, x, y_top, ancho, alto):
        """Tabla chica: precio de cada pieza por separado (nunca menos de 7 pt)."""
        partes = cartel["partes"]
        if not partes:
            return y_top
        c = self.c
        fn, ft = self.f["negrita"], self.f["texto"]
        hay_contado = any(p[2] is not None for p in partes)
        col_t = 0.66 if hay_contado else 0.97
        # letra: la más grande que entre a lo ancho, con piso de 7 pt
        muestra = (
            "Placard "
            + fmt_precio(max(p[1] for p in partes))
            + "  "
            + fmt_precio(max(p[1] for p in partes))
        )
        tam = self._ajustar(
            muestra,
            fn,
            min(alto / (len(partes) + 1.4) * 0.55, ancho * 0.07),
            ancho * 0.97,
        )
        tam = max(MIN_PT, tam)
        enc = max(MIN_PT - 0.5, tam * 0.8)
        fila = max(tam * 1.45, min(alto / (len(partes) + 1.2), tam * 2.4))
        y = y_top - enc * 1.3
        c.setFillColorRGB(*GRIS)
        c.setFont(ft, enc)
        c.drawString(x + ancho * 0.02, y, "Por separado")
        c.drawRightString(x + ancho * col_t, y, "Tarjeta")
        if hay_contado:
            c.drawRightString(x + ancho * 0.99, y, "Contado")
        c.setStrokeColorRGB(*ORO)
        c.setLineWidth(0.6)
        c.line(x, y - enc * 0.45, x + ancho, y - enc * 0.45)
        y -= enc * 0.45
        for nombre, lista, contado in partes:
            y -= fila
            c.setFillColorRGB(*TINTA)
            c.setFont(fn, tam)
            c.drawString(x + ancho * 0.02, y, nombre)
            c.drawRightString(x + ancho * col_t, y, fmt_precio(lista))
            if contado is not None:
                c.setFillColorRGB(*ROJO)
                c.drawRightString(x + ancho * 0.99, y, fmt_precio(contado))
        return y - fila * 0.4

    def _tabla(self, cartel, x, y_top, ancho, alto):
        """Varias medidas: etiqueta, tabla Medida / Tarjeta / Contado y cuotas."""
        c = self.c
        fp, fn, ft = self.f["precio"], self.f["negrita"], self.f["texto"]
        filas = cartel["filas"]
        hay_contado = any(f[2] is not None for f in filas)
        cx = x + ancho / 2
        y = y_top
        if hay_contado:
            et = min(alto * 0.075, ancho * 0.09)
            self._etiqueta(cx, y - et, et, cartel["etiqueta"])
            y -= et * 1.25
            t_med = max(MIN_PT, self._ajustar(TXT_CONTADO, ft, et * 0.55, ancho * 0.95))
            y -= t_med
            self._texto_centrado(TXT_CONTADO, cx, y, ft, t_med, GRIS)
            y -= t_med * 0.6
        pie = ""
        t_pie = 0.0
        if self.mostrar_cuotas:
            pie = "Tarjeta de crédito: hasta 3 cuotas sin interés"
            t_pie = max(MIN_PT, self._ajustar(pie, ft, alto * 0.04, ancho * 0.95))
        disponible = y - (y_top - alto) - t_pie * 1.8
        enc_alto = 0.75
        fila = disponible / (len(filas) + enc_alto + 0.2)
        # Columnas: medida | tarjeta | contado (el contado, más grande y en rojo)
        if hay_contado:
            x_med, x_tar, x_con = x + ancho * 0.03, x + ancho * 0.60, x + ancho * 0.97
        else:
            x_med, x_tar, x_con = x + ancho * 0.05, x + ancho * 0.95, None
        mas_larga = max((f[0] for f in filas), key=len)
        mayor = fmt_precio(max(f[1] for f in filas))
        t = min(fila * 0.62, ancho * 0.075)
        t = self._ajustar(mas_larga, fn, t, ancho * (0.30 if hay_contado else 0.45))
        t = self._ajustar(mayor, fn, t, ancho * (0.26 if hay_contado else 0.45))
        t = max(MIN_PT, t)
        t_con = t
        if hay_contado:
            t_con = min(fila * 0.72, self._ajustar(mayor, fp, t * 1.25, ancho * 0.34))
            t_con = max(t, t_con)
        t_enc = max(MIN_PT - 0.5, min(t * 0.72, fila * 0.5))
        # Encabezado
        y -= fila * enc_alto * 0.8
        c.setFillColorRGB(*GRIS)
        c.setFont(ft, t_enc)
        c.drawString(x_med, y, "Medida")
        if hay_contado:
            c.drawRightString(x_tar, y, "Tarjeta")
            c.setFillColorRGB(*ROJO)
            c.setFont(fn, t_enc)
            c.drawRightString(x_con, y, "Contado")
        else:
            c.drawRightString(x_tar, y, "Precio")
        y -= fila * enc_alto * 0.35
        c.setStrokeColorRGB(*ORO)
        c.setLineWidth(0.8)
        c.line(x, y, x + ancho, y)
        for i, (medida, lista, contado) in enumerate(filas):
            if i % 2 == 0:
                c.setFillColorRGB(0.97, 0.95, 0.91)
                c.rect(x, y - fila, ancho, fila, stroke=0, fill=1)
            base = y - fila / 2 - t * 0.35
            c.setFillColorRGB(*TINTA)
            c.setFont(fn, t)
            c.drawString(x_med, base, medida)
            c.drawRightString(x_tar, base, fmt_precio(lista))
            if x_con is not None:
                if contado is not None:
                    c.setFillColorRGB(*ROJO)
                    c.setFont(fp, t_con)
                    c.drawRightString(
                        x_con, y - fila / 2 - t_con * 0.36, fmt_precio(contado)
                    )
                else:
                    c.setFillColorRGB(*GRIS)
                    c.setFont(ft, t)
                    c.drawRightString(x_con, base, "—")
            y -= fila
        c.setStrokeColorRGB(*ORO)
        c.setLineWidth(0.6)
        c.line(x, y, x + ancho, y)
        if pie:
            y -= t_pie * 1.5
            self._texto_centrado(pie, cx, y, ft, t_pie, GRIS)
        return y

    # -- cartel completo
    def cartel(self, cartel, x, y, w, h):
        pad = self._marco(x, y, w, h)
        ix, iy, iw, ih = (
            x + pad,
            y + pad + self._franja,
            w - 2 * pad,
            h - 2 * pad - self._franja,
        )
        if w > h * 1.15:
            self._horizontal(cartel, ix, iy, iw, ih)
        else:
            self._vertical(cartel, ix, iy, iw, ih)

    def _vertical(self, cartel, x, y, w, h):
        cx = x + w / 2
        top = y + h
        con_partes = bool(cartel["partes"])
        es_tabla = cartel.get("tipo") == "tabla"
        alto_logo = 0.10 if es_tabla else (0.12 if con_partes else 0.14)
        y_cur = self._logo(cx, top, h * alto_logo, w * 0.55)
        self._filete(cx, y_cur - h * 0.015, w * 0.5)
        y_cur = self._titulo(cartel["titulo"], cx, y_cur - h * 0.04, w * 0.94,
                             h * 0.17, h * 0.085)  # fmt: skip
        if cartel["subtitulo"]:
            t = self._ajustar(cartel["subtitulo"], self.f["texto"], h * 0.042, w * 0.9)
            y_cur -= t * 1.25
            self._texto_centrado(
                cartel["subtitulo"], cx, y_cur, self.f["texto"], t, GRIS
            )
        libre = y_cur - y - h * 0.02
        if cartel.get("tipo") == "tabla":
            self._tabla(
                cartel, x + w * 0.02, y_cur - h * 0.025, w * 0.96, libre - h * 0.01
            )
            return
        if con_partes:
            y_fin = self._precios(cartel, cx, y_cur - h * 0.02, w * 0.94, libre * 0.62)
            self._partes(
                cartel, x + w * 0.04, y_fin - h * 0.01, w * 0.92, y_fin - y - h * 0.02
            )
        else:
            self._precios(cartel, cx, y_cur - h * 0.02, w * 0.94, libre)

    def _horizontal(self, cartel, x, y, w, h):
        izq = w * 0.42
        cx = x + izq / 2
        top = y + h
        con_partes = bool(cartel["partes"])
        y_cur = self._logo(cx, top, h * (0.15 if con_partes else 0.24), izq * 0.75)
        self._filete(cx, y_cur - h * 0.02, izq * 0.6)
        y_cur = self._titulo(cartel["titulo"], cx, y_cur - h * 0.05, izq * 0.95,
                             h * 0.30, h * 0.15)  # fmt: skip
        if cartel["subtitulo"]:
            t = self._ajustar(
                cartel["subtitulo"], self.f["texto"], h * 0.065, izq * 0.92
            )
            y_cur -= t * 1.3
            self._texto_centrado(
                cartel["subtitulo"], cx, y_cur, self.f["texto"], t, GRIS
            )
        if con_partes:
            self._partes(
                cartel,
                x + izq * 0.02,
                y_cur - h * 0.02,
                izq * 0.96,
                y_cur - y - h * 0.03,
            )
        c = self.c
        c.setStrokeColorRGB(*ORO)
        c.setLineWidth(max(0.6, h * 0.006))
        c.line(x + izq + w * 0.01, y + h * 0.08, x + izq + w * 0.01, y + h * 0.92)
        der_x = x + izq + w * 0.03
        der_w = w - izq - w * 0.03
        if cartel.get("tipo") == "tabla":
            self._tabla(cartel, der_x, top - h * 0.02, der_w * 0.98, h * 0.96)
            return
        self._precios(cartel, der_x + der_w / 2, top - h * 0.04, der_w * 0.95, h * 0.92)


def generar_pdf(
    carteles: List[dict],
    ruta: str,
    tamanio: str = TAMANIO_DEFECTO,
    copias: int = 1,
    mostrar_cuotas: bool = True,
) -> str:
    """Genera el PDF con todos los carteles y devuelve la ruta."""
    conf = TAMANIOS.get(tamanio) or TAMANIOS[TAMANIO_DEFECTO]
    cols, filas = conf["cols"], conf["filas"]
    ancho_hoja, alto_hoja = A4
    cw = (ancho_hoja - 2 * MARGEN_HOJA) / cols
    ch = (alto_hoja - 2 * MARGEN_HOJA) / filas
    por_hoja = cols * filas
    lista = [c for c in carteles for _ in range(max(1, int(copias or 1)))]
    os.makedirs(os.path.dirname(os.path.abspath(ruta)), exist_ok=True)
    cv = canvas.Canvas(ruta, pagesize=A4)
    cv.setTitle("Carteles de precios - Manarey")
    d = _Dibujante(cv, mostrar_cuotas)
    for i, cartel in enumerate(lista):
        pos = i % por_hoja
        if i > 0 and pos == 0:
            cv.showPage()
        col, fila = pos % cols, pos // cols
        x = MARGEN_HOJA + col * cw
        y = alto_hoja - MARGEN_HOJA - (fila + 1) * ch
        d.cartel(cartel, x, y, cw, ch)
        if pos == por_hoja - 1 or i == len(lista) - 1:
            _lineas_de_corte(cv, cols, filas, cw, ch)
    if not lista:
        cv.setFont("Helvetica", 14)
        cv.drawString(MARGEN_HOJA, alto_hoja / 2, "No hay productos seleccionados.")
    cv.save()
    return ruta


def _lineas_de_corte(cv, cols, filas, cw, ch):
    cv.saveState()
    cv.setStrokeColorRGB(0.7, 0.7, 0.7)
    cv.setLineWidth(0.4)
    cv.setDash(3, 3)
    ancho_hoja, alto_hoja = A4
    for i in range(1, cols):
        x = MARGEN_HOJA + i * cw
        cv.line(x, MARGEN_HOJA * 0.4, x, alto_hoja - MARGEN_HOJA * 0.4)
    for j in range(1, filas):
        y = alto_hoja - MARGEN_HOJA - j * ch
        cv.line(MARGEN_HOJA * 0.4, y, ancho_hoja - MARGEN_HOJA * 0.4, y)
    cv.restoreState()
