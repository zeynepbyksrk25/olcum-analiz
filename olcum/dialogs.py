"""Uygulama pencereleri."""

from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtGui import QColor, QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTableView,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from . import core, formula, layout, script
from .i18n import tr

# shortcut: daha büyük saçılım seyreltilerek çizilir, yoğunluk haritası gerekirse değiştir.
MAX_POINTS = 200_000
MAX_BARS = 200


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
        if core.guess_x(names):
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
        self.breakpoints = QLineEdit(placeholderText=tr("Durma satırları, ör. 3, 7 (boş: hata ayıklama yok)"))
        self.watches = QLineEdit(placeholderText=tr("İzlenecek ifadeler, ; ile ayrılır"))
        box.addWidget(self.editor, 3)
        box.addWidget(self.breakpoints)
        box.addWidget(self.watches)
        box.addWidget(self.output, 1)
        box.addWidget(buttons)

    def run(self):
        self.run_button.setEnabled(False)
        code, sources = self.editor.toPlainText(), list(self.window.sources)

        def done(result):
            text, added = result
            self.run_button.setEnabled(True)
            self.output.setPlainText(text + self.window.add_script_channels(added))

        try:
            lines = [int(v) for v in self.breakpoints.text().replace(",", " ").split()]
        except ValueError:
            self.run_button.setEnabled(True)
            self.window.show_error(tr("Durma satırları tam sayı olmalı."))
            return
        if lines:  # hata ayıklama arayüz iş parçacığında çalışır ki durma penceresi açılabilsin
            watches = [w.strip() for w in self.watches.text().split(";") if w.strip()]
            self.window._set_busy(True, tr("Script çalışıyor"))
            try:
                result = script.run(code, sources, script.Debugger(lines, self.pause, watches))
            finally:
                self.window._set_busy(False)
            done(result)
            return
        self.window._run(tr("Script çalışıyor"), lambda: script.run(code, sources), done,
                         failed=lambda: self.run_button.setEnabled(True))

    def pause(self, line, values):
        """Durma penceresi: "step", "continue" veya "stop". Kapatmak durdurur."""
        dialog = QDialog(self)
        dialog.setWindowTitle(tr("Satır {n} öncesinde duruldu", n=line))
        dialog.resize(640, 400)
        table = QTableWidget(len(values), 2)
        table.setHorizontalHeaderLabels([tr("Değişken"), tr("Değer")])
        table.horizontalHeader().setStretchLastSection(True)
        for row, (name, value) in enumerate(values.items()):
            table.setItem(row, 0, QTableWidgetItem(name))
            table.setItem(row, 1, QTableWidgetItem(value))
        buttons = QDialogButtonBox()
        dialog.action = "stop"
        for text, action, key in ((tr("Adım (F10)"), "step", "F10"), (tr("Devam (F5)"), "continue", "F5"),
                                  (tr("Durdur"), "stop", "Shift+F5")):
            button = buttons.addButton(text, QDialogButtonBox.ActionRole)
            button.setShortcut(key)
            button.clicked.connect(lambda _=False, a=action: (setattr(dialog, "action", a), dialog.accept()))
        box = QVBoxLayout(dialog)
        box.addWidget(QLabel(self.editor.toPlainText().splitlines()[line - 1].strip()))
        box.addWidget(table)
        box.addWidget(buttons)
        dialog.exec()
        return dialog.action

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

    KINDS = (("Saçılım (scatter)", "scatter"), ("XY çizgi", "line"), ("Histogram", "histogram"),
             ("Çubuk (bar)", "bar"), ("Tablo", "table"), ("Tekil değer", "value"))

    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Yeni grafik: {name}", name=source.path.name))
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
        form.addRow(tr("X (histogram ve tekil değerde kanal)"), self.x)
        form.addRow("Y", self.y)
        self.kind.currentIndexChanged.connect(lambda: self.y.setEnabled(self.kind.currentData() not in ("histogram", "value")))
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
    if kind == "bar":
        window.setWindowTitle(f"{y_label} – {x_label}")
        keep = np.isfinite(x) & np.isfinite(y)
        x, y = x[keep], y[keep]
        if not 0 < len(y) <= MAX_BARS:
            raise ValueError(tr("Çubuk grafik 1 ile {n} arası değer alır; önce keep() ile ayıklayın.", n=MAX_BARS))
        window.plot.addItem(pg.BarGraphItem(x=np.arange(len(y)), height=y, width=0.7, brush=(80, 140, 220)))
        step = max(1, len(x) // 20)  # etiketler üst üste binmesin
        window.plot.getAxis("bottom").setTicks([[(i, f"{x[i]:g}") for i in range(0, len(x), step)]])
        window.plot.setLabel("left", y_label)
    elif kind == "histogram":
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


def value_window(parent, label, x, y):
    """Tekil değer göstergesi: son değer büyük, altında özet."""
    summary = core.stats(x, y)
    if not summary:
        raise ValueError(tr("Histogram için sayısal değer yok."))
    window = QDialog(parent)
    window.setWindowTitle(label)
    window.resize(360, 200)
    window.value = QLabel(f"{y[np.isfinite(y)][-1]:.6g}", alignment=Qt.AlignCenter)
    window.value.setStyleSheet("font-size: 56px; font-weight: bold")
    box = QVBoxLayout(window)
    box.addWidget(QLabel(label, alignment=Qt.AlignCenter))
    box.addWidget(window.value)
    text = "   ".join(f"{tr(k)}: {summary[k]:.6g}" for k in ("min", "ortalama", "maks"))
    box.addWidget(QLabel(text, alignment=Qt.AlignCenter))
    window.show()
    return window


class ColumnsModel(QAbstractTableModel):
    """Dizileri kopyalamadan gösterir; yalnız görünen hücreler biçimlendirilir."""

    def __init__(self, columns, parent=None):
        super().__init__(parent)
        self.columns = columns  # [(başlık, dizi)]

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns[0][1])

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.columns)

    def data(self, index, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return f"{self.columns[index.column()][1][index.row()]:.6g}"

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            return self.columns[section][0] if orientation == Qt.Horizontal else section + 1


def table_window(parent, columns):
    window = QDialog(parent)
    window.setWindowTitle(tr("Tablo"))
    window.resize(720, 520)
    window.view = QTableView()
    window.view.setModel(ColumnsModel(columns, window))
    QVBoxLayout(window).addWidget(window.view)
    window.show()
    return window


class CurveStyleDialog(QDialog):
    def __init__(self, style, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Eğri stili"))
        color, line, width = style
        self.color = QPushButton(color)
        self.color.clicked.connect(self._pick)
        self.line = QComboBox()
        for name, key in zip(("Düz", "Kesikli", "Noktalı"), layout.LINE_STYLES):
            self.line.addItem(tr(name), key)
        self.line.setCurrentIndex(self.line.findData(line))
        self.width = QDoubleSpinBox(minimum=0.5, maximum=5, singleStep=0.5, value=width)
        form = QFormLayout(self)
        form.addRow(tr("Renk"), self.color)
        form.addRow(tr("Çizgi"), self.line)
        form.addRow(tr("Kalınlık"), self.width)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def _pick(self):
        color = QColorDialog.getColor(QColor(self.color.text()), self)
        if color.isValid():
            self.color.setText(color.name())

    def style_value(self):
        return [self.color.text(), self.line.currentData(), self.width.value()]


def _number(text):
    return float(text.strip().replace(",", "."))


class PanelDialog(QDialog):
    def __init__(self, settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Panel ayarları"))
        self.title = QLineEdit(settings.get("title", ""))
        self.ylabel = QLineEdit(settings.get("ylabel", ""))
        self.ymin, self.ymax = (
            QLineEdit("" if settings.get(k) is None else f"{settings[k]:g}", placeholderText=tr("otomatik"))
            for k in ("ymin", "ymax")
        )
        self.limits = QPlainTextEdit("\n".join(f"{v:g}; {t}" for v, t in settings.get("limits", [])))
        self.notes = QPlainTextEdit("\n".join(f"{x:g}; {y:g}; {t}" for x, y, t in settings.get("notes", [])))
        self.error = QLabel(wordWrap=True)
        self.error.setStyleSheet("color: #c00")
        form = QFormLayout(self)
        form.addRow(tr("Başlık"), self.title)
        form.addRow(tr("Y ekseni adı"), self.ylabel)
        form.addRow("Y min", self.ymin)
        form.addRow("Y max", self.ymax)
        form.addRow(tr("Limit çizgileri\n(değer; etiket)"), self.limits)
        form.addRow(tr("Açıklamalar\n(x; y; metin)"), self.notes)
        form.addRow(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def settings(self):
        """Boş alanlar sözlüğe girmez; geçersiz girişte ValueError."""
        result = {"title": self.title.text().strip(), "ylabel": self.ylabel.text().strip()}
        for key, widget in (("ymin", self.ymin), ("ymax", self.ymax)):
            if widget.text().strip():
                result[key] = _number(widget.text())
        if "ymin" in result and "ymax" in result and result["ymin"] >= result["ymax"]:
            raise ValueError("ymin >= ymax")
        result["limits"] = []
        for line in filter(str.strip, self.limits.toPlainText().splitlines()):
            value, _, text = line.partition(";")
            result["limits"].append([_number(value), text.strip()])
        result["notes"] = []
        for line in filter(str.strip, self.notes.toPlainText().splitlines()):
            x, y, text = line.split(";", 2)
            result["notes"].append([_number(x), _number(y), text.strip()])
        result = {k: v for k, v in result.items() if v not in ("", [])}
        try:
            layout.check_settings(result)
        except AssertionError:
            raise ValueError("nan/inf") from None
        return result

    def accept(self):
        try:
            self.settings()
        except ValueError as e:
            self.error.setText(tr("Geçersiz giriş: {e}", e=e))
            return
        super().accept()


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
