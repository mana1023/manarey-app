# views/encargos_dialog.py
"""Encargos: productos vendidos sin stock, pendientes de mercadería.

Lista los encargos abiertos (los que ya ingresaron primero) y permite entregar, con
retiro en el local, los que ya tienen el producto en stock. Los encargos con envío o
con seña pendiente se entregan por su pantalla de siempre (Envíos / completar seña).
Cómo se marca y se cierra un encargo: ver models/encargos_model.py.
"""

import logging

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from models import encargos_model as em
from models import ventas_model as vm
from utils.fondo_filas import ROL_FONDO, FondoDelegate

logger = logging.getLogger(__name__)

_COLUMNAS = [
    "Estado",
    "Producto",
    "Cant",
    "Cliente",
    "Teléfono",
    "Boleta",
    "Vendido",
    "Ingresó",
    "Entrega",
    "Acción",
]

_VIA_TEXTO = {
    "local": "En el local",
    "envio": "Con envío",
    "sena": "Seña pendiente",
}


def _fecha_corta(valor) -> str:
    """'2026-11-03 10:05:00' -> '03/11 10:05' (sin año, entra mejor en la tabla)."""
    texto = str(valor or "").strip()
    if len(texto) >= 16 and texto[4] == "-" and texto[7] == "-":
        return f"{texto[8:10]}/{texto[5:7]} {texto[11:16]}"
    return texto[:16] if texto else "-"


class _CargaThread(QThread):
    cargado = Signal(list)

    def __init__(self, local, parent=None):
        super().__init__(parent)
        self._local = local

    def run(self):
        try:
            # Antes de listar: pasa a 'ingresado' lo que ya tiene stock.
            em.sincronizar_ingresos()
            self.cargado.emit(em.listar_encargos(self._local))
        except Exception:
            logger.exception("Error cargando encargos")
            self.cargado.emit([])


class _EntregaThread(QThread):
    terminado = Signal(bool, str)

    def __init__(self, detalle_id, usuario, parent=None):
        super().__init__(parent)
        self._detalle_id = int(detalle_id)
        self._usuario = usuario

    def run(self):
        try:
            ok, msg = vm.entregar_encargo(self._detalle_id, self._usuario)
        except Exception as e:
            ok, msg = False, str(e)
        self.terminado.emit(bool(ok), str(msg or ""))


