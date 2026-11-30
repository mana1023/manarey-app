"""Ventana "Carteles de precios": elegir productos y tamaño, y generar el PDF."""
from __future__ import annotations

import logging
import os
import unicodedata
from datetime import datetime

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from models import carteles_impresos as ci
from models import descuento_contado as dc
from utils import carteles as ca

logger = logging.getLogger(__name__)

try:
    import app_theme as _theme

    def _T(k, fallback):
        return _theme.get_palette_value(k) or fallback

except Exception:  # pragma: no cover

    def _T(k, fallback):
        return fallback


def _norm(t) -> str:
    s = unicodedata.normalize("NFKD", str(t or "").strip().lower())
    return "".join(c for c in s if not unicodedata.combining(c))


def _fmt(v) -> str:
    return ca.fmt_precio(v)


def carpeta_carteles() -> str:
    base = os.path.join(os.path.expanduser("~"), "Documents")
    if not os.path.isdir(base):
        base = os.path.expanduser("~")
    return os.path.join(base, "Manarey", "Carteles")


# Los hilos de carga viven acá hasta que terminan: si se cierra la ventana
# antes, no se destruyen corriendo (eso cierra el programa).
_HILOS_VIVOS: list = []


class _CargaProductos(QThread):
    listo = Signal(list)

    def __init__(self, local: str, parent=None):
        super().__init__(parent)
        self.local = local

    def run(self):
        productos = []
        try:
            from models.firestore_db import list_products_by_local

            productos = list_products_by_local(self.local) or []
            productos = [p for p in productos if (p.get("nombre") or "").strip()]
            dc.aplicar_flags(productos)
            impresos = ci.leer()
            for p in productos:
                p["_impreso"] = impresos.get(ci.clave(p))
        except Exception:
            logger.exception("Carteles: no se pudieron cargar los productos")
        if not self.isInterruptionRequested():
            self.listo.emit(productos)


COLS = [
    "",
    "Producto",
    "Medida",
    "Material",
    "Color",
    "Fabricante",
    "Stock",
    "Tarjeta",
    "Contado",
    "Cartel",
]


