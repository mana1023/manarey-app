"""Íconos vectoriales de Manarey (reemplazan a los emojis).

Todos son SVG de trazo fino (24x24) dibujados con QSvgRenderer, así que se ven nítidos
en cualquier escala y toman el color que se les pida. Sin archivos ni dependencias
extra: están acá adentro.

Uso rápido:
    iconos.Boton("Guardar", "guardar")             # QPushButton con ícono
    iconos.Etiqueta("Clientes", "usuarios")         # QLabel con ícono a la izquierda
    iconos.icono("papelera")                        # QIcon (setIcon, tabs, acciones)
    iconos.pixmap("camion", "#E6B800", 32)          # QPixmap (para QLabel / pintar)
    iconos.item("Activo", "check", "#22C55E")       # celda de tabla con ícono

Si no se indica color, el ícono toma el color del texto del widget (también al cambiar
entre modo claro y oscuro).
"""

from __future__ import annotations

import re

from PySide6.QtCore import QByteArray, QEvent, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFontMetrics, QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QLabel, QPushButton, QTableWidgetItem

from utils.iconos_datos import BOLD, DUOTONE

# Colores con significado (avisos, estados)
OK = "#22C55E"
ERROR = "#EF4444"
ALERTA = "#F59E0B"
INFO = "#38BDF8"
ORO = "#E6B800"

# ── Biblioteca ───────────────────────────────────────────────────────────────
# Cada ícono es el contenido de un <svg viewBox="0 0 24 24">. "@" = color del ícono.
# Íconos de Phosphor Icons (MIT), ver utils/iconos_datos.py. Estilo "duotone" (trazo
# con relleno suave) para la mayoría y "bold" para los símbolos chicos y simples.
_ICONOS = DUOTONE
_SIMBOLOS = {
    "check",
    "cerrar",
    "mas",
    "menos",
    "volver",
    "siguiente",
    "minimizar",
    "flecha_arriba",
    "tilde_doble",
}

# Emoji / símbolo → (ícono, color con significado o None = color del texto)
EMOJIS = {
    "📦": ("paquete", None),
    "🧾": ("recibo", None),
    "💰": ("dinero", None),
    "👤": ("usuario", None),
    "👥": ("usuarios", None),
    "🏦": ("banco", None),
    "🏭": ("fabrica", None),
    "📈": ("grafico", None),
    "🕒": ("reloj", None),
    "⏰": ("reloj", None),
    "📣": ("megafono", None),
    "💬": ("chat", None),
    "🔐": ("candado", None),
    "🔒": ("candado", None),
    "🏠": ("casa", None),
    "⚙": ("ajustes", None),
    "🚪": ("salir", None),
    "🚚": ("camion", None),
    "📋": ("lista", None),
    "📬": ("sobre", None),
    "📭": ("sobre", None),
    "⬆": ("subir", None),
    "←": ("volver", None),
    "→": ("siguiente", None),
    "↺": ("actualizar", None),
    "↻": ("actualizar", None),
    "🔄": ("actualizar", None),
    "✔": ("check", None),
    "✓": ("check", None),
    "✅": ("ok", OK),
    "✕": ("cerrar", None),
    "✘": ("cerrar", None),
    "✗": ("cerrar", None),
    "❌": ("error", ERROR),
    "⚠": ("alerta", ALERTA),
    "✏": ("editar", None),
    "🗑": ("papelera", None),
    "🖨": ("impresora", None),
    "🔎": ("buscar", None),
    "🔍": ("buscar", None),
    "💾": ("guardar", None),
    "🔌": ("enchufe", None),
    "🗄": ("base_datos", None),
    "☁": ("nube", None),
    "🖥": ("monitor", None),
    "📝": ("documento", None),
    "📄": ("documento", None),
    "💳": ("tarjeta", None),
    "📞": ("telefono", None),
    "📍": ("ubicacion", None),
    "🗓": ("calendario", None),
    "🏪": ("tienda", None),
    "🗺": ("mapa", None),
    "🛒": ("carrito", None),
    "🚫": ("prohibido", None),
    "➕": ("mas", None),
    "➖": ("menos", None),
    "🛠": ("herramienta", None),
    "🌙": ("luna", None),
    "☀": ("sol", None),
    "♛": ("corona", ORO),
    "⏳": ("reloj_arena", None),
    "⎯": ("minimizar", None),
    "↑": ("flecha_arriba", None),
}

