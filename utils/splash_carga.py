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
        self._anim_entrada = None

    # ── interfaz tipo QSplashScreen ───────────────────────────────────────────
    def show(self):
        self._centrar()
        self.setWindowOpacity(0.0)
        super().show()
        self._timer.start()
        entrada = QPropertyAnimation(self, b"windowOpacity", self)
        entrada.setDuration(420)
        entrada.setStartValue(0.0)
        entrada.setEndValue(1.0)
        entrada.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim_entrada = entrada
        entrada.start()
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
            anim.setDuration(340)
            anim.setStartValue(self.windowOpacity())
            anim.setEndValue(0.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.finished.connect(self._cerrar)
            self._anim_salida = anim
            anim.start()
            # Red de seguridad: si por algo la animación no corre, igual se cierra.
            QTimer.singleShot(1500, self._cerrar)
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
        respiro = 0.5 + 0.5 * math.sin(t * 1.1)
        ent = _suave(t / 0.9)  # 0 → 1 durante la entrada
        glow = QRadialGradient(QPointF(cx, caja.top() + 125), 170)
        glow.setColorAt(0.0, QColor(230, 184, 0, int((24 + 12 * respiro) * ent)))
        glow.setColorAt(1.0, QColor(230, 184, 0, 0))
        p.save()
        p.setClipPath(fondo)
        p.fillRect(caja, QBrush(glow))
        p.restore()

        # Logo (ya trae el nombre) recortado con esquinas redondeadas, con pulsación leve
        if not self._logo.isNull():
            lado = 168 * (1.0 + 0.006 * math.sin(t * 1.1))
            x_l = cx - lado / 2
            # sube unos píxeles mientras aparece
            y_l = caja.top() + 46 + (168 - lado) / 2 + 10 * (1.0 - ent)
            marco = QPainterPath()
            marco.addRoundedRect(QRectF(x_l, y_l, lado, lado), 26, 26)
            p.save()
            p.setOpacity(ent)
            p.setClipPath(marco)
            p.drawPixmap(
                QRectF(x_l, y_l, lado, lado), self._logo, QRectF(self._logo.rect())
            )
            p.restore()
            p.setPen(QPen(QColor(230, 184, 0, int(70 * ent)), 1.2))
            p.drawPath(marco)

        # Barra: una luz dorada que va y viene (sin porcentaje, no promete nada)
        ancho_barra, alto_barra = 150.0, 3.0
        bx = cx - ancho_barra / 2
        by = caja.bottom() - 66
        pista = QPainterPath()
        pista.addRoundedRect(QRectF(bx, by, ancho_barra, alto_barra), 2, 2)
        p.fillPath(pista, QColor(255, 255, 255, int(16 * ent)))

        ciclo = 2.6
        fase = (t % ciclo) / ciclo
        fase = 0.5 - 0.5 * math.cos(math.pi * fase)  # arranca y frena suave
        largo = 64.0
        x0 = bx - largo + (ancho_barra + largo) * fase
        luz = QLinearGradient(x0, 0, x0 + largo, 0)
        luz.setColorAt(0.0, QColor(230, 184, 0, 0))
        luz.setColorAt(0.5, QColor(240, 200, 60, int(230 * ent)))
        luz.setColorAt(1.0, QColor(230, 184, 0, 0))
        p.save()
        p.setClipPath(pista)
        p.fillRect(QRectF(x0, by, largo, alto_barra), QBrush(luz))
        p.restore()

        # Texto genérico, con un parpadeo suave
        alfa = int((125 + 25 * math.sin(t * 1.6)) * ent)
        p.setPen(QColor(160, 160, 176, alfa))
        p.setFont(QFont("Segoe UI", 10))
        p.drawText(
            QRectF(caja.left(), by + 14, caja.width(), 24),
            Qt.AlignmentFlag.AlignCenter,
            "Un momento...",
        )
        p.end()


def _suave(x: float) -> float:
    """Easing de salida (rápido al principio, se asienta suave). x en 0..1."""
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def crear_pantalla_carga(logo_path: str = "") -> PantallaCarga:
    return PantallaCarga(logo_path)
