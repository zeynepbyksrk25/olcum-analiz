import argparse
import sys
from dataclasses import replace
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QAction, QFontDatabase, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QSpinBox,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import __version__, core, formula, layout, report, script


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


class FormulaDialog(QDialog):
    def __init__(self, source, parent=None):
        super().__init__(parent)
        self.source = source
        self.setWindowTitle(f"Yeni hesap: {source.path.name}")
        self.resize(560, 420)

        self.template = QComboBox()
        self.template.addItem("Boş", None)
        for name, text, unit in formula.TEMPLATES:
            self.template.addItem(name, (name, text, unit))
        self.name = QLineEdit()
        self.text = QLineEdit(placeholderText="Örnek: 2*pi*[Devir]*[Tork]")
        self.unit = QLineEdit(placeholderText="Boşsa sonuç birimi aynen kalır")
        self.channels = QListWidget()
        self.channels.addItems([c.label for c in source.channels])
        self.error = QLabel(wordWrap=True)
        self.error.setStyleSheet("color: #c00")

        form = QFormLayout(self)
        form.addRow("Şablon", self.template)
        form.addRow("Ad", self.name)
        form.addRow("Formül", self.text)
        form.addRow("Hedef birim", self.unit)
        form.addRow("Kanallar\n(çift tıkla ekle)", self.channels)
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
                raise ValueError("Ad boş olamaz.")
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
        self.run_button = buttons.addButton("Çalıştır (Ctrl+Enter)", QDialogButtonBox.ActionRole)
        self.run_button.setShortcut("Ctrl+Return")
        buttons.addButton("Aç…", QDialogButtonBox.ActionRole).clicked.connect(self.open_file)
        buttons.addButton("Kaydet…", QDialogButtonBox.ActionRole).clicked.connect(self.save_file)
        buttons.addButton("Kapat", QDialogButtonBox.RejectRole).clicked.connect(self.reject)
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

        self.window._run("Script çalışıyor", lambda: script.run(code, sources), done,
                         failed=lambda: self.run_button.setEnabled(True))

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Script aç", "", "Python (*.py)")
        if path:  # yalnız gösterilir, kendiliğinden çalışmaz
            try:
                self.editor.setPlainText(Path(path).read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError) as e:
                self.window.show_error(str(e))

    def save_file(self):
        path, _ = QFileDialog.getSaveFileName(self, "Script kaydet", "", "Python (*.py)")
        if path:
            try:
                Path(path).write_text(self.editor.toPlainText(), encoding="utf-8")
            except OSError as e:
                self.window.show_error(str(e))

    def reject(self):
        if self.run_button.isEnabled():  # çalışırken kapanmaz
            self.window.script_text = self.editor.toPlainText()
            super().reject()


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


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"Ölçüm Analiz {__version__}")
        self.resize(1200, 750)
        self.curves = {}  # (kaynak, kanal anahtarı) -> (panel, eğri)
        self.script_text = script.HELP
        self.sources = []
        self.originals = []  # kaynak başına: anahtar -> dosyadaki hâliyle kanal
        self.worker = None
        self.color_index = 0
        self.channel_map = core.ChannelMap()

        self.search = QLineEdit(placeholderText="Kanal ara (ad veya birim)")
        self.search.textChanged.connect(self._filter)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Kanal", "Birim"])
        self.tree.setColumnWidth(0, 230)
        self.tree.itemChanged.connect(self._toggle)
        self.tree.setContextMenuPolicy(Qt.ActionsContextMenu)
        for text, slot in (
            ("Yeni hesap…", self.new_formula),
            ("Standart ad ver…", lambda: self.edit_mapping("alias")),
            ("Eksik birimi tanımla…", lambda: self.edit_mapping("unit")),
        ):
            self.tree.addAction(QAction(text, self.tree, triggered=slot))

        left = QWidget()
        layout = QVBoxLayout(left)
        layout.addWidget(self.search)
        layout.addWidget(self.tree)

        self.plots = []
        self.plot = None  # etkin panel
        self.panel_box = QSplitter(Qt.Vertical)
        self.add_panel()

        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(self.panel_box)
        split.setSizes([350, 850])
        self.setCentralWidget(split)

        self.menu_actions = []
        self.open_action = self._menu("Dosya", [("Aç…", QKeySequence.Open, self.choose_files)])[0]
        self._menu("Dosya", [
            ("Layout aç…", None, self.choose_layout),
            ("Layout kaydet…", "Ctrl+S", self.save_layout),
            ("Rapor kaydet (PDF/PNG/SVG)…", "Ctrl+P", self.save_report),
            ("Toplu rapor…", None, self.choose_batch),
        ])
        self._menu("Grafik", [
            ("Yeni panel", "Ctrl+T", self.add_panel),
            ("Etkin paneli kaldır", "Ctrl+W", self.remove_panel),
            ("Grafiği temizle", None, self.clear_plot),
        ])
        self._menu("Hesap", [("Yeni hesap…", "Ctrl+H", self.new_formula), ("Python script…", "Ctrl+E", self.open_script)])

    def _menu(self, title, entries):
        bar = self.menuBar()
        menu = next((a.menu() for a in bar.actions() if a.text() == title), None) or bar.addMenu(title)
        actions = []
        for text, shortcut, slot in entries:
            action = QAction(text, self)
            if shortcut:
                action.setShortcut(shortcut)
            action.triggered.connect(lambda _=False, slot=slot: slot())
            menu.addAction(action)
            actions.append(action)
        self.menu_actions += actions
        return actions

    # --- paneller
    def add_panel(self):
        plot = pg.PlotWidget()
        plot.addLegend()
        plot.showGrid(x=True, y=True, alpha=0.3)
        plot.scene().sigMouseClicked.connect(lambda _, p=plot: self.activate(p))
        if self.plots:
            plot.setXLink(self.plots[0])
        self.plots.append(plot)
        self.panel_box.addWidget(plot)
        self.activate(plot)

    def activate(self, plot):
        self.plot = plot
        for other in self.plots:
            title = "● Etkin panel" if other is plot and len(self.plots) > 1 else None
            other.setTitle(title)

    def remove_panel(self):
        if len(self.plots) == 1:
            self.clear_plot()
            return
        gone = self.plot
        for item in self._items():
            entry = self.curves.get(self._key(item))
            if entry and entry[0] is gone:
                item.setCheckState(0, Qt.Unchecked)
        self.plots.remove(gone)
        for plot in self.plots:
            plot.setXLink(None)
        for plot in self.plots[1:]:
            plot.setXLink(self.plots[0])
        gone.setParent(None)
        gone.deleteLater()
        self.activate(self.plots[-1])

    @staticmethod
    def _key(item):
        index, channel = item.data(0, Qt.UserRole)
        return index, channel.key

    # --- layout, rapor, toplu işlem, script
    def _panels(self):
        """Panel başına (kaynak, kanal, eğri)."""
        panels = [[] for _ in self.plots]
        for item in self._items():
            if entry := self.curves.get(self._key(item)):
                index, channel = item.data(0, Qt.UserRole)
                panels[self.plots.index(entry[0])].append((self.sources[index], channel, entry[1]))
        return panels

    def layout_data(self):
        return layout.build([[(s, c) for s, c, _ in p] for p in self._panels()], self.sources)

    def save_layout(self, path=None):
        path = path or QFileDialog.getSaveFileName(self, "Layout kaydet", "", "Layout (*.layout.json)")[0]
        if path:
            try:
                layout.save(self.layout_data(), path)
            except OSError as e:
                self.show_error(str(e))

    def choose_layout(self):
        path, _ = QFileDialog.getOpenFileName(self, "Layout aç", "", "Layout (*.json)")
        if path:
            self.apply_layout(path)

    def _current_index(self):
        current = self.tree.currentItem()
        root = current.parent() or current if current else self.tree.topLevelItem(0)
        return self.tree.indexOfTopLevelItem(root)

    def apply_layout(self, path):
        """Layout'u seçili dosyaya uygular; grafik yeniden kurulur."""
        if not self.sources:
            self.show_error("Önce bir ölçüm dosyası açın.")
            return
        try:
            data = layout.load(path)
        except (OSError, ValueError) as e:
            self.show_error(str(e))
            return
        index = self._current_index()
        source = self.sources[index]
        root = self.tree.topLevelItem(index)

        def load():
            known = len(source.channels)
            panels, errors = layout.apply(source, data)
            curves = [[(c, core.read(source, c)) for c in p] for p in panels]
            return source.channels[known:], curves, errors

        def done(result):
            new, panels, errors = result
            for channel in new:
                self._add_item(root, index, channel)
            self.clear_plot()
            while len(self.plots) > 1:
                self.remove_panel()
            items = {root.child(i).data(0, Qt.UserRole)[1].key: root.child(i) for i in range(root.childCount())}
            for n, panel in enumerate(panels):
                if n:
                    self.add_panel()
                for channel, (x, y) in panel:
                    self._draw(index, channel, x, y)
                    self._check_silently(items[channel.key])
            if errors:
                self.show_error("Layout eksik uygulandı. Eksik kanala sağ tıklayıp standart ad verebilirsiniz:\n"
                                + "\n".join(errors))

        self._run("Layout uygulanıyor", load, done)

    def _check_silently(self, item):
        self.tree.blockSignals(True)
        item.setCheckState(0, Qt.Checked)
        self.tree.blockSignals(False)
        self.tree.viewport().update()

    def save_report(self, path=None):
        path = path or QFileDialog.getSaveFileName(
            self, "Rapor kaydet", "rapor.pdf", "PDF (*.pdf);;PNG (*.png);;SVG (*.svg)")[0]
        if not path:
            return
        panels = self._panels()
        curves = [[(report.label(s, c), *curve.getOriginalDataset()) for s, c, curve in p] for p in panels]
        sources = list({id(s): s for p in panels for s, _, _ in p}.values())
        self._run("Rapor yazılıyor", lambda: report.render(curves, path, sources),
                  lambda _: self.statusBar().showMessage(f"Rapor kaydedildi: {path}"))

    def choose_batch(self):
        data = self.layout_data()
        if not any(data["plots"]):
            self.show_error("Önce grafiğe kanal ekleyin; toplu rapor bu düzeni kullanır.")
            return
        folder = QFileDialog.getExistingDirectory(self, "Ölçüm klasörü")
        out = folder and QFileDialog.getExistingDirectory(self, "Rapor klasörü")
        if not out:
            return

        def done(result):
            count, errors = result
            summary = f"{count} rapor üretildi. Günlük: {Path(out) / 'rapor_gunlugu.txt'}"
            QMessageBox.information(self, "Toplu rapor", "\n".join([summary, *errors[:15]]))

        self._run("Toplu rapor", lambda: report.batch(folder, data, out, self.channel_map), done)

    def open_script(self):
        if not self.sources:
            self.show_error("Önce bir ölçüm dosyası açın.")
            return
        ScriptDialog(self).exec()

    def add_script_channels(self, added):
        messages = ""
        for index, name, x, y, unit in added:
            try:
                channel = core.add_channel(self.sources[index], name, x, y, unit)
            except ValueError as e:
                messages += f"{e}\n"
                continue
            self._add_item(self.tree.topLevelItem(index), index, channel)
            messages += f"Eklendi: {name}\n"
        return messages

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
        for action in self.menu_actions:
            action.setEnabled(not busy)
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
        self.originals.append({c.key: c for c in source.channels})
        source.channels = [self.channel_map.apply(c) for c in source.channels]
        self.sources.append(source)
        root = QTreeWidgetItem([source.path.name])
        root.setToolTip(0, str(source.path))
        for channel in source.channels:
            self._add_item(root, len(self.sources) - 1, channel)
        self.tree.addTopLevelItem(root)
        root.setExpanded(True)
        self._filter(self.search.text())

    def _add_item(self, root, index, channel):
        item = QTreeWidgetItem()
        self._show_channel(item, index, channel)
        item.setCheckState(0, Qt.Unchecked)
        root.addChild(item)
        return item

    def _show_channel(self, item, index, channel):
        item.setText(0, channel.label)
        item.setText(1, channel.unit)
        item.setToolTip(0, f"Dosyadaki ad: {channel.name}")
        item.setData(0, Qt.UserRole, (index, channel))

    def _items(self):
        for r in range(self.tree.topLevelItemCount()):
            root = self.tree.topLevelItem(r)
            for i in range(root.childCount()):
                yield root.child(i)

    def new_formula(self):
        if not self.sources or not self.tree.isEnabled():
            return
        index = self._current_index()
        dialog = FormulaDialog(self.sources[index], self)
        if dialog.exec() == QDialog.Accepted:
            self.add_formula(index, dialog.name.text(), dialog.text.text(), dialog.unit.text())

    def add_formula(self, index, name, text, unit):
        source = self.sources[index]

        def done(channel):
            item = self._add_item(self.tree.topLevelItem(index), index, channel)
            item.setCheckState(0, Qt.Checked)

        self._run(f"Hesaplanıyor: {name}", lambda: core.calculate(source, name, text, unit), done)

    def edit_mapping(self, field):
        item = self.tree.currentItem()
        if not item or not item.parent():
            return
        index, channel = item.data(0, Qt.UserRole)
        original = self.originals[index].get(channel.key)  # hesap kanalında yoktur
        if original is None:
            return
        if field == "unit" and original.unit:
            self.show_error("Bu kanalın birimi dosyadan geliyor. Dönüştürmek için hesapta hedef birim verin.")
            return
        label = "Standart ad (boş: kaldır)" if field == "alias" else "Birim (boş: kaldır)"
        current = self.channel_map.entries.get(channel.name, {}).get(field, "")
        value, ok = QInputDialog.getText(self, channel.name, label, text=current)
        if ok:
            self.set_mapping(channel.name, field, value)

    def set_mapping(self, name, field, value):
        try:
            if field == "unit":
                formula.parse_unit(value)
            self.channel_map.set(name, field, value)
        except (OSError, ValueError) as e:
            self.show_error(str(e))
            return
        changed = set()
        for item in self._items():
            index, channel = item.data(0, Qt.UserRole)
            original = self.originals[index].get(channel.key)
            if original is None or original.name != name:
                continue
            updated = self.channel_map.apply(original)
            channels = self.sources[index].channels
            channels[channels.index(channel)] = updated
            item.setCheckState(0, Qt.Unchecked)  # eski etiketli eğri kaldırılır
            self._show_channel(item, index, updated)
            changed.add(index)
        stale = [self.sources[i] for i in changed if field == "unit" and self.sources[i].formulas]
        if stale:
            self._recalculate(stale)

    def _recalculate(self, sources):
        for item in self._items():
            if item.data(0, Qt.UserRole)[1].key not in self.originals[item.data(0, Qt.UserRole)[0]]:
                item.setCheckState(0, Qt.Unchecked)

        def done(errors):
            for item in self._items():
                index, channel = item.data(0, Qt.UserRole)
                for updated in self.sources[index].channels:
                    if updated.key == channel.key:
                        self._show_channel(item, index, updated)
            if errors:
                self.show_error("\n".join(errors))

        self._run("Hesaplar yenileniyor", lambda: [e for s in sources for e in core.recalculate(s)], done)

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
        key = (index, channel.key)
        if item.checkState(0) != Qt.Checked:
            if entry := self.curves.pop(key, None):
                entry[0].removeItem(entry[1])
            return
        if key in self.curves:
            return
        source = self.sources[index]

        def done(xy):
            self._draw(index, channel, *xy)

        self._run(f"Okunuyor: {channel.name}", lambda: core.read(source, channel), done,
                  failed=lambda: item.setCheckState(0, Qt.Unchecked))

    def _draw(self, index, channel, x, y):
        key = (index, channel.key)
        if key in self.curves:
            return
        curve = self.plot.plot(name=report.label(self.sources[index], channel), pen=pg.intColor(self.color_index))
        self.color_index += 1
        # Ekran kadar min/max örnek çizilir, ani tepeler kaybolmaz.
        # shortcut: NaN içeren aralık grafikte boşluk olur, sorun olursa kendi seyreltmemizi yaz.
        curve.setDownsampling(auto=True, method="peak")
        curve.setClipToView(bool(np.all(np.diff(x) >= 0)))  # yalnız artan X'te geçerli
        curve.setData(x, y)
        self.curves[key] = (self.plot, curve)
        # autoRange() kırpılmış veriye bakar; zoom sonrası tüm veriyi göstermez.
        self.plot.enableAutoRange()

    def clear_plot(self):
        for item in self._items():
            item.setCheckState(0, Qt.Unchecked)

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
            core.calculate(source, "hesap", f"[{channel.name}]*q(2, \"m\")", "m")  # pint veri dosyaları
            x, y = core.read(source, channel)
            for suffix in ("pdf", "png", "svg"):
                report.render([[("a", x, y)]], Path(tmp) / f"r.{suffix}", [source])
            source.close()


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="olcum-analiz")
    parser.add_argument("--layout", help="toplu rapor için layout dosyası")
    parser.add_argument("--batch", help="ölçüm klasörü (arayüzsüz çalışır)")
    parser.add_argument("--out", help="rapor klasörü")
    parser.add_argument("--smoke", action="store_true")
    args, rest = parser.parse_known_args(argv)
    if args.batch and not (args.layout and args.out):
        parser.error("--batch için --layout ve --out gerekir")
    return args, rest


def main():
    args, rest = parse_args(sys.argv[1:])
    if args.batch:
        try:
            _, errors = report.batch(args.batch, layout.load(args.layout), args.out)
        except (OSError, ValueError) as e:
            # windowed exe'de konsol yok; neden dosyaya yazılır
            Path(args.out).mkdir(parents=True, exist_ok=True)
            (Path(args.out) / "rapor_gunlugu.txt").write_text(f"HATA: {e}\n", encoding="utf-8")
            return 2
        return 1 if errors else 0
    app = QApplication(sys.argv[:1] + rest)
    window = MainWindow()
    window.show()
    if args.smoke:
        smoke_test(window)
        app.processEvents()
        return 0
    return app.exec()