# Para avisos: emoji de estado → tipo
TIPOS = {
    "✅": "ok",
    "✓": "ok",
    "✔": "ok",
    "❌": "error",
    "✕": "error",
    "⚠": "alerta",
    "⏳": "info",
    "🔄": "info",
    "🔒": "alerta",
}
COLOR_TIPO = {"ok": OK, "error": ERROR, "alerta": ALERTA, "info": INFO}

# Todo lo que cuenta como emoji/símbolo decorativo al limpiar textos
_RE_EMOJI = re.compile("[\U0001F000-\U0001FAFF☀-➿⬀-⯿⌀-⏿" "←-⇿✅❌⭐⚠✔✖️‍]")


def quitar_emojis(texto: str) -> str:
    """Saca emojis y símbolos decorativos de un texto y ordena los espacios."""
    limpio = _RE_EMOJI.sub("", texto or "")
    return re.sub(r"[ \t]{2,}", " ", limpio).strip(" \t")


def emoji_inicial(texto: str):
    """(emoji, resto) si el texto empieza con un emoji conocido; si no (None, texto)."""
    t = (texto or "").lstrip()
    if t:
        primero = t[0]
        if primero in EMOJIS:
            return primero, t[1:].lstrip("️ \t")
    return None, texto


# ── Dibujo ───────────────────────────────────────────────────────────────────
_cache: dict = {}


def _dpr() -> float:
    try:
        from PySide6.QtGui import QGuiApplication

        s = QGuiApplication.primaryScreen()
        return max(1.0, float(s.devicePixelRatio())) if s else 1.0
    except Exception:
        return 1.0


def _svg(nombre: str, color: str, opacidad: float, estilo: str) -> bytes:
    datos = BOLD if estilo == "bold" else DUOTONE
    cuerpo = datos.get(nombre) or datos["info"]
    op = round(opacidad, 3)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256" '
        f'fill="{color}" fill-opacity="{op}">{cuerpo}</svg>'
    ).encode("utf-8")


def color_tema() -> str:
    """Color de texto neutro según el tema actual (por si no hay widget a mano)."""
    try:
        import app_theme

        return "#E8E8EE" if app_theme.is_dark_mode() else "#2B2B33"
    except Exception:
        return "#E8E8EE"


