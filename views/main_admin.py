# views/main_admin.py
import json
import os
import threading
from datetime import date, timedelta
from pathlib import Path
from typing import Tuple

from PySide6.QtCore import QByteArray, QDate, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QFormLayout,
    QFrame,
    QGraphicsDropShadowEffect,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from models import db as db_mod
from models import problemas_model as pm
from models import ventas_model as vm
from utils import iconos

BG = "#0f131a"
BG_ALT = "#141b26"
CARD_BG = "#151d2a"
CARD_BORDER = "rgba(255,255,255,0.08)"
TEXT = "#e5e7eb"
TEXT_MUTED = "#a1a1aa"
ACCENT = "#f59e0b"


class AdminCard(QFrame):
    def __init__(self, icon: str, title: str, desc: str, color: str, callback=None):
        super().__init__()
        self._base_title = title
        self._callback = callback

        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(150)
        # El estilo va solo a la tarjeta (objectName); antes un "QFrame {...}" también
        # alcanzaba a los QLabel de adentro (son QFrame) y les dibujaba un recuadro.
        self.setObjectName("adminCard")
        self.setStyleSheet(
            f"""
            QFrame#adminCard {{
                background: {CARD_BG};
                border: 1px solid {CARD_BORDER};
                border-radius: 16px;
            }}
            QFrame#adminCard:hover {{
                border: 1px solid {color};
                background: #1b2535;
            }}
            QLabel {{
                border: none;
                background: transparent;
            }}
        """
        )

        shadow = QGraphicsDropShadowEffect()
        shadow.setBlurRadius(18)
        shadow.setColor(QColor(0, 0, 0, 120))
        shadow.setOffset(0, 6)
        self.setGraphicsEffect(shadow)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(8)

        # Ícono vectorial dentro de una pastilla del color de la tarjeta
        icon_lbl = QLabel()
        icon_lbl.setFixedSize(44, 44)
        icon_lbl.setAlignment(Qt.AlignCenter)
        _c = QColor(color)
        _rgb = f"{_c.red()},{_c.green()},{_c.blue()}"
        icon_lbl.setStyleSheet(
            f"background: rgba({_rgb},0.14); border-radius: 12px;"
            f"border: 1px solid rgba({_rgb},0.35);"
        )
        icon_lbl.setPixmap(iconos.pixmap(icon, color, 24))
        layout.addWidget(icon_lbl)

        self.title_lbl = QLabel(title)
        self.title_lbl.setFont(QFont("Segoe UI", 14, QFont.Bold))
        self.title_lbl.setStyleSheet(f"color: {TEXT};")
        layout.addWidget(self.title_lbl)

        desc_lbl = QLabel(desc)
        desc_lbl.setWordWrap(True)
        desc_lbl.setStyleSheet(f"color: {TEXT_MUTED}; font-size: 11px;")
        layout.addWidget(desc_lbl)

        layout.addStretch()

    def set_title_badge(self, count: int):
        if count and count > 0:
            self.title_lbl.setText(f"{self._base_title} ({count})")
        else:
            self.title_lbl.setText(self._base_title)

    def mousePressEvent(self, event):
        if self._callback:
            self._callback()
        super().mousePressEvent(event)


