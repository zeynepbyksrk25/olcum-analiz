import argparse
import json
import sys
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QInputDialog,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import __version__, core, formula, layout, report, script
from .dialogs import ChartDialog, CsvDialog, FormulaDialog, ScriptDialog, StatsDialog, chart_window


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
        self.right = set()  # sağ Y eksenindeki eğrilerin anahtarları
        self.cursor_x = None  # [A, B]; kapalıyken None
        self.cursor_lines = {}  # panel -> [A çizgisi, B çizgisi]
        self.charts = []
        self.autosave_path = None
        self._saved_session = None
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
            ("Sağ Y eksenine taşı / geri al", self.toggle_right_axis),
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
        right_side = QSplitter(Qt.Vertical)
        right_side.addWidget(self.panel_box)
        self.readout = QTreeWidget()
        self.readout.setHeaderLabels(["Kanal", "A", "B", "B − A"])
        self.readout.setColumnWidth(0, 320)
        self.readout.hide()
        right_side.addWidget(self.readout)
        right_side.setSizes([600, 150])
        split.addWidget(right_side)
        split.setSizes([350, 850])
        self.setCentralWidget(split)

        self.menu_actions = []
        self.open_action = self._menu("Dosya", [("Aç…", QKeySequence.Open, self.choose_files)])[0]
        self._menu("Dosya", [
            ("Layout aç…", None, self.choose_layout),
            ("Layout kaydet…", "Ctrl+S", self.save_layout),
            ("Rapor kaydet (PDF/PNG/SVG)…", "Ctrl+P", self.save_report),
            ("Toplu rapor…", None, self.choose_batch),
            ("Dışa aktar (CSV/Excel/Parquet)…", None, self.export_data),
        ])
        self._menu("Grafik", [
            ("Yeni panel", "Ctrl+T", self.add_panel),
            ("Etkin paneli kaldır", "Ctrl+W", self.remove_panel),
            ("Grafiği temizle", None, self.clear_plot),
            ("İmleçler A/B", "Ctrl+I", self.toggle_cursors),
            ("XY / histogram…", None, self.new_chart),
        ])
        self._menu("Hesap", [("Yeni hesap…", "Ctrl+H", self.new_formula), ("Python script…", "Ctrl+E", self.open_script),
                            ("İstatistik (görünen aralık)…", None, self.show_stats)])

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
        if self.cursor_x:
            self._add_cursor_lines(plot)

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
        self.cursor_lines.pop(gone, None)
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
        """Panel başına (kaynak, kanal, eğri, sağ_eksen)."""
        panels = [[] for _ in self.plots]
        for item in self._items():
            if entry := self.curves.get(self._key(item)):
                index, channel = item.data(0, Qt.UserRole)
                panels[self.plots.index(entry[0])].append((self.sources[index], channel, entry[1], self._key(item) in self.right))
        return panels

    def layout_data(self):
        return layout.build([[(s, c, r) for s, c, _, r in p] for p in self._panels()], self.sources)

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
                right = data.get("right", [])
                for channel, (x, y) in panel:
                    self._draw(index, channel, x, y, channel.label in (right[n] if n < len(right) else []))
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
        curves = [[(report.label(s, c), *curve.getOriginalDataset(), r) for s, c, curve, r in p] for p in panels]
        sources = list({id(s): s for p in panels for s, *_ in p}.values())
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
            self, "Ölçüm dosyası aç", "", "Ölçüm dosyaları (*.mf4 *.mdf *.dat *.csv *.txt *.xlsx *.parquet);;Tüm dosyalar (*)"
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
            except Exception as e:  # bozuk Excel çok çeşitli hata verir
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
            self._remove_curve(key)
            return
        if key in self.curves:
            return
        source = self.sources[index]

        def done(xy):
            self._draw(index, channel, *xy)

        self._run(f"Okunuyor: {channel.name}", lambda: core.read(source, channel), done,
                  failed=lambda: item.setCheckState(0, Qt.Unchecked))

    def _draw(self, index, channel, x, y, right=False):
        key = (index, channel.key)
        if key in self.curves:
            return
        name, pen = report.label(self.sources[index], channel), pg.intColor(self.color_index)
        self.color_index += 1
        self.curves[key] = (self.plot, self._place(self.plot, name, pen, x, y, right))
        if right:
            self.right.add(key)
        self._refresh_cursors()

    @staticmethod
    def _right_axis(plot):
        if not hasattr(plot, "right_view"):
            item = plot.plotItem
            view = pg.ViewBox()
            item.showAxis("right")
            item.scene().addItem(view)
            item.getAxis("right").linkToView(view)
            view.setXLink(item.vb)

            def sync():
                view.setGeometry(item.vb.sceneBoundingRect())
                view.linkedViewChanged(item.vb, view.XAxis)

            item.vb.sigResized.connect(sync)
            sync()
            plot.right_view = view
        return plot.right_view

    def _place(self, plot, name, pen, x, y, right):
        """Eğriyi önce eksene ekler, sonra veriyi verir (pyqtgraph sırası önemli)."""
        curve = pg.PlotDataItem(name=name, pen=pen)
        if right:
            view = self._right_axis(plot)
            view.addItem(curve)
            plot.plotItem.legend.addItem(curve, name)
        else:
            view = plot.plotItem.vb
            plot.addItem(curve)
        # Ekran kadar min/max örnek çizilir, ani tepeler kaybolmaz.
        # shortcut: NaN içeren aralık grafikte boşluk olur, sorun olursa kendi seyreltmemizi yaz.
        curve.setDownsampling(auto=True, method="peak")
        curve.setClipToView(bool(np.all(np.diff(x) >= 0)))  # yalnız artan X'te geçerli
        curve.setData(x, y)
        # autoRange() kırpılmış veriye bakar; zoom sonrası tüm veriyi göstermez.
        view.enableAutoRange()
        plot.enableAutoRange(x=True)
        return curve

    def _unplace(self, plot, curve, right):
        if right:
            plot.right_view.removeItem(curve)
            plot.plotItem.legend.removeItem(curve)
        else:
            plot.removeItem(curve)

    def _remove_curve(self, key):
        if entry := self.curves.pop(key, None):
            self._unplace(*entry, key in self.right)
            self.right.discard(key)
            self._refresh_cursors()

    def toggle_right_axis(self):
        item = self.tree.currentItem()
        if not item or not item.parent() or self._key(item) not in self.curves:
            self.show_error("Önce grafikteki bir kanalı seçin.")
            return
        key = self._key(item)
        plot, curve = self.curves[key]
        right = key in self.right
        name, pen, data = curve.name(), curve.opts["pen"], curve.getOriginalDataset()
        self._unplace(plot, curve, right)
        self.curves[key] = (plot, self._place(plot, name, pen, *data, not right))
        self.right ^= {key}
        self._refresh_cursors()

    # --- imleçler, istatistik, XY/histogram, dışa aktarma
    def toggle_cursors(self):
        if self.cursor_x:
            for plot, lines in self.cursor_lines.items():
                for line in lines:
                    plot.removeItem(line)
            self.cursor_x, self.cursor_lines = None, {}
            self.readout.hide()
            return
        low, high = self.plot.viewRange()[0]
        self.cursor_x = [low + (high - low) / 3, low + 2 * (high - low) / 3]
        for plot in self.plots:
            self._add_cursor_lines(plot)
        self.readout.show()
        self._refresh_cursors()

    def _add_cursor_lines(self, plot):
        lines = []
        for number, name in enumerate("AB"):
            line = pg.InfiniteLine(self.cursor_x[number], movable=True, label=name, pen=pg.mkPen("w", style=Qt.DashLine))
            line.sigPositionChanged.connect(lambda line, n=number: self.move_cursor(n, line.value()))
            plot.addItem(line, ignoreBounds=True)
            lines.append(line)
        self.cursor_lines[plot] = lines

    def move_cursor(self, number, value):
        self.cursor_x[number] = value
        for lines in self.cursor_lines.values():
            lines[number].blockSignals(True)
            lines[number].setValue(value)
            lines[number].blockSignals(False)
        self._refresh_cursors()

    def _refresh_cursors(self):
        if not self.cursor_x:
            return
        self.readout.clear()
        a, b = self.cursor_x
        self.readout.addTopLevelItem(QTreeWidgetItem(["X", f"{a:.6g}", f"{b:.6g}", f"{b - a:.6g}"]))
        for _, curve in self.curves.values():
            x, y = curve.getOriginalDataset()
            if curve.opts["clipToView"]:  # yalnız artan X'te ara değer anlamlı
                va, vb = np.interp([a, b], x, y, left=np.nan, right=np.nan)
                row = [f"{va:.6g}", f"{vb:.6g}", f"{vb - va:.6g}"]
            else:
                row = ["–", "–", "–"]
            self.readout.addTopLevelItem(QTreeWidgetItem([curve.name(), *row]))

    def show_stats(self):
        low, high = self.plot.viewRange()[0]
        rows = [(curve.name(), core.stats(*curve.getOriginalDataset(), low, high))
                for _, curve in self.curves.values()]
        if not rows:
            self.show_error("Önce grafiğe kanal ekleyin.")
            return
        StatsDialog(rows, low, high, self).exec()

    def new_chart(self):
        if not self.sources or not self.tree.isEnabled():
            self.show_error("Önce bir ölçüm dosyası açın.")
            return
        source = self.sources[self._current_index()]
        dialog = ChartDialog(source, self)
        if dialog.exec() == QDialog.Accepted:
            self.open_chart(source, dialog.kind.currentData(), dialog.x.currentData(), dialog.y.currentData())

    def open_chart(self, source, kind, x_channel, y_channel):
        def load():
            base, x = core.read(source, x_channel)
            if kind == "histogram":
                return x, None
            other, y = core.read(source, y_channel)
            return x, formula.align(base, other, y, y_channel.label)

        def done(data):
            try:
                window = chart_window(self, kind, report.label(source, x_channel), data[0],
                                      report.label(source, y_channel), data[1])
            except ValueError as e:
                self.show_error(str(e))
                return
            self.charts.append(window)

        self._run("Grafik hazırlanıyor", load, done)

    def export_data(self, path=None):
        if not self.sources:
            self.show_error("Önce bir ölçüm dosyası açın.")
            return
        index = self._current_index()
        source = self.sources[index]
        channels = [item.data(0, Qt.UserRole)[1] for item in self._items()
                    if self._key(item) in self.curves and item.data(0, Qt.UserRole)[0] == index]
        path = path or QFileDialog.getSaveFileName(
            self, "Dışa aktar", "veri.csv", "CSV (*.csv);;Excel (*.xlsx);;Parquet (*.parquet)")[0]
        if not path:
            return
        self._run("Dışa aktarılıyor", lambda: core.export(source, channels, path),
                  lambda _: self.statusBar().showMessage(f"Kaydedildi: {path}"))

    # --- otomatik kayıt: temiz kapanışta silinir, dosya kalmışsa uygulama çökmüştür
    # shortcut: aynı anda iki pencere tek dosyayı paylaşır, gerekirse pencere başına dosya yap.
    def session_data(self):
        sources = []
        for source in self.sources:
            table = isinstance(source, core.CsvSource)
            sources.append({
                "path": str(source.path),
                "csv": asdict(source.options) if table else None,
                "x_name": source.x_name if table else None,
                "formulas": [[n, t, u] for n, (t, u) in source.formulas.items()],
            })
        order = {id(s): i for i, s in enumerate(self.sources)}
        plots = [[[order[id(s)], c.label, r] for s, c, _, r in p] for p in self._panels()]
        return {"sources": sources, "plots": plots}

    def autosave(self):
        if not self.autosave_path or not self.sources or not self.tree.isEnabled():
            return
        data = self.session_data()
        if data == self._saved_session:
            return
        try:
            self.autosave_path.parent.mkdir(parents=True, exist_ok=True)
            layout.save(data, self.autosave_path)
            self._saved_session = data
        except OSError as e:
            self.statusBar().showMessage(f"Otomatik kayıt yapılamadı: {e}")

    def restore_session(self, data):
        def load():
            opened, errors = [], []
            for entry in data["sources"]:
                try:
                    if entry["csv"] is None:
                        source = core.MdfSource(entry["path"])
                    else:
                        source = core.CsvSource(entry["path"], core.CsvOptions(**entry["csv"]), entry["x_name"])
                except Exception as e:  # bir dosya açılamasa da diğerleri geri gelir
                    errors.append(f"{entry['path']}: {e}")
                    source = None
                opened.append(source)
            return opened, errors

        def done(result):
            opened, errors = result
            indexes = {}
            for number, source in enumerate(opened):
                if source is None:
                    continue
                self.add_source(source)
                indexes[number] = len(self.sources) - 1
                root = self.tree.topLevelItem(indexes[number])
                for name, text, unit in data["sources"][number]["formulas"]:
                    try:
                        channel = core.calculate(source, name, text, unit)
                    except ValueError as e:
                        errors.append(f"{name}: {e}")
                        continue
                    self._add_item(root, indexes[number], channel)
            for n, panel in enumerate(data["plots"]):
                if n:
                    self.add_panel()
                for number, label, right in panel:
                    if number not in indexes:
                        continue
                    index = indexes[number]
                    source, root = self.sources[index], self.tree.topLevelItem(index)
                    try:
                        channel = core.find_channel(source, label)
                        self._draw(index, channel, *core.read(source, channel), right)
                    except ValueError as e:
                        errors.append(str(e))
                        continue
                    for i in range(root.childCount()):
                        if root.child(i).data(0, Qt.UserRole)[1].key == channel.key:
                            self._check_silently(root.child(i))
            if errors:
                self.show_error("Oturum eksik geri yüklendi:\n" + "\n".join(errors))

        self._run("Oturum geri yükleniyor", load, done)


    def clear_plot(self):
        for item in self._items():
            item.setCheckState(0, Qt.Unchecked)

    def closeEvent(self, event):
        if self.worker:
            self.worker.wait()
        for source in self.sources:
            source.close()
        if self.autosave_path:
            self.autosave_path.unlink(missing_ok=True)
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
            core.export(source, [channel], Path(tmp) / "e.xlsx")
            assert core.CsvSource(Path(tmp) / "e.xlsx", core.CsvOptions(unit_row=True)).channels
            formula.evaluate("lowpass([a], 0.1)", {"a": (np.arange(64.0), np.zeros(64), "", "s")})
            for suffix in ("pdf", "png", "svg"):
                report.render([[("a", x, y)]], Path(tmp) / f"r.{suffix}", [source])
            source.close()


def start_autosave(window):
    path = window.channel_map.path.with_name("oturum.json")
    if path.exists():
        answer = QMessageBox.question(
            window, "Kurtarma", "Uygulama düzgün kapanmamış. Önceki oturum geri yüklensin mi?")
        if answer == QMessageBox.Yes:
            try:
                window.restore_session(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, KeyError, TypeError) as e:
                window.show_error(f"Oturum okunamadı: {e}")
    window.autosave_path = path
    timer = QTimer(window)
    timer.timeout.connect(window.autosave)
    timer.start(10_000)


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
    if not args.smoke:
        start_autosave(window)
    if args.smoke:
        smoke_test(window)
        app.processEvents()
        return 0
    return app.exec()