def pixmap(
    nombre: str, color: str | None = None, tam: int = 18, estilo: str | None = None
) -> QPixmap:
    """Ícono dibujado a ``tam`` px. ``estilo``: "duotone" (por defecto) o "bold"."""
    c = QColor(color or color_tema())
    rgb = c.name()
    opacidad = c.alphaF()
    if estilo is None:
        estilo = "bold" if nombre in _SIMBOLOS else "duotone"
    dpr = _dpr()
    clave = (nombre, rgb, round(opacidad, 2), int(tam), estilo, dpr)
    pm = _cache.get(clave)
    if pm is not None:
        return pm
    lado = max(1, int(round(tam * dpr)))
    img = QImage(lado, lado, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    r = QSvgRenderer(QByteArray(_svg(nombre, rgb, opacidad, estilo)))
    p = QPainter(img)
    p.setRenderHints(
        QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
    )
    r.render(p, QRectF(0, 0, lado, lado))
    p.end()
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(dpr)
    if len(_cache) > 600:
        _cache.clear()
    _cache[clave] = pm
    return pm


def icono(nombre: str, color: str | None = None, tam: int = 20) -> QIcon:
    """QIcon con versión normal y deshabilitada (más tenue)."""
    ic = QIcon()
    ic.addPixmap(pixmap(nombre, color, tam), QIcon.Mode.Normal)
    c = QColor(color or color_tema())
    c.setAlphaF(c.alphaF() * 0.38)
    ic.addPixmap(
        pixmap(nombre, c.name(QColor.NameFormat.HexArgb), tam), QIcon.Mode.Disabled
    )
    return ic


# ── Widgets ──────────────────────────────────────────────────────────────────
def _tam_para(widget, factor: float = 1.1) -> int:
    try:
        return max(12, int(round(QFontMetrics(widget.font()).height() * factor)))
    except Exception:
        return 18


class Boton(QPushButton):
    """QPushButton con ícono que toma el color del texto del botón."""

    def __init__(
        self,
        texto: str = "",
        nombre: str | None = None,
        color=None,
        tam: int | None = None,
        derecha: bool = False,
        parent=None,
    ):
        super().__init__(texto, parent)
        self._nombre = nombre
        self._color = color
        self._tam = tam
        self._aplicando = False
        if derecha:
            self.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self._refrescar()

    def set_icono(self, nombre: str | None, color=None):
        self._nombre, self._color = nombre, color
        self._refrescar()

    def _refrescar(self):
        if self._aplicando or not self._nombre:
            return
        self._aplicando = True
        try:
            color = self._color or self.palette().buttonText().color().name()
            tam = self._tam or _tam_para(self)
            self.setIcon(icono(self._nombre, color, tam))
            self.setIconSize(QSize(tam, tam))
        finally:
            self._aplicando = False

    def showEvent(self, e):
        super().showEvent(e)
        self._refrescar()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() in (
            QEvent.Type.StyleChange,
            QEvent.Type.PaletteChange,
            QEvent.Type.FontChange,
        ):
            self._refrescar()


class Etiqueta(QLabel):
    """QLabel con un ícono dibujado a la izquierda (o derecha) del texto."""

    def __init__(
        self,
        texto: str = "",
        nombre: str | None = None,
        color=None,
        tam: int | None = None,
        parent=None,
    ):
        super().__init__(texto, parent)
        self._nombre = nombre
        self._color = color
        self._tam = tam
        self._reservar()

    def set_icono(self, nombre: str | None, color=None):
        self._nombre, self._color = nombre, color
        self._reservar()
        self.update()

    def _lado(self) -> int:
        return self._tam or _tam_para(self, 1.15)

    def _reservar(self):
        if not self._nombre:
            return
        # Solo ícono (sin texto): no se reserva hueco, se dibuja centrado
        hueco = (self._lado() + max(6, self._lado() // 3)) if self.text() else 0
        m = self.contentsMargins()
        if m.left() != hueco:
            self.setContentsMargins(hueco, m.top(), m.right(), m.bottom())

    def setText(self, texto):
        super().setText(texto)
        self._reservar()

    def sizeHint(self):
        if self._nombre and not self.text():
            lado = self._lado() + 2
            return QSize(lado, lado)
        return super().sizeHint()

    def minimumSizeHint(self):
        if self._nombre and not self.text():
            lado = self._lado() + 2
            return QSize(lado, lado)
        return super().minimumSizeHint()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QEvent.Type.FontChange:
            self._reservar()

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if not self._nombre:
            return
        lado = self._lado()
        color = self._color or self.palette().windowText().color().name()
        cr = self.contentsRect()
        if not self.text():
            x = cr.left() + (cr.width() - lado) / 2
            y = cr.top() + (cr.height() - lado) / 2
            p = QPainter(self)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawPixmap(QPointF(x, y), pixmap(self._nombre, color, lado))
            p.end()
            return
        x = cr.left() - self.contentsMargins().left()
        # Centrado vertical con el texto (primera línea si hay varias)
        fm = QFontMetrics(self.font())
        linea = fm.height()
        if "\n" in self.text() or self.wordWrap():
            y = cr.top() + (linea - lado) / 2
        else:
            y = cr.top() + (cr.height() - lado) / 2
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        p.drawPixmap(QPointF(x, y), pixmap(self._nombre, color, lado))
        p.end()


def item(texto: str, nombre: str | None = None, color=None) -> QTableWidgetItem:
    """Celda de tabla con ícono."""
    it = QTableWidgetItem(texto)
    if nombre:
        it.setIcon(icono(nombre, color, 16))
    return it


def pixmap_emoji(emoji: str, tam: int = 18, color=None) -> QPixmap | None:
    """Pixmap para un emoji conocido (para reemplazos puntuales)."""
    par = EMOJIS.get(emoji)
    if not par:
        return None
    return pixmap(par[0], color or par[1], tam)
