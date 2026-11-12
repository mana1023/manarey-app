"""Fondo de color para filas de tabla que SOBREVIVE a las hojas de estilo.

Las tablas de Manarey tienen reglas ``QTableWidget::item:hover`` / ``:selected`` con
``background``. Con eso, Qt ignora ``item.setBackground(...)``: el color queda en el
modelo pero no se ve (se comprobó con capturas con fuentes reales). Este delegado
pinta el color guardado en ``ROL_FONDO`` antes de dibujar la celda.

Uso::

    tabla.setItemDelegate(FondoDelegate(tabla))
    item.setData(ROL_FONDO, QColor(245, 158, 11, 90))
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QStyledItemDelegate

ROL_FONDO = Qt.ItemDataRole.UserRole + 90


def pintar_fondo(painter, option, index) -> None:
    """Rellena la celda con el color de ``ROL_FONDO`` (si tiene)."""
    color = index.data(ROL_FONDO)
    if isinstance(color, QColor) and color.isValid():
        painter.save()
        painter.fillRect(option.rect, color)
        painter.restore()


class FondoDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        pintar_fondo(painter, option, index)
        super().paint(painter, option, index)
