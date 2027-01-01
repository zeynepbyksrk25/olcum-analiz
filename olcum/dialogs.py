"""Uygulama pencereleri."""

from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from . import core, formula, script
from .i18n import tr

# shortcut: daha büyük saçılım seyreltilerek çizilir, yoğunluk haritası gerekirse değiştir.
MAX_POINTS = 200_000


class CsvDialog(QDialog):
    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path
        suffix = Path(path).suffix.lower()
        self.setWindowTitle(tr("İçe aktar: {name}", name=Path(path).name))
        guess = core.guess_options(path)
        self.delimiter = self._combo([(tr("Noktalı virgül ;"), ";"), (tr("Virgül ,"), ","), (tr("Sekme"), "\t")], guess.delimiter)
        self.decimal = self._combo([(tr("Virgül ,"), ","), (tr("Nokta ."), ".")], guess.decimal)
        self.encoding = self._combo([("UTF-8", "utf-8"), (tr("Türkçe Windows (1254)"), "cp1254")], guess.encoding)
        self.header_row = QSpinBox(minimum=1, maximum=1000, value=guess.header_row)
        self.unit_row = QCheckBox(tr("Başlığın altında birim satırı var"))
        self.x_axis = QComboBox()
        self.sheet = QComboBox()
        if suffix == ".xlsx":
            self.sheet.addItems(core.excel_sheets(path))

        form = QFormLayout(self)
        if suffix == ".xlsx":
            form.addRow(tr("Sayfa"), self.sheet)
        elif suffix != ".parquet":
            form.addRow(tr("Ayraç"), self.delimiter)
            form.addRow(tr("Ondalık işareti"), self.decimal)
            form.addRow(tr("Karakter kodlaması"), self.encoding)
        if suffix != ".parquet":
            form.addRow(tr("Başlık satırı"), self.header_row)
            form.addRow("", self.unit_row)
        form.addRow(tr("X ekseni"), self.x_axis)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        for combo in (self.delimiter, self.encoding, self.sheet):
            combo.currentIndexChanged.connect(self._fill_x)
        self.header_row.valueChanged.connect(self._fill_x)
        self._fill_x()

    @staticmethod
    def _combo(items, current):
        combo = QComboBox()
        for label, data in items:
            combo.addItem(label, data)
        combo.setCurrentIndex(combo.findData(current))
        return combo

    def options(self):
        return core.CsvOptions(
            self.delimiter.currentData(),
            self.decimal.currentData(),
            self.header_row.value(),
            self.unit_row.isChecked(),
            self.encoding.currentData(),
            self.sheet.currentText(),
        )

    def _fill_x(self):
        self.x_axis.clear()
        self.x_axis.addItem(tr("Satır numarası"), None)
        try:
            names, _ = core.column_names(self.path, self.options())
        except Exception:
            return  # hata içe aktarırken gösterilir
        for name in names:
            self.x_axis.addItem(name, name)
        if names and any(k in names[0].lower() for k in ("time", "zaman", "süre")):
            self.x_axis.setCurrentIndex(1)


