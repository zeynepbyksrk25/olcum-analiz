import sys
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QSpinBox,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import __version__, core


class CsvDialog(QDialog):
    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path
        self.setWindowTitle(f"CSV içe aktar: {Path(path).name}")
        guess = core.guess_options(path)
        self.delimiter = self._combo([("Noktalı virgül ;", ";"), ("Virgül ,", ","), ("Sekme", "\t")], guess.delimiter)
        self.decimal = self._combo([("Virgül ,", ","), ("Nokta .", ".")], guess.decimal)
        self.encoding = self._combo([("UTF-8", "utf-8"), ("Türkçe Windows (1254)", "cp1254")], guess.encoding)
        self.header_row = QSpinBox(minimum=1, maximum=1000, value=guess.header_row)
        self.unit_row = QCheckBox("Başlığın altında birim satırı var")
        self.x_axis = QComboBox()

        form = QFormLayout(self)
        form.addRow("Ayraç", self.delimiter)
        form.addRow("Ondalık işareti", self.decimal)
        form.addRow("Karakter kodlaması", self.encoding)
        form.addRow("Başlık satırı", self.header_row)
        form.addRow("", self.unit_row)
        form.addRow("X ekseni", self.x_axis)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

        for combo in (self.delimiter, self.encoding):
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
        )

    def _fill_x(self):
        self.x_axis.clear()
        self.x_axis.addItem("Satır numarası", None)
        try:
            names, _ = core.column_names(self.path, self.options())
        except (OSError, ValueError, IndexError):
            return  # hata içe aktarırken gösterilir
        for name in names:
            self.x_axis.addItem(name, name)
        if names and any(k in names[0].lower() for k in ("time", "zaman", "süre")):
            self.x_axis.setCurrentIndex(1)


class Worker(QThread):
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn, parent):
        super().__init__(parent)
        self.fn = fn

    def run(self):
        try:
            result = self.fn()
        except Exception as e:  # her okuma hatası kullanıcıya gösterilir
            self.failed.emit(str(e) or type(e).__name__)
        else:
            self.done.emit(result)


