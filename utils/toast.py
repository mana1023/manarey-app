"""Componente para mostrar notificaciones toast.

Tarjeta oscura con sombra suave. Si se indica un ``tipo`` ("ok", "error", "alerta" o
"info") muestra un ícono de color a la izquierda en lugar de un emoji en el texto.
"""

from PySide6.QtCore import (
    QEasingCurve,
    QParallelAnimationGroup,
    QPoint,
    QPropertyAnimation,
    Qt,
    QTimer,
)
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath
from PySide6.QtWidgets import QFrame, QLabel

from utils import iconos

_ICONO_TIPO = {"ok": "ok", "error": "error", "alerta": "alerta", "info": "info"}
_SOMBRA = 8  # margen transparente para la sombra
_PAD_X, _PAD_Y = 18, 13
_ICONO = 20


class Toast(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)

        self.setWindowFlags(Qt.FramelessWindowHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)

        self._tipo = None
        self._fin_conectado = False
        self.label = QLabel(self)
        self.label.setWordWrap(True)
        self.label.setMaximumWidth(520)
        self.label.setStyleSheet(
            "color: #F1F1F6; font-size: 13px; background: transparent;"
        )

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.hide)

        # Aparece con un fundido y sube unos píxeles; se va con fundido
        self.animation = QPropertyAnimation(self, b"windowOpacity")
        self.animation.setDuration(240)
        self.animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._pos_anim = QPropertyAnimation(self, b"pos")
        self._pos_anim.setDuration(240)
        self._pos_anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._grupo = QParallelAnimationGroup(self)
        self._grupo.addAnimation(self.animation)
        self._grupo.addAnimation(self._pos_anim)

    def show_message(self, message, duration=2000, tipo=None):
        """Muestra un mensaje por la duración especificada (ms)."""
        self._tipo = tipo if tipo in _ICONO_TIPO else None
        self.label.setText(message)
        self.label.adjustSize()

        ancho_icono = (_ICONO + 10) if self._tipo else 0
        cuerpo_w = _PAD_X * 2 + ancho_icono + self.label.width()
        cuerpo_h = max(self.label.height(), _ICONO) + _PAD_Y * 2
        self.resize(cuerpo_w + _SOMBRA * 2, cuerpo_h + _SOMBRA * 2)
        self.label.move(
            _SOMBRA + _PAD_X + ancho_icono,
            _SOMBRA + (cuerpo_h - self.label.height()) // 2,
        )

        destino = self.pos()
        if self.parent():
            centro = self.parent().mapToGlobal(self.parent().rect().center())
            destino = QPoint(
                centro.x() - self.width() // 2, centro.y() - self.height() // 2
            )

        self._grupo.stop()
        self._desconectar_fin()
        self.move(destino + QPoint(0, 10))
        self.animation.setStartValue(0.0)
        self.animation.setEndValue(1.0)
        self._pos_anim.setStartValue(destino + QPoint(0, 10))
        self._pos_anim.setEndValue(destino)
        self.setWindowOpacity(0.0)
        self.show()
        self._grupo.start()
        self.timer.start(duration)

    def hide(self):
        """Oculta el toast con un fundido."""
        self._grupo.stop()
        self._desconectar_fin()
        self.animation.setStartValue(self.windowOpacity())
        self.animation.setEndValue(0.0)
        self._pos_anim.setStartValue(self.pos())
        self._pos_anim.setEndValue(self.pos())
        self.animation.finished.connect(super().hide)
        self._fin_conectado = True
        self._grupo.start()

    def _desconectar_fin(self):
        if self._fin_conectado:
            try:
                self.animation.finished.disconnect()
            except Exception:
                pass
            self._fin_conectado = False

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width() - 2 * _SOMBRA, self.height() - 2 * _SOMBRA

        # Sombra suave (capas translúcidas)
        p.setPen(Qt.NoPen)
        for i, alfa in enumerate((10, 14, 18)):
            d = 6 - i * 2
            ruta = QPainterPath()
            ruta.addRoundedRect(
                _SOMBRA - d + 0.0,
                _SOMBRA - d + 3.0,
                w + 2 * d,
                h + 2 * d,
                14 + d,
                14 + d,
            )
            p.setBrush(QColor(0, 0, 0, alfa))
            p.drawPath(ruta)

        # Cuerpo
        cuerpo = QPainterPath()
        cuerpo.addRoundedRect(_SOMBRA, _SOMBRA, w, h, 14, 14)
        p.setBrush(QColor(30, 32, 42))
        p.setPen(QColor(255, 255, 255, 22))
        p.drawPath(cuerpo)

        # Ícono de estado
        if self._tipo:
            color = iconos.COLOR_TIPO.get(self._tipo, iconos.INFO)
            pm = iconos.pixmap(_ICONO_TIPO[self._tipo], color, _ICONO)
            p.drawPixmap(_SOMBRA + _PAD_X, _SOMBRA + (h - _ICONO) // 2, pm)
        p.end()