class CartelesDialog(QDialog):
    def __init__(self, local: str, parent=None, ids_preseleccionados=None):
        super().__init__(parent)
        self.local = (local or "").strip()
        if self.local in ("", "Todos", "Todos los locales"):
            self.local = "Longchamps"
        self.productos: list = []
        self.visibles: list = []
        self.seleccion: set = set(int(i) for i in (ids_preseleccionados or []) if i)
        self._llenando = False
        self.setWindowTitle("Carteles de precios")
        self.setModal(True)
        self.resize(1180, 760)
        self._armar()
        self._cargar()

    # ------------------------------------------------------------ interfaz
    def _estilo(self):
        bg, card, txt = (
            _T("BG", "#0f0f14"),
            _T("CARD", "#1c1c27"),
            _T("TEXT", "#F8F1E7"),
        )
        muted, border, gold = (
            _T("TEXT_MUTED", "#a0a0a8"),
            _T("BORDER", "#3e3e44"),
            _T("GOLD", "#C9A040"),
        )
        inp = _T("INPUT_BG", "#252530")
        return f"""
            QDialog {{ background:{bg}; color:{txt}; }}
            QLabel {{ color:{txt}; }}
            QLabel#muted {{ color:{muted}; }}
            QLabel#titulo {{ color:{gold}; font-size:20px; font-weight:800; }}
            QFrame#panel {{ background:{card}; border:1px solid {border}; border-radius:12px; }}
            QLineEdit, QComboBox, QSpinBox {{ background:{inp}; color:{txt}; border:1px solid {border};
                border-radius:8px; padding:6px 10px; }}
            QTableWidget {{ background:{card}; color:{txt}; border:1px solid {border}; border-radius:8px;
                gridline-color:{border}; }}
            QHeaderView::section {{ background:{_T('TH_BG', '#141420')}; color:{gold}; border:none;
                padding:6px; font-weight:700; }}
            QCheckBox, QRadioButton {{ color:{txt}; spacing:8px; }}
            QPushButton {{ background:transparent; color:{txt}; border:1px solid {border};
                border-radius:8px; padding:7px 14px; font-weight:600; }}
            QPushButton:hover {{ border-color:{gold}; }}
            QPushButton#principal {{ background:{gold}; color:#1A1408; border:none; font-weight:800;
                padding:10px 20px; font-size:14px; }}
            QPushButton#principal:disabled {{ background:{border}; color:{muted}; }}
            QRadioButton#tam {{ background:{inp}; border:1px solid {border}; border-radius:10px;
                padding:8px 10px; }}
            QRadioButton#tam:checked {{ border:2px solid {gold}; }}
        """

    def _armar(self):
        self.setStyleSheet(self._estilo())
        root = QVBoxLayout(self)
        root.setSpacing(10)

        cab = QHBoxLayout()
        t = QLabel("Carteles de precios")
        t.setObjectName("titulo")
        cab.addWidget(t)
        cab.addStretch()
        sub = QLabel("Marcá los productos, elegí el tamaño y se imprimen todos juntos.")
        sub.setObjectName("muted")
        cab.addWidget(sub)
        root.addLayout(cab)

        cuerpo = QHBoxLayout()
        cuerpo.setSpacing(12)
        root.addLayout(cuerpo, 1)

        # -------- izquierda: productos
        izq = QVBoxLayout()
        filtros = QHBoxLayout()
        self.buscar = QLineEdit()
        self.buscar.setPlaceholderText("Buscar: placard, silla, 1,20, pinitos…")
        self.buscar.textChanged.connect(self._filtrar)
        filtros.addWidget(self.buscar, 3)
        self.cat_cb = QComboBox()
        self.cat_cb.currentIndexChanged.connect(self._filtrar)
        filtros.addWidget(self.cat_cb, 1)
        self.fab_cb = QComboBox()
        self.fab_cb.currentIndexChanged.connect(self._filtrar)
        filtros.addWidget(self.fab_cb, 1)
        izq.addLayout(filtros)

        filtros2 = QHBoxLayout()
        self.solo_desc = QCheckBox("Solo con descuento contado")
        self.solo_desc.toggled.connect(self._filtrar)
        filtros2.addWidget(self.solo_desc)
        self.solo_stock = QCheckBox("Solo con stock")
        self.solo_stock.toggled.connect(self._filtrar)
        filtros2.addWidget(self.solo_stock)
        self.solo_marcados = QCheckBox("Ver solo los marcados")
        self.solo_marcados.toggled.connect(self._filtrar)
        filtros2.addWidget(self.solo_marcados)
        self.solo_reimprimir = QCheckBox("Solo para reimprimir")
        self.solo_reimprimir.setToolTip(
            "Productos cuyo precio cambió desde que se imprimió su cartel"
        )
        self.solo_reimprimir.toggled.connect(self._filtrar)
        filtros2.addWidget(self.solo_reimprimir)
        filtros2.addStretch()
        btn_todos = QPushButton("Marcar todos los que se ven")
        btn_todos.clicked.connect(lambda: self._marcar_visibles(True))
        filtros2.addWidget(btn_todos)
        btn_ninguno = QPushButton("Desmarcar todo")
        btn_ninguno.clicked.connect(self._desmarcar_todo)
        filtros2.addWidget(btn_ninguno)
        izq.addLayout(filtros2)

        self.tabla = QTableWidget(0, len(COLS))
        self.tabla.setHorizontalHeaderLabels(COLS)
        self.tabla.verticalHeader().setVisible(False)
        self.tabla.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabla.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabla.setAlternatingRowColors(False)
        h = self.tabla.horizontalHeader()
        h.setSectionResizeMode(1, QHeaderView.Stretch)
        for i in (0, 2, 3, 4, 5, 6, 7, 8, 9):
            h.setSectionResizeMode(i, QHeaderView.ResizeToContents)
        self.tabla.itemChanged.connect(self._item_cambiado)
        self.tabla.cellDoubleClicked.connect(self._doble_click)
        izq.addWidget(self.tabla, 1)
        self.estado = QLabel("Cargando productos…")
        self.estado.setObjectName("muted")
        izq.addWidget(self.estado)
        cuerpo.addLayout(izq, 3)

        # -------- derecha: opciones
        panel = QFrame()
        panel.setObjectName("panel")
        panel.setFixedWidth(330)
        der = QVBoxLayout(panel)
        der.setSpacing(8)
        lbl = QLabel("Tamaño del cartel")
        lbl.setStyleSheet("font-weight:800;")
        der.addWidget(lbl)
        self.tam_group = QButtonGroup(self)
        self._radios = {}
        for clave, conf in ca.TAMANIOS.items():
            rb = QRadioButton(f"{conf['nombre']}  ·  {conf['detalle']}")
            rb.setObjectName("tam")
            rb.setCursor(Qt.PointingHandCursor)
            self.tam_group.addButton(rb)
            self._radios[clave] = rb
            der.addWidget(rb)
        self._radios[ca.TAMANIO_DEFECTO].setChecked(True)
        ayuda = QLabel("Vidriera: una hoja entera, para que se vea desde afuera.")
        ayuda.setObjectName("muted")
        ayuda.setWordWrap(True)
        der.addWidget(ayuda)

        der.addSpacing(8)
        lbl2 = QLabel("Opciones")
        lbl2.setStyleSheet("font-weight:800;")
        der.addWidget(lbl2)
        self.con_alzada = QCheckBox(
            "Placares de pino con su alzada\n(precio junto y de cada uno)"
        )
        self.con_alzada.setChecked(True)
        der.addWidget(self.con_alzada)
        fila_sillas = QHBoxLayout()
        self.sillas_juego = QCheckBox("Sillas por juego de")
        self.sillas_juego.setChecked(True)
        fila_sillas.addWidget(self.sillas_juego)
        self.sillas_n = QSpinBox()
        self.sillas_n.setRange(2, 12)
        self.sillas_n.setValue(6)
        self.sillas_juego.toggled.connect(self.sillas_n.setEnabled)
        fila_sillas.addWidget(self.sillas_n)
        fila_sillas.addStretch()
        der.addLayout(fila_sillas)
        self.tabla_medidas = QCheckBox(
            "Varias medidas en un solo cartel\n(tabla con el precio de cada medida)"
        )
        self.tabla_medidas.setChecked(True)
        self.tabla_medidas.setToolTip(
            "Mesas, mesadas, toalleros, queseras, combos...: marcando una medida "
            "sale un cartel con todas las medidas de ese producto."
        )
        self.tabla_medidas.toggled.connect(lambda *_: self._actualizar_resumen())
        der.addWidget(self.tabla_medidas)
        self.con_alzada.toggled.connect(lambda *_: self._filtrar())
        self.sillas_juego.toggled.connect(lambda *_: self._filtrar())
        self.sillas_n.valueChanged.connect(lambda *_: self._filtrar())
        self.con_cuotas = QCheckBox("Mostrar 3 cuotas sin interés")
        self.con_cuotas.setChecked(True)
        der.addWidget(self.con_cuotas)
        fila = QHBoxLayout()
        fila.addWidget(QLabel("Copias de cada cartel"))
        self.copias = QSpinBox()
        self.copias.setRange(1, 20)
        self.copias.setValue(1)
        fila.addWidget(self.copias)
        der.addLayout(fila)

        der.addStretch()
        self.resumen = QLabel("")
        self.resumen.setWordWrap(True)
        self.resumen.setObjectName("muted")
        der.addWidget(self.resumen)
        self.btn_generar = QPushButton("Generar carteles")
        self.btn_generar.setObjectName("principal")
        self.btn_generar.setCursor(Qt.PointingHandCursor)
        self.btn_generar.clicked.connect(self._generar)
        der.addWidget(self.btn_generar)
        cerrar = QPushButton("Cerrar")
        cerrar.clicked.connect(self.reject)
        der.addWidget(cerrar)
        cuerpo.addWidget(panel)

        for rb in self._radios.values():
            rb.toggled.connect(self._actualizar_resumen)
        self.copias.valueChanged.connect(self._actualizar_resumen)
        self._actualizar_resumen()

    # ------------------------------------------------------------ datos
    def _cargar(self):
        hilo = _CargaProductos(self.local)
        _HILOS_VIVOS.append(hilo)
        hilo.finished.connect(
            lambda h=hilo: _HILOS_VIVOS.remove(h) if h in _HILOS_VIVOS else None
        )
        hilo.listo.connect(self._cargados)
        self._hilo = hilo
        hilo.start()

    def _cargados(self, productos: list):
        self.productos = productos
        cats = sorted(
            {
                (p.get("categoria") or "").strip()
                for p in productos
                if p.get("categoria")
            }
        )
        fabs = sorted(
            {
                (p.get("fabricante") or "").strip()
                for p in productos
                if p.get("fabricante")
            }
        )
        for cb, titulo, valores in ((self.cat_cb, "Todas las categorías", cats),
                                    (self.fab_cb, "Todos los fabricantes", fabs)):  # fmt: skip
            cb.blockSignals(True)
            cb.clear()
            cb.addItem(titulo, "")
            for v in valores:
                cb.addItem(v.capitalize(), v)
            cb.blockSignals(False)
        if not productos:
            self.estado.setText("No se pudieron cargar los productos (¿sin conexión?).")
        self._filtrar()

    def _filtrar(self):
        palabras = [w for w in _norm(self.buscar.text()).split() if w]
        cat = self.cat_cb.currentData() or ""
        fab = self.fab_cb.currentData() or ""
        out = []
        for p in self.productos:
            if cat and (p.get("categoria") or "").strip() != cat:
                continue
            if fab and (p.get("fabricante") or "").strip() != fab:
                continue
            if self.solo_desc.isChecked() and not dc.item_tiene_descuento(p):
                continue
            if self.solo_stock.isChecked() and int(p.get("cantidad") or 0) <= 0:
                continue
            if (
                self.solo_marcados.isChecked()
                and int(p.get("id") or 0) not in self.seleccion
            ):
                continue
            if (
                self.solo_reimprimir.isChecked()
                and self._estado_cartel(p) != "Reimprimir"
            ):
                continue
            if palabras:
                texto = _norm(" ".join(str(p.get(k) or "") for k in
                                       ("nombre", "medida", "material", "color", "fabricante", "categoria")))  # fmt: skip
                if not all(w in texto for w in palabras):
                    continue
            out.append(p)
        out.sort(
            key=lambda p: (
                _norm(p.get("nombre")),
                _norm(p.get("medida")),
                _norm(p.get("color")),
            )
        )
        self.visibles = out
        self._llenar_tabla()

    def _llenar_tabla(self):
        self._llenando = True
        self.tabla.setRowCount(len(self.visibles))
        oro = QColor(_T("GOLD", "#C9A040"))
        rojo = QColor("#f87171")
        for fila, p in enumerate(self.visibles):
            pid = int(p.get("id") or 0)
            chk = QTableWidgetItem()
            chk.setFlags(
                Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable
            )
            chk.setCheckState(Qt.Checked if pid in self.seleccion else Qt.Unchecked)
            chk.setData(Qt.UserRole, pid)
            self.tabla.setItem(fila, 0, chk)
            lista = int(round(float(p.get("precio_venta") or 0)))
            contado = ca.precio_contado(
                lista,
                float(p.get("desc_contado_pct") or 0),
                float(p.get("desc_contado_monto") or 0),
            )
            valores = [
                (p.get("nombre") or "").strip(),
                p.get("medida") or "",
                p.get("material") or "",
                p.get("color") or "",
                p.get("fabricante") or "",
                str(int(p.get("cantidad") or 0)),
                _fmt(lista),
                _fmt(contado) if contado is not None else "—",
                self._estado_cartel(p),
            ]
            for col, v in enumerate(valores, start=1):
                it = QTableWidgetItem(str(v))
                if col >= 6:
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if col == 8 and contado is not None:
                    it.setForeground(rojo)
                if col == 9:
                    it.setTextAlignment(Qt.AlignCenter)
                    if v == "Reimprimir":
                        it.setForeground(QColor("#fbbf24"))
                        imp = p.get("_impreso") or ()
                        it.setToolTip(
                            f"Impreso el {imp[2] if len(imp) > 2 else '?'} con "
                            f"{_fmt(imp[0]) if imp else '?'}: el precio cambió"
                        )
                    elif v == "Al día":
                        it.setForeground(QColor("#86efac"))
                if col == 1 and ca.es_placard_pino(p):
                    it.setForeground(oro)
                    it.setToolTip("Placard de pino: el cartel suma su alzada")
                self.tabla.setItem(fila, col, it)
        self._llenando = False
        self._actualizar_resumen()

    # ------------------------------------------------------------ selección
    def _item_cambiado(self, item):
        if self._llenando or item.column() != 0:
            return
        pid = int(item.data(Qt.UserRole) or 0)
        if item.checkState() == Qt.Checked:
            self.seleccion.add(pid)
        else:
            self.seleccion.discard(pid)
        self._actualizar_resumen()

    def _doble_click(self, fila, _col):
        it = self.tabla.item(fila, 0)
        if it:
            it.setCheckState(
                Qt.Unchecked if it.checkState() == Qt.Checked else Qt.Checked
            )

    def _marcar_visibles(self, marcar: bool):
        for p in self.visibles:
            pid = int(p.get("id") or 0)
            if marcar:
                self.seleccion.add(pid)
            else:
                self.seleccion.discard(pid)
        self._llenar_tabla()

    def _desmarcar_todo(self):
        self.seleccion.clear()
        self._llenar_tabla()

    def _tamanio(self) -> str:
        for clave, rb in self._radios.items():
            if rb.isChecked():
                return clave
        return ca.TAMANIO_DEFECTO

    def _cuantos_carteles(self) -> int:
        """Carteles que van a salir (con la tabla de medidas, varios se juntan en uno)."""
        n = len(self.seleccion)
        if not n or not getattr(self, "tabla_medidas", None):
            return n
        if not self.tabla_medidas.isChecked():
            return n
        try:
            return len(self._armar_carteles(self.productos_seleccionados()))
        except Exception:
            return n

    def _armar_carteles(self, sel: list) -> list:
        return ca.construir_carteles(
            sel,
            catalogo=self.productos,
            tabla_medidas=self.tabla_medidas.isChecked(),
            **self._opciones(),
        )

    def _actualizar_resumen(self):
        n = self._cuantos_carteles()
        conf = ca.TAMANIOS[self._tamanio()]
        por_hoja = conf["cols"] * conf["filas"]
        total = n * int(self.copias.value() if hasattr(self, "copias") else 1)
        hojas = (total + por_hoja - 1) // por_hoja if total else 0
        if hasattr(self, "estado") and self.productos:
            self.estado.setText(
                f"{len(self.visibles)} productos en la lista · "
                f"{len(self.seleccion)} marcados para cartel"
            )
        if hasattr(self, "resumen"):
            self.resumen.setText(
                f"{n} carteles  ·  {hojas} hoja{'s' if hojas != 1 else ''} A4"
                if n
                else "Marcá al menos un producto."
            )
        if hasattr(self, "btn_generar"):
            self.btn_generar.setEnabled(n > 0)
            self.btn_generar.setText(
                f"Generar {n} cartel{'es' if n != 1 else ''}"
                if n
                else "Generar carteles"
            )

    # ------------------------------------------------------------ generar
    def productos_seleccionados(self) -> list:
        por_id = {int(p.get("id") or 0): p for p in self.productos}
        sel = [por_id[i] for i in self.seleccion if i in por_id]
        sel.sort(
            key=lambda p: (
                _norm(p.get("nombre")),
                _norm(p.get("medida")),
                _norm(p.get("color")),
            )
        )
        return sel

    def _opciones(self) -> dict:
        return {
            "con_alzada": self.con_alzada.isChecked()
            if hasattr(self, "con_alzada")
            else True,
            "sillas_por_juego": (
                int(self.sillas_n.value())
                if hasattr(self, "sillas_juego") and self.sillas_juego.isChecked()
                else 0
            ),
        }

    def _cartel_de(self, p: dict):
        """El cartel que saldría hoy para este producto (con las opciones elegidas)."""
        try:
            c = ca.construir_carteles([p], catalogo=self.productos, **self._opciones())
            return c[0] if c else None
        except Exception:
            return None

    def _estado_cartel(self, p: dict) -> str:
        c = self._cartel_de(p)
        if c is None:
            return "—"
        return ci.estado((c["lista"], c["contado"]), p.get("_impreso"))

    def _generar(self):
        sel = self.productos_seleccionados()
        if not sel:
            QMessageBox.information(self, "Carteles", "Marcá al menos un producto.")
            return
        carteles = self._armar_carteles(sel)
        if not carteles:
            QMessageBox.warning(
                self, "Carteles", "Los productos marcados no tienen precio cargado."
            )
            return
        ruta = os.path.join(
            carpeta_carteles(),
            f"carteles_{datetime.now().strftime('%Y-%m-%d_%H%M%S')}.pdf",
        )
        try:
            ca.generar_pdf(
                carteles,
                ruta,
                tamanio=self._tamanio(),
                copias=int(self.copias.value()),
                mostrar_cuotas=self.con_cuotas.isChecked(),
            )
        except Exception as exc:
            logger.exception("Carteles: error generando PDF")
            QMessageBox.warning(self, "Carteles", f"No se pudo generar el PDF:\n{exc}")
            return
        try:
            if os.name == "nt":
                os.startfile(ruta)  # se abre en el visor de PDF para imprimir
            else:  # pragma: no cover
                import subprocess

                subprocess.Popen(["xdg-open", ruta])
        except Exception:
            QMessageBox.information(self, "Carteles", f"PDF guardado en:\n{ruta}")
        self.ultima_ruta = ruta
        # Anotar con qué precio salió cada cartel, para avisar cuándo reimprimir.
        filas = []
        hoy = datetime.now().strftime("%d/%m")
        for c in carteles:
            # Cartel de tabla: cada medida cuenta como impresa con su precio.
            impresos = c.get("_filas_productos") or (
                [(c["_producto"], c["lista"], c["contado"])]
                if c.get("_producto") is not None
                else []
            )
            for prod, lista, contado in impresos:
                filas.append((ci.clave(prod), lista, contado))
                prod["_impreso"] = (lista, contado, hoy)
        ci.registrar(filas)
        self._filtrar()

    def done(self, r):
        try:
            if getattr(self, "_hilo", None) and self._hilo.isRunning():
                self._hilo.requestInterruption()
        except Exception:
            pass
        super().done(r)