class Curve(pg.PlotDataItem):
    """clipToView açıkken pyqtgraph sınırları yalnız görünen parçadan alır ve
    "tümünü göster" bozulur; sınırlar burada verinin tamamından hesaplanır."""

    def __init__(self, x, y, **kwargs):
        super().__init__(**kwargs)
        self.bounds = []
        for values in (x, y):
            values = values[np.isfinite(values)]
            self.bounds.append((values.min(), values.max()) if values.size else (None, None))
        # Ekran kadar min/max örnek çizilir, ani tepeler kaybolmaz.
        # shortcut: NaN içeren aralık grafikte boşluk olur, sorun olursa kendi seyreltmemizi yaz.
        self.setDownsampling(auto=True, method="peak")
        self.setClipToView(bool(np.all(np.diff(x) >= 0)))  # yalnız artan X'te geçerli
        self.setData(x, y)

    def dataBounds(self, ax, frac=1.0, orthoRange=None):
        return self.bounds[ax]


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Ölçüm Analiz {__version__}")
        self.resize(1200, 750)
        self.curves = {}  # (kaynak, kanal) -> eğri
        self.sources = []
        self.worker = None
        self.color_index = 0

        self.search = QLineEdit(placeholderText="Kanal ara (ad veya birim)")
        self.search.textChanged.connect(self._filter)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Kanal", "Birim"])
        self.tree.setColumnWidth(0, 230)
        self.tree.itemChanged.connect(self._toggle)

        left = QWidget()
        layout = QVBoxLayout(left)
        layout.addWidget(self.search)
        layout.addWidget(self.tree)

        self.plot = pg.PlotWidget()
        self.plot.addLegend()
        self.plot.showGrid(x=True, y=True, alpha=0.3)

        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(self.plot)
        split.setSizes([350, 850])
        self.setCentralWidget(split)

        menu = self.menuBar().addMenu("Dosya")
        self.open_action = QAction("Aç…", self, shortcut=QKeySequence.Open, triggered=self.choose_files)
        menu.addAction(self.open_action)
        menu.addAction(QAction("Grafiği temizle", self, triggered=self.clear_plot))

    # --- arka plan işi: aynı anda tek iş, böylece kaynaklar eşzamanlı okunmaz
    def _run(self, message, fn, done, failed=None):
        self._set_busy(True, message)
        self.worker = Worker(fn, self)

        def on_done(result):
            self._set_busy(False)
            done(result)

        def on_failed(error):
            self._set_busy(False)
            if failed:
                failed()
            self.show_error(error)

        self.worker.done.connect(on_done)
        self.worker.failed.connect(on_failed)
        self.worker.start()

    def _set_busy(self, busy, message=""):
        self.tree.setEnabled(not busy)
        self.open_action.setEnabled(not busy)
        self.statusBar().showMessage(message)

    def show_error(self, message):
        QMessageBox.warning(self, "Hata", message)

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Ölçüm dosyası aç", "", "Ölçüm dosyaları (*.mf4 *.mdf *.dat *.csv *.txt);;Tüm dosyalar (*)"
        )
        self.open_files(paths)

    def open_files(self, paths):
        # Önce tüm pencereler sorulur, sonra dosyalar sırayla okunur.
        jobs = []
        for path in paths:
            if Path(path).suffix.lower() in core.MDF_SUFFIXES:
                jobs.append((path, lambda p=path: core.MdfSource(p)))
                continue
            try:
                dialog = CsvDialog(path, self)
            except (OSError, ValueError) as e:
                self.show_error(f"{path}\n{e}")
                continue
            if dialog.exec() == QDialog.Accepted:
                options, x_name = dialog.options(), dialog.x_axis.currentData()
                jobs.append((path, lambda p=path, o=options, x=x_name: core.CsvSource(p, o, x)))
        self._open_next(jobs)

    def _open_next(self, jobs):
        if not jobs:
            return
        (path, load), rest = jobs[0], jobs[1:]

        def done(source):
            self.add_source(source)
            self._open_next(rest)

        self._run(f"Okunuyor: {path}", load, done, failed=lambda: self._open_next(rest))

    def add_source(self, source):
        self.sources.append(source)
        root = QTreeWidgetItem([source.path.name])
        root.setToolTip(0, str(source.path))
        for channel in source.channels:
            item = QTreeWidgetItem([channel.name, channel.unit])
            item.setCheckState(0, Qt.Unchecked)
            item.setData(0, Qt.UserRole, (len(self.sources) - 1, channel))
            root.addChild(item)
        self.tree.addTopLevelItem(root)
        root.setExpanded(True)
        self._filter(self.search.text())

    def _filter(self, text):
        text = text.casefold()
        for r in range(self.tree.topLevelItemCount()):
            root = self.tree.topLevelItem(r)
            for i in range(root.childCount()):
                item = root.child(i)
                item.setHidden(text not in f"{item.text(0)} {item.text(1)}".casefold())

    def _toggle(self, item, column):
        data = item.data(0, Qt.UserRole)
        if data is None or column != 0:
            return
        index, channel = data
        key = (index, channel)
        if item.checkState(0) != Qt.Checked:
            if curve := self.curves.pop(key, None):
                self.plot.removeItem(curve)
            return
        if key in self.curves:
            return
        source = self.sources[index]

        def done(xy):
            x, y = xy
            unit = f" [{channel.unit}]" if channel.unit else ""
            curve = Curve(x, y, name=f"{channel.name}{unit} – {source.path.name}", pen=pg.intColor(self.color_index))
            self.color_index += 1
            self.plot.addItem(curve)
            self.curves[key] = curve
            # autoRange() kırpılmış veriye bakar; zoom sonrası tüm veriyi göstermez.
            self.plot.enableAutoRange()

        self._run(f"Okunuyor: {channel.name}", lambda: source.read(channel), done,
                  failed=lambda: item.setCheckState(0, Qt.Unchecked))

    def clear_plot(self):
        for r in range(self.tree.topLevelItemCount()):
            root = self.tree.topLevelItem(r)
            for i in range(root.childCount()):
                root.child(i).setCheckState(0, Qt.Unchecked)

    def closeEvent(self, event):
        if self.worker:
            self.worker.wait()
        for source in self.sources:
            source.close()
        super().closeEvent(event)


def smoke_test(window):
    """Paketlenmiş exe'nin CSV ve MDF okuyup çizebildiğini doğrular (CI kullanır)."""
    import tempfile

    from asammdf import MDF, Signal as MdfSignal

    with tempfile.TemporaryDirectory() as tmp:
        csv_path = Path(tmp) / "a.csv"
        csv_path.write_text("time;rpm\n0;1,5\n1;2,5\n", encoding="utf-8")
        mdf = MDF(version="4.10")
        mdf.append([MdfSignal(np.array([1.0, 2.0]), np.array([0.0, 1.0]), name="tork")])
        mdf_path = mdf.save(Path(tmp) / "b.mf4")
        mdf.close()
        for source in (core.CsvSource(csv_path, core.guess_options(csv_path), "time"), core.MdfSource(mdf_path)):
            channel = source.channels[-1]
            _, y = source.read(channel)
            assert len(y) == 2
            window.add_source(source)
            source.close()


def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    if "--smoke" in sys.argv:
        smoke_test(window)
        app.processEvents()
        return 0
    return app.exec()
