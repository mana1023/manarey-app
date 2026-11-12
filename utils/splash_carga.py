"""Pantalla de carga de Manarey.

Reemplaza al QSplashScreen del arranque. Es deliberadamente genérica: no dice qué se está
cargando (base de datos, vistas, etc.), solo muestra la marca y una animación suave.

Mantiene la interfaz mínima de QSplashScreen que usa app.py (show, hide, showMessage,
finish), así el resto del arranque no cambia. ``showMessage`` ignora el texto a propósito.

La animación depende del reloj (no de un contador de cuadros), así que se ve fluida aunque
el hilo principal esté ocupado y solo repinte de a ratos.
"""

import math
import os

from PySide6.QtCore import (
    QEasingCurve,
    QElapsedTimer,
    QPointF,
    QPropertyAnimation,
    QRectF,
    Qt,
    QTimer,
)
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PySide6.QtWidgets import QApplication, QWidget

_ORO = QColor("#E6B800")
_ANCHO, _ALTO = 520, 340
_MARGEN = 14  # espacio transparente alrededor para que no se corte el brillo


class PantallaCarga(QWidget):
    def __init__(self, logo_path: str = ""):
        super().__init__(
            None,
            Qt.WindowType.SplashScreen
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(_ANCHO + 2 * _MARGEN, _ALTO + 2 * _MARGEN)

        self._logo = QPixmap()
        try:
            if logo_path and os.path.exists(logo_path):
                self._logo = QPixmap(logo_path)
        except Exception:
            pass

        self._reloj = QElapsedTimer()
        self._reloj.start()
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self.update)
        self._anim_salida = None

    # ── interfaz tipo QSplashScreen ───────────────────────────────────────────
    def show(self):
        self._centrar()
        super().show()
        self._timer.start()
        self.repaint()

    def showMessage(self, *_args, **_kwargs):
        """El texto se ignora a propósito (la pantalla no dice qué carga).

        Cada llamada marca un punto donde el arranque cede el control, así que
        aprovechamos para repintar y que la animación avance.
        """
        try:
            self.repaint()
        except Exception:
            pass

    def hide(self):
        self._timer.stop()
        super().hide()

    def finish(self, _ventana=None):
        """Se desvanece y se cierra (la animación corre cuando vuelve el event loop)."""
        try:
            self._timer.start()
            anim = QPropertyAnimation(self, b"windowOpacity", self)
            anim.setDuration(220)
            anim.setStartValue(1.0)
            anim.setEndValue(0.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.finished.connect(self._cerrar)
            self._anim_salida = anim
            anim.start()
            # Red de seguridad: si por algo la animación no corre, igual se cierra.
            QTimer.singleShot(1200, self._cerrar)
        except Exception:
            self._cerrar()

    def _cerrar(self):
        try:
            self._timer.stop()
            self.close()
        except Exception:
            pass

    # ── dibujo ────────────────────────────────────────────────────────────────
    def _centrar(self):
        try:
            pantalla = QApplication.primaryScreen()
            if pantalla is not None:
                g = pantalla.availableGeometry()
                self.move(
                    g.x() + (g.width() - self.width()) // 2,
                    g.y() + (g.height() - self.height()) // 2,
                )
        except Exception:
            pass

    def paintEvent(self, _event):
        t = self._reloj.elapsed() / 1000.0
        p = QPainter(self)
        p.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
            | QPainter.RenderHint.TextAntialiasing
        )
        caja = QRectF(_MARGEN, _MARGEN, _ANCHO, _ALTO)

        # Fondo con degradé y borde fino dorado
        fondo = QPainterPath()
        fondo.addRoundedRect(caja, 22, 22)
        grad = QLinearGradient(caja.topLeft(), caja.bottomRight())
        grad.setColorAt(0.0, QColor("#1a1a23"))
        grad.setColorAt(1.0, QColor("#0b0b10"))
        p.fillPath(fondo, QBrush(grad))
        p.setPen(QPen(QColor(230, 184, 0, 55), 1.2))
        p.drawPath(fondo)

        # Resplandor que "respira" detrás del logo
        cx = caja.center().x()
        respiro = 0.5 + 0.5 * math.sin(t * 2.0)
        glow = QRadialGradient(QPointF(cx, caja.top() + 125), 170)
        glow.setColorAt(0.0, QColor(230, 184, 0, int(34 + 26 * respiro)))
        glow.setColorAt(1.0, QColor(230, 184, 0, 0))
        p.save()
        p.setClipPath(fondo)
        p.fillRect(caja, QBrush(glow))
        p.restore()

        # Logo (ya trae el nombre) recortado con esquinas redondeadas, con pulsación leve
        if not self._logo.isNull():
            lado = 168 * (1.0 + 0.016 * math.sin(t * 2.0))
            x_l, y_l = cx - lado / 2, caja.top() + 46 + (168 - lado) / 2
            marco = QPainterPath()
            marco.addRoundedRect(QRectF(x_l, y_l, lado, lado), 26, 26)
            p.save()
            p.setClipPath(marco)
            p.drawPixmap(
                QRectF(x_l, y_l, lado, lado), self._logo, QRectF(self._logo.rect())
            )
            p.restore()
            p.setPen(QPen(QColor(230, 184, 0, 70), 1.2))
            p.drawPath(marco)

        # Barra: una luz dorada que va y viene (sin porcentaje, no promete nada)
        ancho_barra, alto_barra = 200.0, 4.0
        bx = cx - ancho_barra / 2
        by = caja.bottom() - 66
        pista = QPainterPath()
        pista.addRoundedRect(QRectF(bx, by, ancho_barra, alto_barra), 2, 2)
        p.fillPath(pista, QColor(255, 255, 255, 20))

        ciclo = 1.5
        fase = (t % ciclo) / ciclo
        fase = fase * fase * (3 - 2 * fase)  # suavizado en los extremos
        largo = 90.0
        x0 = bx - largo + (ancho_barra + largo) * fase
        luz = QLinearGradient(x0, 0, x0 + largo, 0)
        luz.setColorAt(0.0, QColor(230, 184, 0, 0))
        luz.setColorAt(0.5, QColor(246, 208, 70, 255))
        luz.setColorAt(1.0, QColor(230, 184, 0, 0))
        p.save()
        p.setClipPath(pista)
        p.fillRect(QRectF(x0, by, largo, alto_barra), QBrush(luz))
        p.restore()

        # Texto genérico, con un parpadeo suave
        alfa = int(120 + 70 * (0.5 + 0.5 * math.sin(t * 3.0)))
        p.setPen(QColor(160, 160, 176, alfa))
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(
            QRectF(caja.left(), by + 14, caja.width(), 24),
            Qt.AlignmentFlag.AlignCenter,
            "Un momento...",
        )
        p.end()


def crear_pantalla_carga(logo_path: str = "") -> PantallaCarga:
    return PantallaCarga(logo_path)