class FormulaDialog(QDialog):
    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.source = source
        self.setWindowTitle(tr("Yeni hesap: {name}", name=source.path.name))
        self.resize(560, 420)

        self.template = QComboBox()
        self.template.addItem(tr("Boş"), None)
        for name, text, unit in formula.TEMPLATES:
            self.template.addItem(tr(name), (tr(name), text, unit))
        self.name = QLineEdit()
        self.text = QLineEdit(placeholderText=tr("Örnek: 2*pi*[Devir]*[Tork]"))
        self.unit = QLineEdit(placeholderText=tr("Boşsa sonuç birimi aynen kalır"))
        self.channels = QListWidget()
        self.channels.addItems([c.label for c in source.channels])
        self.error = QLabel(wordWrap=True)
        self.error.setStyleSheet("color: #c00")

        form = QFormLayout(self)
        form.addRow(tr("Şablon"), self.template)
        form.addRow(tr("Ad"), self.name)
        form.addRow(tr("Formül"), self.text)
        form.addRow(tr("Hedef birim"), self.unit)
        form.addRow(tr("Kanallar\n(çift tıkla ekle)"), self.channels)
        form.addRow(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        self.template.currentIndexChanged.connect(self._use_template)
        self.channels.itemDoubleClicked.connect(lambda item: self.text.insert(f"[{item.text()}]"))

    def _use_template(self):
        if data := self.template.currentData():
            for widget, value in zip((self.name, self.text, self.unit), data):
                widget.setText(value)

    def accept(self):
        try:
            if not self.name.text().strip():
                raise ValueError(tr("Ad boş olamaz."))
            for used in formula.parse(self.text.text())[1]:
                core.find_channel(self.source, used)
            formula.parse_unit(self.unit.text())
        except ValueError as e:
            self.error.setText(str(e))
            return
        super().accept()


class ScriptDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.setWindowTitle("Python script")
        self.resize(720, 560)
        self.editor = QPlainTextEdit(window.script_text)
        self.output = QPlainTextEdit(readOnly=True)
        font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        self.editor.setFont(font)
        self.output.setFont(font)
        buttons = QDialogButtonBox()
        self.run_button = buttons.addButton(tr("Çalıştır (Ctrl+Enter)"), QDialogButtonBox.ActionRole)
        self.run_button.setShortcut("Ctrl+Return")
        buttons.addButton(tr("Aç…"), QDialogButtonBox.ActionRole).clicked.connect(self.open_file)
        buttons.addButton(tr("Kaydet…"), QDialogButtonBox.ActionRole).clicked.connect(self.save_file)
        buttons.addButton(tr("Kapat"), QDialogButtonBox.RejectRole).clicked.connect(self.reject)
        self.run_button.clicked.connect(self.run)
        box = QVBoxLayout(self)
        box.addWidget(self.editor, 3)
        box.addWidget(self.output, 1)
        box.addWidget(buttons)

    def run(self):
        self.run_button.setEnabled(False)
        code, sources = self.editor.toPlainText(), list(self.window.sources)

        def done(result):
            text, added = result
            self.run_button.setEnabled(True)
            self.output.setPlainText(text + self.window.add_script_channels(added))

        self.window._run(tr("Script çalışıyor"), lambda: script.run(code, sources), done,
                         failed=lambda: self.run_button.setEnabled(True))

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Script aç"), "", "Python (*.py)")
        if path:  # yalnız gösterilir, kendiliğinden çalışmaz
            try:
                self.editor.setPlainText(Path(path).read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError) as e:
                self.window.show_error(str(e))

    def save_file(self):
        path, _ = QFileDialog.getSaveFileName(self, tr("Script kaydet"), "", "Python (*.py)")
        if path:
            try:
                Path(path).write_text(self.editor.toPlainText(), encoding="utf-8")
            except OSError as e:
                self.window.show_error(str(e))

    def reject(self):
        if self.run_button.isEnabled():  # çalışırken kapanmaz
            self.window.script_text = self.editor.toPlainText()
            super().reject()


class ChartDialog(QDialog):
    """XY çizgi, saçılım veya histogram için kanal seçimi."""

    KINDS = (("Saçılım (scatter)", "scatter"), ("XY çizgi", "line"), ("Histogram", "histogram"))

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Yeni XY / histogram: {name}", name=source.path.name))
        self.kind = QComboBox()
        for name, key in self.KINDS:
            self.kind.addItem(tr(name), key)
        self.x, self.y = QComboBox(), QComboBox()
        for channel in source.channels:
            self.x.addItem(channel.label, channel)
            self.y.addItem(channel.label, channel)
        self.y.setCurrentIndex(min(1, self.y.count() - 1))
        form = QFormLayout(self)
        form.addRow(tr("Tür"), self.kind)
        form.addRow(tr("X (histogramda değer)"), self.x)
        form.addRow("Y", self.y)
        self.kind.currentIndexChanged.connect(lambda: self.y.setEnabled(self.kind.currentData() != "histogram"))
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)


def chart_window(parent, kind, x_label, x, y_label=None, y=None):
    """Ayrı bir grafik penceresi açar."""
    window = QDialog(parent)
    window.resize(720, 520)
    window.plot = pg.PlotWidget()
    window.plot.showGrid(x=True, y=True, alpha=0.3)
    window.plot.setLabel("bottom", x_label)
    if kind == "histogram":
        window.setWindowTitle(f"Histogram: {x_label}")
        values = x[np.isfinite(x)]
        if not values.size:
            raise ValueError(tr("Histogram için sayısal değer yok."))
        counts, edges = np.histogram(values, bins=50)
        window.plot.plot(edges, counts, stepMode="center", fillLevel=0, brush=(80, 140, 220, 160))
        window.plot.setLabel("left", tr("Adet"))
    else:
        window.setWindowTitle(f"{y_label} – {x_label}")
        keep = np.isfinite(x) & np.isfinite(y)
        x, y = x[keep], y[keep]
        if kind == "scatter":
            step = max(1, len(x) // MAX_POINTS)
            if step > 1:
                window.setWindowTitle(tr("{title} (her {step}. nokta)", title=window.windowTitle(), step=step))
            window.plot.plot(x[::step], y[::step], pen=None, symbol="o", symbolSize=4, symbolPen=None)
        else:
            window.plot.plot(x, y)
        window.plot.setLabel("left", y_label)
    QVBoxLayout(window).addWidget(window.plot)
    window.show()
    return window


class StatsDialog(QDialog):
    def __init__(self, rows, low, high, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("İstatistik: görünen aralık {span}", span=f"{low:g} – {high:g}"))
        self.resize(820, 300)
        keys = next((list(r[1]) for r in rows if r[1]), [])
        self.table = QTableWidget(len(rows), len(keys) + 1)
        self.table.setHorizontalHeaderLabels([tr("Kanal"), *map(tr, keys)])
        for row, (name, values) in enumerate(rows):
            self.table.setItem(row, 0, QTableWidgetItem(name))
            for column, key in enumerate(keys, 1):
                self.table.setItem(row, column, QTableWidgetItem(f"{values[key]:.6g}" if values else "–"))
        self.table.resizeColumnsToContents()
        QVBoxLayout(self).addWidget(self.table)