# ----------------------------------------------------------
# Ventana principal de Administrador
# Acepta (username, role, local) como pedía login_view.py
# ----------------------------------------------------------
class AdminWindow(QMainWindow):
    _badge_count = Signal(int)  # mensajes sin leer (-1 = no se pudo consultar)

    def __init__(self, username: str, role: str, local: str = None):
        super().__init__()
        self.username = username
        self.role = role or "admin"
        self.local = local or ""  # local "por defecto" de trabajo (si aplica)
        self.child = None  # ventana hija (Stock/Historial/etc.)
        self._presence_timer = None
        self._skip_quit = False

        self.setWindowTitle("Panel de Administración")
        self.setProperty("manarey_no_scale", True)
        self.setProperty("manarey_no_autoresize", False)
        self.setProperty("manarey_no_kiosk", True)
        self.setMinimumSize(860, 580)
        self.resize(1100, 760)
        self._initial_maximize_pending = True
        self._restore_window_state()
        self.setStyleSheet(
            f"""
            QMainWindow {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                    stop:0 {BG}, stop:1 {BG_ALT});
            }}
            QLabel {{ color:{TEXT}; }}
            QPushButton {{ font-size:16px; font-weight:600; }}
        """
        )

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setCentralWidget(scroll)

        central = QWidget(self)
        central.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        scroll.setWidget(central)
        self.root = QVBoxLayout(central)
        self.root.setContentsMargins(22, 18, 22, 22)
        self.root.setSpacing(16)

        # Encabezado
        head_wrap = QFrame()
        head_wrap.setStyleSheet(
            f"""
            QFrame {{
                background: #0b111b;
                border: 1px solid {CARD_BORDER};
                border-radius: 16px;
                padding: 14px;
            }}
        """
        )
        head_lay = QVBoxLayout(head_wrap)
        head_lay.setContentsMargins(16, 14, 16, 14)
        head_lay.setSpacing(6)

        head = QLabel(f"Administrador — {self.username}")
        head.setFont(QFont("Segoe UI", 26, QFont.Black))
        head.setStyleSheet(f"color:{ACCENT};")
        head_lay.addWidget(head)

        sub_text = "Centro de control de ventas, stock y mensajes."
        if self.local:
            sub_text = f"Local por defecto: {self.local} · {sub_text}"
        sub = QLabel(sub_text)
        sub.setStyleSheet(f"color:{TEXT_MUTED}; font-size: 12px;")
        head_lay.addWidget(sub)

        self.root.addWidget(head_wrap)

        self.root.addSpacing(8)

        section = QLabel("Acciones principales")
        section.setStyleSheet(
            f"color:{TEXT_MUTED}; font-size: 12px; letter-spacing: 1px;"
        )
        self.root.addWidget(section)

        grid = QGridLayout()
        self.cards_grid = grid
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(16)

        cards = [
            (
                "paquete",
                "Gestionar stock",
                "Inventario, precios, costo y transferencias.",
                "#22c55e",
                self.open_stock,
            ),
            (
                "recibo",
                "Historial de ventas",
                "Revisa ventas, pagos y devoluciones.",
                "#f59e0b",
                self.open_sales_history,
            ),
            (
                "dinero",
                "Retirar dinero",
                "Efectivo que entró, boleta por boleta, y retiros.",
                "#4ade80",
                self.open_cierre_caja,
            ),
            (
                "usuario",
                "Clientes",
                "CRM: historial de compras por cliente.",
                "#a78bfa",
                self.open_clientes,
            ),
            (
                "banco",
                "Boston Creed",
                "Seguimiento de operaciones con la financiera.",
                "#38bdf8",
                self.open_boston_creed,
            ),
            (
                "fabrica",
                "Proveedores y Compras",
                "Gestión de proveedores y órdenes de compra.",
                "#fb923c",
                self.open_proveedores,
            ),
            (
                "grafico",
                "Historial de precios",
                "Auditoría de cambios de precio y costo.",
                "#f43f5e",
                self.open_precio_historial,
            ),
            (
                "reloj",
                "Historial de movimientos",
                "Auditoría completa de cambios de stock.",
                "#60a5fa",
                self.open_history,
            ),
            (
                "usuarios",
                "Gestionar usuarios",
                "Altas, bajas y roles del sistema.",
                "#e879f9",
                self.open_users,
            ),
            (
                "megafono",
                "Mandar actualizaciones",
                "Envía avisos a todos los locales.",
                "#94a3b8",
                self.open_updates,
            ),
            (
                "chat",
                "Mensajes locales",
                "Inbox de mensajes de locales.",
                "#facc15",
                self.open_problemas,
            ),
            (
                "candado",
                "Configurar retiros",
                "Contraseña y reglas de retiro.",
                "#f97316",
                self._open_cash_settings,
            ),
        ]

        self.card_problemas = None
        self.admin_cards = []
        for icon, title, desc, color, callback in cards:
            card = AdminCard(icon, title, desc, color, callback)
            if title == "Mensajes locales":
                self.card_problemas = card
            self.admin_cards.append(card)

        self._reflow_cards()

        self.root.addLayout(grid)

        # Resumen rápido debajo de los botones
        self._add_summary()

        self.root.addStretch()
        self._start_presence_pings()
        QTimer.singleShot(1200, self._check_updates)
        QTimer.singleShot(1500, self._notify_new_messages)
        self._badge_count.connect(self._aplicar_badge)
        self._messages_timer = QTimer(self)
        self._messages_timer.timeout.connect(self._update_messages_badge)
        self._messages_timer.start(60000)
        QTimer.singleShot(2000, self._update_messages_badge)
        self._last_unread_count = -1

        # Cerrar sesión
        row_logout = QHBoxLayout()
        row_logout.addStretch()

        self._update_btn = iconos.Boton("Actualizar", "subir")
        self._update_btn.setCursor(Qt.PointingHandCursor)
        self._update_btn.setFixedHeight(34)
        self._update_btn.hide()
        self._update_btn.setStyleSheet(
            "QPushButton{background:#1a2a1a;color:#4CAF7D;border:1px solid #4CAF7D;"
            "border-radius:8px;padding:4px 14px;font-weight:bold;}"
            "QPushButton:hover{background:#4CAF7D;color:#fff;}"
        )
        self._update_btn.clicked.connect(self._install_app_update)
        row_logout.addWidget(self._update_btn)

        btn_settings = iconos.Boton("", "ajustes")
        btn_settings.setCursor(Qt.PointingHandCursor)
        btn_settings.setMinimumSize(40, 40)
        btn_settings.setToolTip("Ajustes de pantalla")
        btn_settings.setStyleSheet(
            "QPushButton{background:transparent;color:#a0a0b0;border:1px solid #4a4a50;border-radius:10px;font-size:18px;} QPushButton:hover{background:#3a3a40;color:white;}"
        )
        btn_settings.clicked.connect(self.open_settings)
        row_logout.addWidget(btn_settings)

        btn_logout = QPushButton("Cerrar sesión / Volver al inicio de sesion")
        btn_logout.setCursor(Qt.PointingHandCursor)
        btn_logout.setStyleSheet(
            "QPushButton{background:#3a3a40;color:#ffb3b3;border:1px solid #4a4a50;border-radius:10px;padding:9px 14px;}"
        )
        btn_logout.clicked.connect(self._go_login)
        row_logout.addWidget(btn_logout)
        self.root.addLayout(row_logout)

    @staticmethod
    def _norm_local(loc: str) -> str:
        """Normaliza nombre de local para agrupar/mostrar."""
        loc = (loc or "").strip()
        return loc if loc else "Sin local"

    def _start_presence_pings(self):
        try:
            from models import update_center, user_model

            def _ping_sync():
                try:
                    user_model.update_last_seen(self.username)
                except Exception:
                    pass
                try:
                    update_center.latest_update()
                except Exception:
                    pass

            def ping():
                # Consultas a la base: en un hilo para no congelar la ventana.
                threading.Thread(target=_ping_sync, daemon=True).start()

            ping()
            self._presence_timer = QTimer(self)
            self._presence_timer.setInterval(60_000)
            self._presence_timer.timeout.connect(ping)
            self._presence_timer.start()
        except Exception:
            pass

    def _start_presence_ping(self):
        return self._start_presence_pings()

    def _get_config_path(self) -> Path:
        for p in db_mod.CONFIG_PATHS:
            try:
                if p.exists():
                    return p
            except Exception:
                continue
        return db_mod.CONFIG_PATHS[-1]

    def _load_config(self) -> dict:
        for p in db_mod.CONFIG_PATHS:
            try:
                if p.exists():
                    return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                continue
        return {}

    def _save_config(self, cfg: dict) -> Tuple[bool, str]:
        try:
            path = self._get_config_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
            return True, "OK"
        except Exception as e:
            return False, str(e)

    def _open_cash_settings(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Configurar retiros")
        lay = QFormLayout(dlg)

        new_pass = QLineEdit()
        new_pass.setEchoMode(QLineEdit.Password)
        confirm_pass = QLineEdit()
        confirm_pass.setEchoMode(QLineEdit.Password)

        lay.addRow("Nueva contraseña:", new_pass)
        lay.addRow("Confirmar:", confirm_pass)

        btns = QHBoxLayout()
        ok_btn = QPushButton("Guardar")
        cancel_btn = QPushButton("Cancelar")
        btns.addWidget(ok_btn)
        btns.addWidget(cancel_btn)
        lay.addRow(btns)

        def _save():
            p1 = (new_pass.text() or "").strip()
            p2 = (confirm_pass.text() or "").strip()
            if not p1 or not p2:
                QMessageBox.warning(
                    dlg, "Configurar retiros", "La contraseña no puede estar vacía."
                )
                return
            if p1 != p2:
                QMessageBox.warning(
                    dlg, "Configurar retiros", "Las contraseñas no coinciden."
                )
                return
            ok, msg = vm.set_cash_withdraw_password(p1)
            if not ok:
                QMessageBox.warning(
                    dlg, "Configurar retiros", f"No se pudo guardar: {msg}"
                )
                return
            QMessageBox.information(
                dlg, "Configurar retiros", "Contraseña actualizada."
            )
            dlg.accept()

        ok_btn.clicked.connect(_save)
        cancel_btn.clicked.connect(dlg.reject)
        dlg.exec()

    # -------------------------
    # Actualizaciones
    # -------------------------
    def _parse_version(self, v: str):
        try:
            parts = str(v).split(".")
            return tuple(int(p) for p in parts)
        except Exception:
            return (0,)

    def _check_updates(self):
        """Consulta GitHub/Supabase y muestra el botón de actualización si hay versión nueva."""
        try:
            from updater import get_pending_update, refresh_update_state

            manifest = refresh_update_state()
            if not manifest:
                manifest = get_pending_update()
            if not manifest or not manifest.get("version"):
                return
            version = manifest["version"]
            if hasattr(self, "_update_btn"):
                self._update_btn.setText(f"Actualizar a v{version}")
                self._update_btn.show()
        except Exception:
            pass

    def _install_app_update(self):
        """Abre el diálogo de instalación y ejecuta el instalador si el usuario acepta."""
        try:
            from ui.ui_update_dialog import UpdateDialog as AppUpdateDialog
            from updater import (
                get_current_version,
                get_pending_update,
                start_update_from_pending,
            )

            pending = get_pending_update()
            if not pending:
                return
            dlg = AppUpdateDialog(self)
            dlg.set_update_info(
                version=pending.get("version", ""),
                changelog=pending.get("notes") or pending.get("changelog", ""),
                mandatory=bool(pending.get("mandatory")),
                current_version=get_current_version(),
            )
            if dlg.exec() == AppUpdateDialog.Accepted:
                start_update_from_pending(parent_widget=self)
        except Exception as exc:
            QMessageBox.critical(
                self, "Error", f"No se pudo abrir la actualización:\n{exc}"
            )

    # -------------------------
    # Navegación a sub-vistas
    # -------------------------
    def _push_view(self, child: QMainWindow, title: str):
        """
        Oculta el menú de admin y muestra una vista hija (Stock/Historial/etc.)
        con un callback para volver.
        """
        self.child = child
        self.child.setWindowTitle(title)

        # armo botón "Volver" dentro de la vista hija con callback a _back_to_menu()
        def back():
            # Mostrar el admin ANTES de ocultar la vista hija para que Qt
            # nunca vea cero ventanas visibles (evita que cierre la app).
            self.show()
            self.raise_()
            self.activateWindow()
            try:
                self.child.hide()
            except Exception:
                pass
            self._soltar_vista(self.child)
            self.child = None

        # si la vista hija soporta un atributo back_command, lo usamos
        if hasattr(self.child, "back_command") and self.child.back_command is None:
            self.child.back_command = back

        # si la vista hija define un método set_back_command, también lo aceptamos
        if hasattr(self.child, "set_back_command"):
            try:
                self.child.set_back_command(back)
            except Exception:
                pass

        self.hide()
        self.child.show()

    def _back_to_menu(self):
        """Vuelve al menú de admin (por si lo llaman directamente)."""
        # Mostrar admin ANTES de ocultar la hija para evitar que Qt
        # detecte cero ventanas visibles y cierre la aplicación.
        self.show()
        self.raise_()
        self.activateWindow()
        if self.child is not None:
            try:
                self.child.hide()
            except Exception:
                pass
            self._soltar_vista(self.child)
            self.child = None

    # -------------------------
    # Acciones de los botones
    # -------------------------

    def detener_vistas(self):
        """Frena las cargas de todas las pantallas antes de cerrar el programa.

        Si Python desarma una pantalla con un hilo vivo, el proceso muere y
        Windows muestra que la app dejo de funcionar.
        """
        vistas = list(getattr(self, "_vistas_guardadas", {}).values())
        for extra in (getattr(self, "child", None),):
            if extra is not None and extra not in vistas:
                vistas.append(extra)
        hilos = []
        for win in vistas:
            try:
                hilos.extend(self._frenar_vista(win))
            except Exception:
                pass
        import time as _t

        limite = _t.time() + 2.0
        for t in hilos:
            try:
                while t.isRunning() and _t.time() < limite:
                    t.wait(100)
            except Exception:
                pass

    def _get_prebuilt(self, key):
        """Devuelve la vista ya abierta antes (o la precargada), si sirve.

        Se reutiliza la MISMA ventana en vez de crear una nueva cada vez:
        destruir una pantalla con una carga en curso mataba la app.
        """
        win = getattr(self, "_prebuilt", {}).get(key)
        if win is None:
            win = getattr(self, "_vistas_guardadas", {}).get(key)
        if win is None:
            return None
        try:
            import shiboken6

            if not shiboken6.isValid(win):
                return None
        except Exception:
            pass
        return win

    def _open_view_cached(self, key, title, builder, refresher=None):
        """Abre una vista usando caché de vistas precargadas si está disponible."""
        try:
            win = self._get_prebuilt(key)
            if win is not None:
                if hasattr(win, "back_command"):
                    win.back_command = None
                if refresher:
                    try:
                        refresher(win)
                    except Exception:
                        pass
            else:
                win = builder()
            if not hasattr(self, "_vistas_guardadas"):
                self._vistas_guardadas = {}
            self._vistas_guardadas[key] = win
            self._push_view(win, title)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"No se pudo abrir {title}:\n{e}")

    def open_stock(self):
        title_local = (
            self.local
            if self.local
            else ("Administrador" if self.role == "admin" else "Local")
        )
        self._open_view_cached(
            "stock",
            f"Stock de {title_local}",
            lambda: __import__("views.stock_view", fromlist=["StockView"]).StockView(
                self.username, self.role, self.local, back_command=self._back_to_menu
            ),
            refresher=lambda w: w.load_data(),
        )

    def open_inventory(self):
        """Abre el inventario consolidado (una fila por producto con cantidades por local)."""
        try:
            win = AdminInventoryWindow(self)
            self._push_view(win, "Inventario consolidado")
        except Exception as e:
            QMessageBox.critical(
                self, "Error", f"No se pudo abrir inventario consolidado:\n{e}"
            )

    def open_history(self):
        self._open_view_cached(
            "history",
            "Historial de movimientos",
            lambda: __import__(
                "views.history_view", fromlist=["HistoryWindow"]
            ).HistoryWindow(
                self.username,
                self.role,
                self.local or "",
                back_command=self._back_to_menu,
            ),
            # load() repinta en un hilo; _fetch() consultaba en el hilo de la ventana y descartaba el resultado.
            refresher=lambda w: w.load(),
        )

    def open_sales_history(self):
        self._open_view_cached(
            "ventas",
            "Historial de ventas",
            lambda: __import__(
                "views.ventas_history_view", fromlist=["VentasWindow"]
            ).VentasWindow(
                self.username,
                self.role,
                self.local or "Todos",
                back_command=self._back_to_menu,
            ),
            refresher=lambda w: w.cargar_ventas(),
        )

    def open_cierre_caja(self):
        try:
            from views.retirar_dinero_view import RetirarDineroWindow

            win = RetirarDineroWindow(
                self.username,
                self.role,
                self.local or "Todos",
                back_command=self._back_to_menu,
            )
            self._push_view(win, "Retirar dinero")
        except Exception as e:
            QMessageBox.critical(
                self, "Error", f"No se pudo abrir retirar dinero:\n{e}"
            )

    def open_clientes(self):
        try:
            from views.clientes_view import ClientesWindow

            win = ClientesWindow(
                self.username, self.role, back_command=self._back_to_menu
            )
            self._push_view(win, "Clientes")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"No se pudo abrir clientes:\n{e}")

    def open_boston_creed(self):
        try:
            from views.boston_creed_view import BostonCreedWindow

            win = BostonCreedWindow(
                self.username,
                self.role,
                self.local or "",
                back_command=self._back_to_menu,
            )
            self._push_view(win, "Boston Creed")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"No se pudo abrir Boston Creed:\n{e}")

    def open_proveedores(self):
        try:
            from views.proveedores_view import ProveedoresWindow

            win = ProveedoresWindow(
                self.username,
                self.role,
                self.local or "",
                back_command=self._back_to_menu,
            )
            self._push_view(win, "Proveedores y Compras")
        except Exception as e:
            QMessageBox.critical(self, "Error", f"No se pudo abrir proveedores:\n{e}")

    def open_precio_historial(self):
        try:
            from views.precio_historial_view import PrecioHistorialWindow

            win = PrecioHistorialWindow(
                self.username,
                self.role,
                self.local or "",
                back_command=self._back_to_menu,
            )
            self._push_view(win, "Historial de precios")
        except Exception as e:
            QMessageBox.critical(
                self, "Error", f"No se pudo abrir historial de precios:\n{e}"
            )

    def open_users(self):
        """Abre la vista de administración de usuarios."""
        try:
            from views.user_admin import UserAdminWindow
        except Exception as e:
            QMessageBox.critical(
                self, "Error", f"No se pudo abrir administración de usuarios:\n{e}"
            )
            return
        child = UserAdminWindow(self, back_command=self._back_to_menu)
        self._push_view(child, "Administración de usuarios")

    def on_back_from_boleta(self):
        try:
            self.boleta_win.close()
        except Exception:
            pass
        self.show()
        self.raise_()
        self.activateWindow()

    def open_updates(self):
        """
        Abre la vista de "Mandar actualizaciones" si existe; si no, muestra un aviso.
        """
        try:
            dlg = UpdateDialog(self)
            dlg.exec()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Falló 'Mandar actualizaciones':\n{e}")

    def open_problemas(self):
        self._open_view_cached(
            "problemas",
            "Mensajes de locales",
            lambda: __import__(
                "views.problemas_view", fromlist=["ProblemasWindow"]
            ).ProblemasWindow(
                self.username,
                self.role,
                self.local or "Todos",
                back_command=self._back_to_menu,
            ),
            refresher=lambda w: w.load_data(),
        )
        QTimer.singleShot(1200, self._update_messages_badge)

    def open_settings(self):
        try:
            from views.settings_dialog import SettingsDialog

            dlg = SettingsDialog(self)
            dlg.exec()
        except Exception as e:
            QMessageBox.critical(self, "Error", f"No se pudo abrir ajustes:\n{e}")

    def _summary_card(self, title, value):
        box = QGroupBox(title)
        v = QVBoxLayout()
        box.setLayout(v)
        box.setStyleSheet(
            """
            QGroupBox {
                border: 1px solid rgba(255,255,255,0.08);
                border-radius: 12px;
                padding: 10px;
                background: #141b26;
                color: #a1a1aa;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 6px;
            }
        """
        )
        val_label = QLabel(value)
        val_label.setFont(QFont("Segoe UI", 16, QFont.Bold))
        val_label.setStyleSheet("color:#e5e7eb;")
        v.addWidget(val_label)
        return box

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_responsive_layout()

    def showEvent(self, event):
        super().showEvent(event)
        if self._initial_maximize_pending:
            self._initial_maximize_pending = False
            QTimer.singleShot(0, self._force_fill_screen)
            return
        self._apply_responsive_layout()

    def _card_columns(self) -> int:
        w = max(1, self.width())
        if w < 860:
            return 1
        if w < 1280:
            return 2
        if w < 1740:
            return 3
        return 4

    def _reflow_cards(self):
        if not hasattr(self, "cards_grid"):
            return
        while self.cards_grid.count():
            item = self.cards_grid.takeAt(0)
            widget = item.widget()
            if widget:
                widget.setParent(None)
        cols = self._card_columns()
        for idx, card in enumerate(getattr(self, "admin_cards", [])):
            self.cards_grid.addWidget(card, idx // cols, idx % cols)
        for col in range(cols):
            self.cards_grid.setColumnStretch(col, 1)

    def _apply_responsive_layout(self):
        try:
            w = max(1, self.width())
            if w < 980:
                self.root.setContentsMargins(16, 14, 16, 16)
                self.root.setSpacing(12)
            else:
                self.root.setContentsMargins(22, 18, 22, 22)
                self.root.setSpacing(16)
            self._reflow_cards()
        except Exception:
            pass

    def _force_fill_screen(self):
        try:
            screen = self.screen()
            if screen is not None:
                geo = screen.availableGeometry()
                self.setGeometry(geo)
            self.setWindowState(self.windowState() | Qt.WindowMaximized)
            self.showMaximized()
        except Exception:
            pass
        QTimer.singleShot(0, self._apply_responsive_layout)
        QTimer.singleShot(120, self._apply_responsive_layout)

    def _add_summary(self):
        """Agrega tarjetas de resumen debajo de los botones con filtro de tiempo."""
        self.summary_group = QGroupBox("Resumen rápido")
        summary_layout = QVBoxLayout()
        self.summary_group.setLayout(summary_layout)
        self.summary_group.setStyleSheet(
            """
            QGroupBox {
                border: 1px solid rgba(255,255,255,0.08);
                border-radius: 14px;
                margin-top: 8px;
                padding: 12px;
                color: #e5e7eb;
                background: #0b111b;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 12px;
                padding: 0 6px;
                color: #a1a1aa;
                font-weight: 700;
            }
        """
        )

        # Filtro de tiempo
        filter_row = QHBoxLayout()
        lbl = QLabel("Periodo:")
        filter_row.addWidget(lbl)

        self.summary_range = QComboBox()
        self.summary_range.addItems(
            ["Hoy", "Últimos 7 días", "Últimos 30 días", "Personalizado"]
        )
        self.summary_range.currentIndexChanged.connect(self._on_summary_range_changed)
        filter_row.addWidget(self.summary_range)

        self.summary_start = QDateEdit(calendarPopup=True)
        self.summary_start.setDisplayFormat("yyyy-MM-dd")
        self.summary_start.setDate(QDate.currentDate().addDays(-6))
        self.summary_start.setEnabled(False)
        filter_row.addWidget(QLabel("Desde:"))
        filter_row.addWidget(self.summary_start)

        self.summary_end = QDateEdit(calendarPopup=True)
        self.summary_end.setDisplayFormat("yyyy-MM-dd")
        self.summary_end.setDate(QDate.currentDate())
        self.summary_end.setEnabled(False)
        filter_row.addWidget(QLabel("Hasta:"))
        filter_row.addWidget(self.summary_end)

        self.summary_apply = QPushButton("Aplicar")
        self.summary_apply.setCursor(Qt.PointingHandCursor)
        self.summary_apply.clicked.connect(self._refresh_summary)
        self.summary_apply.setEnabled(False)
        filter_row.addWidget(self.summary_apply)

        filter_row.addStretch()
        summary_layout.addLayout(filter_row)

        # Contenedor de tarjetas
        self.summary_cards = QHBoxLayout()
        summary_layout.addLayout(self.summary_cards)
        self.root.addWidget(self.summary_group)

        # Gráfico de ventas por día
        chart_wrap = QGroupBox("Ventas por día")
        chart_wrap.setStyleSheet(
            """
            QGroupBox {
                border: 1px solid rgba(255,255,255,0.08);
                border-radius: 12px;
                padding: 10px;
                background: #0b111b;
                color: #a1a1aa;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 6px;
                color: #e5e7eb;
                font-weight: 700;
            }
        """
        )
        chart_lay = QVBoxLayout(chart_wrap)
        chart_lay.setContentsMargins(4, 4, 4, 4)
        self._chart_container = QWidget()
        self._chart_container.setMinimumHeight(220)
        self._chart_container.setMaximumHeight(280)
        self._chart_container_lay = QVBoxLayout(self._chart_container)
        self._chart_container_lay.setContentsMargins(0, 0, 0, 0)
        chart_lay.addWidget(self._chart_container)
        summary_layout.addWidget(chart_wrap)

        # Top productos
        top_wrap = QGroupBox("Productos más vendidos")
        top_wrap.setStyleSheet(
            """
            QGroupBox {
                border: 1px solid rgba(255,255,255,0.08);
                border-radius: 12px;
                padding: 10px;
                background: #101827;
                color: #a1a1aa;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                left: 10px;
                padding: 0 6px;
                color: #e5e7eb;
                font-weight: 700;
            }
        """
        )
        top_lay = QVBoxLayout(top_wrap)
        self.top_table = QTableWidget(0, 3)
        self.top_table.setHorizontalHeaderLabels(["#", "Producto", "Cantidad"])
        self.top_table.verticalHeader().setVisible(False)
        self.top_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.top_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.top_table.setStyleSheet(
            """
            QTableWidget {
                background: #0b111b;
                color: #e5e7eb;
                border: 1px solid rgba(255,255,255,0.08);
                border-radius: 8px;
            }
            QHeaderView::section {
                background: #0b111b;
                color: #e5e7eb;
                font-weight: 700;
                padding: 6px;
                border: none;
                border-bottom: 1px solid rgba(255,255,255,0.08);
            }
        """
        )
        header = self.top_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.top_table.setMinimumHeight(180)
        self.top_table.setMaximumHeight(320)
        top_lay.addWidget(self.top_table)
        summary_layout.addWidget(top_wrap)

        self._refresh_summary()

    def _on_summary_range_changed(self, idx):
        custom = self.summary_range.currentText() == "Personalizado"
        for widget in (self.summary_start, self.summary_end, self.summary_apply):
            widget.setEnabled(custom)
        if not custom:
            self._refresh_summary()

    def _notify_new_messages(self):
        try:
            unread = pm.count_admin_unread(self.username)
            if unread > 0:
                try:
                    QApplication.beep()
                except Exception:
                    pass
                QMessageBox.warning(
                    self,
                    "Mensajes de locales",
                    f"Tienes {unread} mensaje(s) nuevos de locales.\nPuedes verlos en 'Mensajes locales'.",
                )
        except Exception:
            pass

    def _update_messages_badge(self):
        """Consulta los mensajes sin leer en un hilo (no congela la ventana)."""
        if getattr(self, "_badge_en_curso", False):
            return
        self._badge_en_curso = True

        def _worker():
            try:
                unread = int(pm.count_admin_unread(self.username))
            except Exception:
                unread = -1
            try:
                self._badge_count.emit(unread)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    def _aplicar_badge(self, unread: int):
        """Muestra el resultado de la consulta (corre en el hilo de la ventana)."""
        self._badge_en_curso = False
        if unread < 0:
            return
        try:
            if hasattr(self, "card_problemas") and self.card_problemas:
                self.card_problemas.set_title_badge(unread)
            # Notificar si aumentan mientras está en otra vista
            try:
                in_messages = False
                if self.child is not None:
                    in_messages = self.child.__class__.__name__ == "ProblemasWindow"
                if (
                    not in_messages
                    and unread > 0
                    and unread != self._last_unread_count
                    and self._last_unread_count >= 0
                ):
                    try:
                        QApplication.beep()
                    except Exception:
                        pass
                    QMessageBox.warning(
                        self,
                        "Mensajes de locales",
                        f"Tienes {unread} mensaje(s) nuevos de locales.\nPuedes verlos en 'Mensajes locales'.",
                    )
            finally:
                self._last_unread_count = unread
        except Exception:
            pass

    def _get_summary_dates(self):
        today = date.today()
        choice = self.summary_range.currentText()
        if choice == "Hoy":
            return today, today
        if choice == "Últimos 7 días":
            return today - timedelta(days=6), today
        if choice == "Últimos 30 días":
            return today - timedelta(days=29), today
        # Personalizado
        start = self.summary_start.date().toPython()
        end = self.summary_end.date().toPython()
        if start > end:
            start, end = end, start
        return start, end

    def _refresh_summary(self):
        """Recarga las tarjetas de resumen según el filtro de fechas."""
        start, end = self._get_summary_dates()
        try:
            stats = get_sales_stats(start.isoformat(), end.isoformat())
        except Exception:
            stats = {"total_ventas": 0, "total_productos": 0}
        try:
            stock = get_stock_status()
        except Exception:
            stock = {"stock_bajo": 0, "stock_agotado": 0}

        # limpiar tarjetas previas
        while self.summary_cards.count():
            item = self.summary_cards.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        for title, value in [
            ("Ventas totales", f"${stats.get('total_ventas', 0):,.0f}"),
            ("Unidades vendidas", f"{stats.get('total_productos', 0):,}"),
            ("Stock bajo", str(stock.get("stock_bajo", 0))),
            ("Agotados", str(stock.get("stock_agotado", 0))),
        ]:
            self.summary_cards.addWidget(self._summary_card(title, value))

        # Gráfico de ventas por día
        self._refresh_sales_chart(start, end)

        # Top productos vendidos (sin filtro temporal)
        try:
            top = list_top_products(limit=8) or []
        except Exception:
            top = []
        self.top_table.setRowCount(0)
        for i, row in enumerate(top, start=1):
            r = self.top_table.rowCount()
            self.top_table.insertRow(r)
            self.top_table.setItem(r, 0, QTableWidgetItem(str(i)))
            self.top_table.setItem(
                r, 1, QTableWidgetItem(str(row.get("producto") or ""))
            )
            self.top_table.setItem(
                r, 2, QTableWidgetItem(str(row.get("cantidad") or 0))
            )

    def _refresh_sales_chart(self, start, end):
        """Dibuja un gráfico de barras apiladas de ventas por día y por local."""
        try:
            import matplotlib

            matplotlib.use("Agg")
            import datetime
            from collections import defaultdict

            import matplotlib.pyplot as plt
            import matplotlib.ticker as mticker
            from matplotlib.backends.backend_qt5agg import FigureCanvasQTAgg

            rows = get_sales_by_day_by_local(start.isoformat(), end.isoformat())

            # Construir mapa {local -> {date_str -> total}}
            locales_set = []
            by_local = defaultdict(dict)
            for r in rows:
                loc = r["local"]
                if loc not in locales_set:
                    locales_set.append(loc)
                by_local[loc][r["date"]] = r["total"]

            # Rango completo de fechas
            days = []
            cur = start
            while cur <= end:
                days.append(cur.isoformat())
                cur += datetime.timedelta(days=1)

            # Colores dorado/azul/verde/rojo por local
            palette = [
                "#C9A040",
                "#3b82f6",
                "#10b981",
                "#f43f5e",
                "#a855f7",
                "#f97316",
                "#06b6d4",
                "#84cc16",
            ]

            fig, ax = plt.subplots(figsize=(8, 2.6))
            fig.patch.set_facecolor("#0b111b")
            ax.set_facecolor("#0b111b")

            if not rows:
                ax.text(
                    0.5,
                    0.5,
                    "Sin ventas en el período",
                    ha="center",
                    va="center",
                    color="#a1a1aa",
                    fontsize=12,
                    transform=ax.transAxes,
                )
            else:
                x = range(len(days))
                bottoms = [0.0] * len(days)
                for idx, loc in enumerate(locales_set):
                    vals = [by_local[loc].get(d, 0.0) for d in days]
                    color = palette[idx % len(palette)]
                    ax.bar(
                        x,
                        vals,
                        bottom=bottoms,
                        color=color,
                        label=loc,
                        width=0.7,
                        alpha=0.92,
                        zorder=3,
                    )
                    bottoms = [b + v for b, v in zip(bottoms, vals)]

                # Eje X: mostrar etiquetas solo si el período no es muy largo
                if len(days) <= 14:
                    ax.set_xticks(list(x))
                    ax.set_xticklabels(
                        [d[5:] for d in days],  # MM-DD
                        color="#a1a1aa",
                        fontsize=8,
                        rotation=45,
                        ha="right",
                    )
                elif len(days) <= 31:
                    step = max(1, len(days) // 10)
                    ticks = list(range(0, len(days), step))
                    ax.set_xticks(ticks)
                    ax.set_xticklabels(
                        [days[i][5:] for i in ticks],
                        color="#a1a1aa",
                        fontsize=8,
                        rotation=45,
                        ha="right",
                    )
                else:
                    ax.set_xticks([])

                ax.yaxis.set_major_formatter(
                    mticker.FuncFormatter(lambda v, _: f"${v:,.0f}")
                )
                ax.tick_params(axis="y", colors="#a1a1aa", labelsize=8)
                ax.spines[:].set_visible(False)
                ax.yaxis.set_tick_params(length=0)
                ax.xaxis.set_tick_params(length=0)
                ax.set_axisbelow(True)
                ax.yaxis.grid(True, color="rgba(255,255,255,0.06)", linewidth=0.6)

                if locales_set:
                    ax.legend(
                        loc="upper left",
                        fontsize=8,
                        facecolor="#141b26",
                        edgecolor="#3e3e44",
                        labelcolor="#e5e7eb",
                        framealpha=0.9,
                        ncol=min(len(locales_set), 4),
                    )

            fig.tight_layout(pad=0.4)

            # Reemplazar canvas anterior
            while self._chart_container_lay.count():
                item = self._chart_container_lay.takeAt(0)
                if item.widget():
                    item.widget().deleteLater()

            canvas = FigureCanvasQTAgg(fig)
            canvas.setStyleSheet("background:#0b111b;")
            self._chart_container_lay.addWidget(canvas)
            plt.close(fig)
        except Exception as exc:
            import logging

            logging.getLogger(__name__).warning("Chart error: %s", exc)

    def _build_consolidated_inventory(self):
        """Devuelve (headers, rows) de inventario consolidado para reuso."""
        try:
            locales_raw = get_all_locals() or []
            products = []
            if locales_raw:
                for loc in locales_raw:
                    products.extend(list_products_by_local(loc))
            else:
                products = list_products_by_local(None)
        except Exception:
            products = []
            locales_raw = []

        locales = list(dict.fromkeys([self._norm_local(l) for l in locales_raw]))
        headers = [
            "Producto",
            "Categoría",
            "Medida",
            "Estado",
            "Color",
            "Precio costo",
            "Precio venta",
            "Código",
            "Descripción",
            "Actualizado",
            "Total",
        ] + locales

        merged = {}
        for p in products:
            key = (
                p.get("nombre") or "",
                p.get("categoria") or "",
                p.get("medida") or "",
                p.get("estado") or "",
                p.get("color") or "",
            )
            entry = merged.setdefault(
                key,
                {
                    "locales": {},
                    "precio_costo": p.get("precio_costo") or 0,
                    "precio_venta": p.get("precio_venta") or 0,
                    "codigo": p.get("codigo") or "",
                    "descripcion": p.get("descripcion") or "",
                    "updated_at": p.get("updated_at") or "",
                },
            )
            loc = self._norm_local(p.get("local"))
            qty = int(p.get("cantidad") or 0)
            entry["locales"][loc] = entry["locales"].get(loc, 0) + qty
            if not entry["precio_costo"]:
                entry["precio_costo"] = p.get("precio_costo") or 0
            if not entry["precio_venta"]:
                entry["precio_venta"] = p.get("precio_venta") or 0
            if not entry["codigo"]:
                entry["codigo"] = p.get("codigo") or ""
            if not entry["descripcion"]:
                entry["descripcion"] = p.get("descripcion") or ""
            upd = str(p.get("updated_at") or "")
            if upd > entry["updated_at"]:
                entry["updated_at"] = upd

        rows = list(merged.items())
        return headers, rows

    def _refresh_inventory_table(self):
        """Construye tabla consolidada: una fila por producto con cantidades por local."""
        headers, rows = self._build_consolidated_inventory()
        table = self.inventory_table
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setRowCount(len(rows))

        locales = headers[11:]

        for idx, (key, data) in enumerate(rows):
            (nombre, categoria, medida, estado, color) = key
            precio_costo = data.get("precio_costo") or 0
            precio_venta = data.get("precio_venta") or 0
            codigo = data.get("codigo") or ""
            descripcion = data.get("descripcion") or ""
            updated_at = data.get("updated_at") or ""
            total_qty = sum(data["locales"].values())
            min_stock = 5
            item_bg = None
            if total_qty <= 0:
                item_bg = QColor("#ffdddd")
            elif total_qty <= min_stock:
                item_bg = QColor("#ffffcc")

            def _set(col, text, background=None):
                item = QTableWidgetItem(text)
                if background:
                    item.setBackground(background)
                table.setItem(idx, col, item)

            _set(0, nombre, item_bg)
            _set(1, categoria, item_bg)
            _set(2, medida, item_bg)
            _set(3, estado, item_bg)
            _set(4, color, item_bg)
            _set(5, f"${precio_costo:,.2f}", item_bg)
            _set(6, f"${precio_venta:,.2f}", item_bg)
            _set(7, codigo, item_bg)
            _set(8, descripcion, item_bg)
            _set(9, str(updated_at), item_bg)
            _set(10, str(total_qty), item_bg)
            for col_idx, loc in enumerate(locales, start=11):
                qty = data["locales"].get(loc, 0)
                bg = item_bg
                _set(col_idx, str(qty), bg)

    # -------------------------
    # Limpieza al cerrar
    # -------------------------

    # ── Volver al menu sin colgar la app ──────────────────────────────────
    def _frenar_vista(self, win):
        """Pide a la vista que corta sus cargas en segundo plano."""
        hilos = []
        try:
            from PySide6.QtCore import QThread as _QT

            hilos = list(win.findChildren(_QT))
        except Exception:
            pass
        try:
            from PySide6.QtCore import QThread as _QT2
        except Exception:
            _QT2 = None
        # Recorrer TODOS los atributos de la vista: algunos hilos no cuelgan
        # de la ventana y otros viven dentro de una lista.
        try:
            valores = list(vars(win).values())
        except Exception:
            valores = []
        for valor in valores:
            candidatos = valor if isinstance(valor, (list, tuple, set)) else [valor]
            try:
                candidatos = list(candidatos)
            except Exception:
                continue
            for t in candidatos:
                if t is None or _QT2 is None or not isinstance(t, _QT2):
                    continue
                if t not in hilos:
                    hilos.append(t)
        # Que la vista corte sus cargas, si sabe hacerlo
        try:
            parar = getattr(win, "detener_tareas", None)
            if callable(parar):
                parar()
        except Exception:
            pass
        for t in hilos:
            try:
                if t.isRunning():
                    t.requestInterruption()
            except Exception:
                pass
        return hilos

    def _soltar_vista(self, win):
        """Guarda la vista hasta que sus hilos terminen.

        Si Python la libera con un hilo corriendo, Qt mata el proceso y en la
        PC del local se ve como que la app se congela. Pasaba al volver al
        menu desde Emitir Boleta.
        """
        if win is None:
            return
        hilos = self._frenar_vista(win)
        if not hasattr(self, "_vistas_en_espera"):
            self._vistas_en_espera = []
        self._vistas_en_espera.append((win, hilos))
        try:
            from PySide6.QtCore import QTimer as _QTimer

            if not hasattr(self, "_timer_liberar"):
                self._timer_liberar = _QTimer(self)
                self._timer_liberar.timeout.connect(self._liberar_vistas)
            if not self._timer_liberar.isActive():
                self._timer_liberar.start(700)
        except Exception:
            pass

    def _liberar_vistas(self):
        """Suelta las vistas cuyos hilos ya terminaron."""
        quedan = []
        for win, hilos in getattr(self, "_vistas_en_espera", []):
            corriendo = False
            for t in hilos:
                try:
                    if t.isRunning():
                        corriendo = True
                        break
                except Exception:
                    pass
            if corriendo:
                quedan.append((win, hilos))
        self._vistas_en_espera = quedan
        if not quedan:
            try:
                self._timer_liberar.stop()
            except Exception:
                pass

    def closeEvent(self, event):
        # intenta cerrar la hija si quedó abierta
        try:
            if self.child is not None:
                self.child.close()
        except Exception:
            pass
        self._persist_window_state()
        super().closeEvent(event)

    def _prefs_path(self):
        appdata = os.environ.get("APPDATA")
        if appdata:
            return os.path.join(appdata, "Manarey", "user_prefs.json")
        return os.path.join(
            os.path.expanduser("~"), ".manarey_prefs", "user_prefs.json"
        )

    def _restore_window_state(self):
        try:
            p_path = self._prefs_path()
            if not os.path.exists(p_path):
                return
            with open(p_path, "r", encoding="utf-8") as f:
                data = json.load(f) or {}
            prefs = data.get("main_admin_window", {})
            geo = prefs.get("geometry")
            if geo:
                arr = QByteArray.fromBase64(geo.encode())
                if not arr.isEmpty():
                    self.restoreGeometry(arr)
            if prefs.get("maximized"):
                self.showMaximized()
        except Exception:
            pass

    def _persist_window_state(self):
        try:
            p_path = self._prefs_path()
            os.makedirs(os.path.dirname(p_path), exist_ok=True)
            data = {}
            if os.path.exists(p_path):
                with open(p_path, "r", encoding="utf-8") as f:
                    data = json.load(f) or {}
            data["main_admin_window"] = {
                "geometry": bytes(self.saveGeometry().toBase64()).decode(),
                "maximized": bool(self.isMaximized()),
            }
            with open(p_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except Exception:
            pass

    def _go_login(self):
        """Cierra el panel y abre la pantalla de login."""
        try:
            if self.child:
                self.child.close()
                self._soltar_vista(self.child)
                self.child = None
        except Exception:
            pass
        try:
            self.hide()
            from views.login_view import LoginWindow

            self._login_win = LoginWindow(skip_autologin=True, prev_window=self)
            self._login_win.show()
        except Exception:
            self.close()


class AdminInventoryWindow(QMainWindow):
    """Ventana de inventario consolidado para administradores."""

    def __init__(self, parent_admin: AdminWindow):
        super().__init__(parent=parent_admin)
        self.parent_admin = parent_admin
        self.setWindowTitle("Inventario consolidado")
        self.resize(1100, 700)

        central = QWidget(self)
        self.setCentralWidget(central)
        layout = QVBoxLayout(central)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        summary = QGroupBox("Resumen rápido")
        s_layout = QHBoxLayout()
        summary.setLayout(s_layout)
        try:
            stats = get_sales_stats()
            stock = get_stock_status()
        except Exception:
            stats = {"total_ventas": 0, "total_productos": 0}
            stock = {"stock_bajo": 0, "stock_agotado": 0}
        for title, value in [
            ("Ventas totales", f"${stats.get('total_ventas', 0):,.2f}"),
            ("Unidades vendidas", f"{stats.get('total_productos', 0):,}"),
            ("Stock bajo", str(stock.get("stock_bajo", 0))),
            ("Agotados", str(stock.get("stock_agotado", 0))),
        ]:
            card = parent_admin._summary_card(title, value)
            s_layout.addWidget(card)
        layout.addWidget(summary)

        refresh_row = QHBoxLayout()
        refresh_row.addStretch()
        refresh_btn = QPushButton("Refrescar")
        refresh_btn.setCursor(Qt.PointingHandCursor)
        refresh_btn.clicked.connect(self._refresh_inventory_table)
        refresh_row.addWidget(refresh_btn)
        layout.addLayout(refresh_row)

        self.table = QTableWidget()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.table)

        self._refresh_inventory_table()

    def _refresh_inventory_table(self):
        headers, rows = self.parent_admin._build_consolidated_inventory()
        table = self.table
        table.setColumnCount(len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setRowCount(len(rows))

        locales = headers[11:]

        for idx, (key, data) in enumerate(rows):
            (nombre, categoria, medida, estado, color) = key
            precio_costo = data.get("precio_costo") or 0
            precio_venta = data.get("precio_venta") or 0
            codigo = data.get("codigo") or ""
            descripcion = data.get("descripcion") or ""
            updated_at = data.get("updated_at") or ""
            total_qty = sum(data["locales"].values())
            min_stock = 5
            item_bg = None
            if total_qty <= 0:
                item_bg = QColor("#ffdddd")
            elif total_qty <= min_stock:
                item_bg = QColor("#ffffcc")

            def _set(col, text, background=None):
                item = QTableWidgetItem(text)
                if background:
                    item.setBackground(background)
                table.setItem(idx, col, item)

            _set(0, nombre, item_bg)
            _set(1, categoria, item_bg)
            _set(2, medida, item_bg)
            _set(3, estado, item_bg)
            _set(4, color, item_bg)
            _set(5, f"${precio_costo:,.2f}", item_bg)
            _set(6, f"${precio_venta:,.2f}", item_bg)
            _set(7, codigo, item_bg)
            _set(8, descripcion, item_bg)
            _set(9, str(updated_at), item_bg)
            _set(10, str(total_qty), item_bg)
            for col_idx, loc in enumerate(locales, start=11):
                qty = data["locales"].get(loc, 0)
                bg = item_bg
                _set(col_idx, str(qty), bg)


# Compatibilidad con login_view: acepta un dict de usuario
class MainAdminWindow(AdminWindow):
    def __init__(self, user: dict):
        username = (user or {}).get("username", "")
        role = (user or {}).get("role", "admin")
        local = (user or {}).get("local") or ""
        super().__init__(username, role, local)


class UpdateDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Mandar actualización")
        self.setModal(True)
        self.setMinimumWidth(420)
        layout = QFormLayout(self)

        self.version = QLineEdit()
        self.download_url = QLineEdit()
        self.checksum = QLineEdit()
        self.mandatory = QCheckBox("Forzar actualización (mandatory)")
        self.changelog = QTextEdit()
        self.changelog.setPlaceholderText("Notas de la versión (opcional)")

        layout.addRow("Versión", self.version)
        layout.addRow("URL de descarga", self.download_url)
        layout.addRow("Checksum (sha256)", self.checksum)
        layout.addRow("", self.mandatory)
        layout.addRow("Changelog", self.changelog)

        btns = QHBoxLayout()
        btn_save = QPushButton("Publicar")
        btn_cancel = QPushButton("Cancelar")
        btn_save.clicked.connect(self._save)
        btn_cancel.clicked.connect(self.reject)
        btns.addWidget(btn_save)
        btns.addWidget(btn_cancel)
        layout.addRow(btns)

    def _save(self):
        version = self.version.text().strip()
        url = self.download_url.text().strip()
        checksum = self.checksum.text().strip()
        changelog = self.changelog.toPlainText().strip()
        mandatory = self.mandatory.isChecked()

        if not version or not url:
            QMessageBox.warning(self, "Validación", "Versión y URL son obligatorios.")
            return
        try:
            from models import update_center

            ok = update_center.publish_update(
                version,
                url,
                changelog=changelog,
                checksum=checksum,
                mandatory=mandatory,
            )
            if ok:
                QMessageBox.information(
                    self, "Publicado", "Actualización guardada en la tabla app_updates."
                )
                self.accept()
            else:
                QMessageBox.warning(
                    self, "Error", "No se pudo guardar la actualización."
                )
        except Exception as e:
            QMessageBox.critical(self, "Error", f"No se pudo publicar: {e}")


from PySide6.QtWidgets import QGroupBox, QHeaderView, QTableWidget, QTableWidgetItem

from models.firestore_db import (
    get_all_locals,
    get_sales_by_day_by_local,
    get_sales_stats,
    get_stock_status,
    list_products_by_local,
    list_top_products,
)
