"""Celda de precio con el precio de contado debajo (Stock y buscador de la venta).

El texto de la celda sigue siendo el precio de tarjeta ("$34.000"): otras
partes de las pantallas lo leen. El precio de contado (efectivo, QR /
transferencia, débito) solo se DIBUJA abajo, en rojo.
"""
from __future__ import annotations

import re
from typing import Optional, Tuple

from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
)

from utils.fondo_filas import pintar_fondo

# (pct, monto fijo, precio juego de 6, precio juego de 6 en contado)
ROL_DESC_CONTADO = Qt.ItemDataRole.UserRole + 91

ROJO = QColor(248, 113, 113)
VERDE = QColor(34, 197, 94)


def fmt(v) -> str:
    return "$" + format(int(v or 0), ",").replace(",", ".")


def datos_desc(p: dict) -> tuple:
    """Lo que se guarda en ROL_DESC_CONTADO a partir de un producto."""
    return (
        float(p.get("desc_contado_pct") or 0),
        float(p.get("desc_contado_monto") or 0),
        float(p.get("precio_juego") or 0),
        float(p.get("precio_juego_contado") or 0),
    )


def contado_unidad(lista: int, pct: float, monto: float) -> Optional[int]:
    """Precio de contado de una unidad, o None si no tiene descuento."""
    if (pct or 0) <= 0 and (monto or 0) <= 0:
        return None
    from models import descuento_contado as dc

    desc = dc.calcular_descuento(
        [{"cantidad": 1, "precio_unitario": int(lista), "desc_contado_pct": pct,
          "desc_contado_monto": monto}]  # fmt: skip
    )
    return int(lista - desc) if desc > 0 else None


def tooltip_precios(lista: int, datos: tuple) -> str:
    """Detalle de precios para el cartelito del mouse (sin montos de descuento)."""
    from models import descuento_contado as dc

    pct, monto, juego, juego_c = datos
    lineas = [f"Tarjeta de crédito (3 cuotas): {fmt(lista)}"]
    contado = contado_unidad(lista, pct, monto)
    if contado is not None:
        lineas.append(f"Efectivo, QR / transferencia o débito: {fmt(contado)}")
    else:
        lineas.append("Sin descuento en contado (mismo precio)")
    if juego > 0:
        it6 = {"cantidad": 6, "precio_unitario": int(lista), "desc_contado_pct": pct,
               "desc_contado_monto": monto, "precio_juego": juego,
               "precio_juego_contado": juego_c}  # fmt: skip
        t6 = int(lista) * 6 - dc.descuento_juego([it6])
        c6 = t6 - dc.calcular_descuento([it6])
        lineas.append(f"Juego de 6: {fmt(t6)}  ·  contado {fmt(c6)}")
    return "\n".join(lineas)


def precios_de_celda(index) -> Optional[Tuple[int, int]]:
    """(tarjeta, contado) a partir del texto de la celda y sus datos de descuento."""
    datos = index.data(ROL_DESC_CONTADO)
    if not datos:
        return None
    digitos = re.sub(r"\D", "", str(index.data(Qt.ItemDataRole.DisplayRole) or ""))
    if not digitos:
        return None
    lista = int(digitos)
    contado = contado_unidad(lista, float(datos[0] or 0), float(datos[1] or 0))
    if contado is None:
        return None
    return lista, contado


class PrecioDelegate(QStyledItemDelegate):
    """Arriba el precio de tarjeta; abajo, en rojo y del mismo tamaño, "Contado $X".

    En filas bajas (densidad compacta) va todo en un renglón.
    """

    @staticmethod
    def _fuentes(base: QFont) -> Tuple[QFont, QFont]:
        f1 = QFont(base)
        f1.setBold(True)
        f2 = QFont(base)
        f2.setBold(True)
        # Stock pone la letra en píxeles (pointSizeF() da -1): se respeta tal cual.
        if base.pixelSize() > 0:
            f2.setPixelSize(max(12, base.pixelSize()))
        elif base.pointSizeF() > 0:
            f2.setPointSizeF(max(9.0, base.pointSizeF()))
        return f1, f2

    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        precios = precios_de_celda(index)
        if precios is None:
            return hint
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        _f1, f2 = self._fuentes(opt.font)
        ancho = QFontMetrics(f2).horizontalAdvance(f"Contado {fmt(precios[1])}") + 20
        hint.setWidth(max(hint.width(), ancho))
        return hint

    def paint(self, painter, option, index):
        precios = precios_de_celda(index)
        pintar_fondo(painter, option, index)
        if precios is None:
            return super().paint(painter, option, index)
        _lista, contado = precios
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        texto = opt.text
        opt.text = ""
        estilo = opt.widget.style() if opt.widget else QApplication.style()
        estilo.drawControl(
            QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget
        )
        painter.save()
        r = option.rect.adjusted(4, 1, -8, -1)
        f1, f2 = self._fuentes(opt.font)
        color = index.data(Qt.ItemDataRole.ForegroundRole)
        color_lista = (
            color.color()
            if hasattr(color, "color")
            else (color if isinstance(color, QColor) else VERDE)
        )
        txt_contado = f"Contado {fmt(contado)}"
        if r.height() >= 30:
            mitad = r.height() // 2
            painter.setFont(f1)
            painter.setPen(color_lista)
            painter.drawText(
                QRect(r.left(), r.top(), r.width(), mitad + 1),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
                texto,
            )
            painter.setFont(f2)
            painter.setPen(ROJO)
            painter.drawText(
                QRect(r.left(), r.top() + mitad, r.width(), r.height() - mitad),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop,
                txt_contado,
            )
        else:
            painter.setFont(f1)
            painter.setPen(color_lista)
            painter.drawText(
                r, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, texto
            )
            ancho = painter.fontMetrics().horizontalAdvance(texto) + 10
            painter.setFont(f2)
            painter.setPen(ROJO)
            painter.drawText(
                r.adjusted(0, 0, -ancho, 0),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                txt_contado,
            )
        painter.restore()