class EncargosDialog(QDialog):
    """Lista de encargos abiertos de un local (o de todos, si ``local`` es None)."""

    def __init__(self, local, username, parent=None):
        super().__init__(parent)
        self._local = local or None
        self._username = username or ""
        self._rows = []
        self._threads = []
        self.setWindowTitle("Encargos — productos vendidos sin stock")
        self.setModal(True)
        self.resize(1180, 560)
        try:
            import app_theme as _at

            self.setStyleSheet(
                _at.build_stylesheet(_at.is_dark_mode(), _at.get_font_size_px())
            )
        except Exception:
            pass

        layout = QVBoxLayout(self)

        self.titulo = QLabel(
            "Productos que se vendieron sin stock y esperan mercadería. "
            "Cuando la mercadería ingresa, el encargo pasa a «Ingresó» y el producto "
            "aparece resaltado y primero en el stock."
        )
        self.titulo.setWordWrap(True)
        layout.addWidget(self.titulo)

        barra = QHBoxLayout()
        barra.addWidget(QLabel("Mostrar:"))
        self.filtro = QComboBox()
        self.filtro.addItems(["Todos", "Ya ingresaron", "Falta mercadería"])
        self.filtro.currentIndexChanged.connect(self._pintar)
        barra.addWidget(self.filtro)
        barra.addStretch()
        self.resumen = QLabel("")
        barra.addWidget(self.resumen)
        self.btn_actualizar = QPushButton("Actualizar")
        self.btn_actualizar.clicked.connect(self.cargar)
        barra.addWidget(self.btn_actualizar)
        layout.addLayout(barra)

        self.tabla = QTableWidget(0, len(_COLUMNAS))
        self.tabla.setHorizontalHeaderLabels(_COLUMNAS)
        self.tabla.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabla.setItemDelegate(FondoDelegate(self.tabla))
        self.tabla.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabla.verticalHeader().setVisible(False)
        header = self.tabla.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.Stretch)
        # ResizeToContents no cuenta el botón de la celda: ancho fijo para que no se corte
        header.setSectionResizeMode(9, QHeaderView.Fixed)
        header.resizeSection(9, 140)
        # Filas de alto fijo: sin esto el botón de la última columna las estiraba a ~120 px
        self.tabla.verticalHeader().setDefaultSectionSize(46)
        layout.addWidget(self.tabla, 1)

        pie = QHBoxLayout()
        self.estado_label = QLabel("")
        pie.addWidget(self.estado_label, 1)
        cerrar = QPushButton("Cerrar")
        cerrar.clicked.connect(self.accept)
        pie.addWidget(cerrar)
        layout.addLayout(pie)

        self.cargar()

    # ── carga ────────────────────────────────────────────────────────────────
    def cargar(self):
        self.btn_actualizar.setEnabled(False)
        self.estado_label.setText("Cargando encargos...")
        t = _CargaThread(self._local, self)
        t.cargado.connect(self._on_cargado)
        t.finished.connect(lambda th=t: self._olvidar(th))
        self._threads.append(t)
        t.start()

    def _olvidar(self, th):
        try:
            self._threads.remove(th)
        except ValueError:
            pass

    def _on_cargado(self, rows):
        self._rows = list(rows or [])
        self.btn_actualizar.setEnabled(True)
        self.estado_label.setText("")
        self._pintar()

    # ── tabla ────────────────────────────────────────────────────────────────
    def _filas_visibles(self):
        modo = self.filtro.currentIndex()
        if modo == 1:
            return [r for r in self._rows if r.get("encargo_estado") == "ingresado"]
        if modo == 2:
            return [r for r in self._rows if r.get("encargo_estado") != "ingresado"]
        return list(self._rows)

    def _pintar(self, *_):
        filas = self._filas_visibles()
        ingresaron = sum(
            1 for r in self._rows if r.get("encargo_estado") == "ingresado"
        )
        self.resumen.setText(
            f"{len(self._rows)} encargo(s) abiertos — {ingresaron} ya ingresaron"
        )
        self.tabla.setRowCount(len(filas))
        for i, r in enumerate(filas):
            ingreso = r.get("encargo_estado") == "ingresado"
            partes = [
                r.get("producto_nombre") or "",
                r.get("producto_medida") or "",
                r.get("producto_color") or "",
            ]
            producto = "  ·  ".join(p for p in partes if p)
            valores = [
                "✅ Ingresó" if ingreso else "⏳ Pendiente",
                producto,
                str(int(r.get("cantidad") or 0)),
                r.get("cliente_nombre") or "",
                r.get("cliente_telefono") or "",
                str(r.get("numero_venta") or "")[-8:],
                _fecha_corta(r.get("fecha")),
                _fecha_corta(r.get("encargo_ingreso_fecha")) if ingreso else "-",
                _VIA_TEXTO.get(r.get("via_entrega"), ""),
            ]
            for c, v in enumerate(valores):
                item = QTableWidgetItem(v)
                if c in (2, 5, 6, 7):
                    item.setTextAlignment(Qt.AlignCenter)
                if ingreso:
                    item.setBackground(QColor(245, 158, 11, 70))
                    item.setData(ROL_FONDO, QColor(245, 158, 11, 80))
                self.tabla.setItem(i, c, item)
            self.tabla.setCellWidget(i, 9, self._boton_accion(r, ingreso))

    def _boton_accion(self, fila, ingreso):
        if not ingreso:
            etiqueta = QLabel("  Esperando  ")
            etiqueta.setToolTip("Todavía no ingresó la mercadería")
            etiqueta.setAlignment(Qt.AlignCenter)
            return etiqueta
        if fila.get("via_entrega") == "local":
            btn = QPushButton("Entregar")
            btn.setMinimumHeight(30)
            btn.setToolTip("Entrega el producto al cliente y descuenta el stock")
            btn.clicked.connect(lambda _=False, f=fila: self._entregar(f))
            return btn
        envio = fila.get("via_entrega") == "envio"
        etiqueta = QLabel("  Va por Envíos  " if envio else "  Completar seña  ")
        etiqueta.setToolTip(
            "Se entrega desde la pantalla de Envíos"
            if envio
            else "Se entrega al completar el pago de la seña"
        )
        etiqueta.setAlignment(Qt.AlignCenter)
        return etiqueta

    # ── entregar ─────────────────────────────────────────────────────────────
    def _entregar(self, fila):
        nombre = fila.get("producto_nombre") or "el producto"
        resp = QMessageBox.question(
            self,
            "Entregar encargo",
            f"¿Entregar {int(fila.get('cantidad') or 0)} × {nombre} a "
            f"{fila.get('cliente_nombre') or 'el cliente'}?\n\n"
            "Se descuenta del stock y el encargo se cierra.",
        )
        if resp != QMessageBox.Yes:
            return
        self.tabla.setEnabled(False)
        t = _EntregaThread(fila.get("detalle_id"), self._username, self)
        t.terminado.connect(self._on_entregado)
        t.finished.connect(lambda th=t: self._olvidar(th))
        self._threads.append(t)
        t.start()

    def _on_entregado(self, ok, msg):
        self.tabla.setEnabled(True)
        if not ok:
            QMessageBox.warning(self, "Encargos", msg or "No se pudo entregar.")
        self.cargar()

    def done(self, resultado):
        # Esperar a que terminen los hilos antes de destruir el diálogo.
        for t in list(self._threads):
            try:
                t.wait(3000)
            except Exception:
                pass
        super().done(resultado)
