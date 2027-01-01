import argparse
import json
import sys
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QByteArray, QLibraryInfo, Qt, QThread, QTimer, QTranslator, Signal
from PySide6.QtGui import QAction, QColor, QKeySequence, QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDockWidget,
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

from . import __version__, core, formula, i18n, layout, report, script, tools
from .i18n import tr
from .dialogs import (
    ChartDialog,
    CsvDialog,
    CurveStyleDialog,
    FormulaDialog,
    PanelDialog,
    ScriptDialog,
    StatsDialog,
    chart_window,
    table_window,
    value_window,
)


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


class SharedXViewBox(pg.ViewBox):
    """Bağlı panellerde X aralığını aynen kopyalar. pyqtgraph'ın piksel hizalaması
    yan yana veya taşınmış panellerde her birine farklı aralık veriyordu."""

    def linkedViewChanged(self, view, axis):
        if axis != self.XAxis:
            super().linkedViewChanged(view, axis)
        elif view is not None and not self.linksBlocked:
            view.blockLink(True)
            try:
                self.enableAutoRange(self.XAxis, False)
                self.setXRange(*view.viewRange()[0], padding=0)
            finally:
                view.blockLink(False)


class Panel(pg.PlotWidget):
    """Grafik paneli; kanal listesinden sürüklenen kanalları kabul eder."""

    def __init__(self, window):
        super().__init__(viewBox=SharedXViewBox())
        self.main = window
        self.getAxis("left").setWidth(60)  # alt alta panellerde eksenler hizalı kalsın
        self.addLegend()
        self.showGrid(x=True, y=True, alpha=0.3)
        self.setAcceptDrops(True)

    def dragEnterEvent(self, event):
        if event.source() is self.main.tree:
            event.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, event):
        if event.source() is self.main.tree:
            event.setDropAction(Qt.CopyAction)  # ağaçtaki öğe taşınmasın
            event.accept()
            self.main.drop_channels(self, self.main.tree.selectedItems())


class PanelDock(QDockWidget):
    """Panelin taşınabilir çerçevesi: başlığından sürükle, kenarından boyutlandır, üst üste bırakınca sekme olur."""

    def __init__(self, window, plot):
        super().__init__()
        self.main, self.plot = window, plot
        self.setWidget(plot)
        self.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetClosable)
        self.dockLocationChanged.connect(lambda _: QTimer.singleShot(0, window._record))

    def closeEvent(self, event):
        event.ignore()
        QTimer.singleShot(0, lambda: self.main.remove_panel(self.plot))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(tr("Ölçüm Analiz {v}", v=__version__))
        self.resize(1200, 750)
        self.curves = {}  # (kaynak, kanal anahtarı) -> (panel, eğri)
        self.script_text = tr(script.HELP)
        self.right = set()  # sağ Y eksenindeki eğrilerin anahtarları
        self.styles = {}  # anahtar -> kullanıcının seçtiği [renk, çizgi, kalınlık]
        self.cursor_x = None  # [A, B]; kapalıyken None
        self.cursor_lines = {}  # panel -> [A çizgisi, B çizgisi]
        self.charts = []
        self.autosave_path = None
        self._saved_session = None
        self.sources = []
        self.originals = []  # kaynak başına: anahtar -> dosyadaki hâliyle kanal
        self.worker = None
        self.color_index = 0
        self.docks = {}  # panel -> dock
        self.undo_stack, self.redo_stack = [], []
        self._current = None  # geçmişteki şimdiki görünüm
        self._held = 0  # >0 iken ara adımlar geçmişe yazılmaz
        self.channel_map = core.ChannelMap()
        self.template = {}  # rapor şablonu
        self.watcher = None  # izlenen klasör
        self.linked = False  # bağlı seçim
        self.selected = None  # seçili x
        self.markers = {}  # panel -> seçim çizgisi

        self.search = QLineEdit(placeholderText=tr("Kanal ara (ad veya birim)"))
        self.search.textChanged.connect(self._filter)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels([tr("Kanal"), tr("Birim")])
        self.tree.setColumnWidth(0, 230)
        self.tree.itemChanged.connect(self._toggle)
        self.tree.setContextMenuPolicy(Qt.ActionsContextMenu)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tree.setDragDropMode(QAbstractItemView.DragOnly)
        for text, slot in (
            (tr("Yeni hesap…"), self.new_formula),
            (tr("Standart ad ver…"), lambda: self.edit_mapping("alias")),
            (tr("Eksik birimi tanımla…"), lambda: self.edit_mapping("unit")),
            (tr("Sağ Y eksenine taşı / geri al"), self.toggle_right_axis),
            (tr("Eğri stili…"), self.edit_style),
            (tr("İnterpolasyon yöntemi…"), self.edit_interp),
        ):
            self.tree.addAction(QAction(text, self.tree, triggered=slot))

        left = QWidget()
        layout = QVBoxLayout(left)
        layout.addWidget(self.search)
        layout.addWidget(self.tree)

        self.plots = []
        self.plot = None  # etkin panel
        self.panel_area = QMainWindow()  # iç pencere: dock'lar sürükle-bırak yerleşimi sağlar
        self.panel_area.setWindowFlags(Qt.Widget)
        self.panel_area.setDockNestingEnabled(True)

        split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        right_side = QSplitter(Qt.Vertical)
        right_side.addWidget(self.panel_area)
        self.readout = QTreeWidget()
        self.readout.setHeaderLabels([tr("Kanal"), "A", "B", "B − A"])
        self.readout.setColumnWidth(0, 320)
        self.readout.hide()
        right_side.addWidget(self.readout)
        right_side.setSizes([600, 150])
        split.addWidget(right_side)
        split.setSizes([350, 850])
        self.setCentralWidget(split)

        self.menu_actions = []
        self.add_panel()
        self._current = self._snapshot()
        self.open_action = self._menu(tr("Dosya"), [(tr("Aç…"), QKeySequence.Open, self.choose_files)])[0]
        self._menu(tr("Dosya"), [
            (tr("Layout aç…"), None, self.choose_layout),
            (tr("Layout kaydet…"), "Ctrl+S", self.save_layout),
            (tr("Rapor kaydet (PDF/PNG/SVG)…"), "Ctrl+P", self.save_report),
            (tr("Toplu rapor…"), None, self.choose_batch),
            (tr("Dışa aktar (CSV/Excel/Parquet)…"), None, self.export_data),
            (tr("Rapor şablonu…"), None, lambda: tools.choose_template(self)),
            (tr("Rapor şablonunu kaldır"), None, lambda: setattr(self, "template", {})),
            (tr("Ölçüm kataloğu…"), "Ctrl+K", lambda: tools.open_catalog(self)),
            (tr("Klasör izle / durdur…"), None, lambda: tools.watch_folder(self)),
            (tr("Ortak kütüphane…"), "Ctrl+B", lambda: tools.open_library(self)),
        ])
        self._menu(tr("Düzen"), [
            (tr("Geri al"), QKeySequence.Undo, self.undo),
            (tr("Yinele"), QKeySequence.Redo, self.redo),
            (tr("Kanal ara"), QKeySequence.Find, self.search.setFocus),
        ])
        self._menu(tr("Grafik"), [
            (tr("Yeni panel"), "Ctrl+T", self.add_panel),
            (tr("Etkin paneli kaldır"), "Ctrl+W", self.remove_panel),
            (tr("Grafiği temizle"), None, self.clear_plot),
            (tr("İmleçler A/B"), "Ctrl+I", self.toggle_cursors),
            (tr("XY / bar / tablo / değer…"), None, self.new_chart),
            (tr("Panel ayarları…"), None, self.edit_panel),
            (tr("Sonraki panel"), "Ctrl+Tab", self.next_panel),
            (tr("Harita (contour / 3D)…"), None, lambda: tools.surface_map(self)),
            (tr("Bağlı seçim aç / kapat"), "Ctrl+L", self.toggle_linked),
            (tr("Açık tema"), None, lambda: self.choose_theme("light")),
            (tr("Koyu tema"), None, lambda: self.choose_theme("dark")),
        ])
        self._menu(tr("Hesap"), [(tr("Yeni hesap…"), "Ctrl+H", self.new_formula), (tr("Python script…"), "Ctrl+E", self.open_script),
                            (tr("İstatistik (görünen aralık)…"), None, self.show_stats),
                            (tr("FFT…"), None, lambda: tools.frequency(self, "fft")),
                            (tr("Spektrogram…"), None, lambda: tools.frequency(self, "spectrogram")),
                            (tr("Order analizi…"), None, lambda: tools.frequency(self, "order")),
                            (tr("Eğri uydurma…"), None, lambda: tools.curve_fit(self)),
                            (tr("Kalite kontrol…"), None, lambda: tools.quality(self)),
                            (tr("Yanma analizi…"), None, lambda: tools.combustion_analysis(self))])

        language = self.menuBar().addMenu("Dil / Language")
        for code, name in i18n.LANGUAGES.items():
            action = QAction(name, self, checkable=True, checked=code == i18n.language)
            action.triggered.connect(lambda _=False, code=code: self.choose_language(code))
            language.addAction(action)

    def choose_language(self, code):
        try:
            i18n.save(code)
        except OSError as e:
            self.show_error(str(e))
            return
        QMessageBox.information(self, tr("Dil"), tr("Dil değişikliği uygulamayı yeniden açınca geçerli olur."))

    def choose_theme(self, theme):
        try:
            i18n.set_setting("theme", theme)
        except OSError as e:
            self.show_error(str(e))
            return
        QMessageBox.information(self, tr("Tema"), tr("Tema değişikliği uygulamayı yeniden açınca geçerli olur."))

    def next_panel(self):
        self.activate(self.plots[(self.plots.index(self.plot) + 1) % len(self.plots)])
        self.plot.setFocus()

    # --- bağlı seçim: bir grafikte seçilen an diğerlerinde işaretlenir
    def toggle_linked(self):
        self.linked = not self.linked
        if not self.linked:
            self.selected = None
            self._show_selection()
        self.statusBar().showMessage(tr("Bağlı seçim açık: grafikte bir noktaya tıklayın.") if self.linked
                                     else tr("Bağlı seçim kapalı."))

    def select(self, value):
        if self.linked:
            self.selected = float(value)
            self._show_selection()
            self.statusBar().showMessage(f"X = {self.selected:.6g}")

    def _show_selection(self):
        for plot, line in list(self.markers.items()):
            plot.removeItem(line)
        self.markers = {}
        if self.selected is not None:
            for plot in self.plots:
                self.markers[plot] = line = pg.InfiniteLine(self.selected, angle=90, pen=pg.mkPen("m", width=2))
                plot.addItem(line, ignoreBounds=True)
        for chart in self.charts:
            if not hasattr(chart, "times"):
                continue
            if self.selected is None or not chart.times.size:
                chart.marker.setData([], [])
            else:
                i = int(np.nanargmin(np.abs(chart.times - self.selected)))
                chart.marker.setData([chart.points[0][i]], [chart.points[1][i]])

    def _link_chart(self, chart, times, x, y):
        """XY penceresindeki noktaları zamanla eşler."""
        keep = np.isfinite(x) & np.isfinite(y)
        chart.times, chart.points = times[keep], (x[keep], y[keep])
        chart.marker = pg.ScatterPlotItem(size=16, pen=pg.mkPen("m", width=3), brush=None)
        chart.plot.addItem(chart.marker, ignoreBounds=True)

        def clicked(event):
            if not self.linked or not chart.times.size:
                return
            view = chart.plot.plotItem.vb
            at = view.mapSceneToView(event.scenePos())
            width, height = (high - low for low, high in view.viewRange())
            px, py = chart.points
            self.select(chart.times[np.argmin(((px - at.x()) / width) ** 2 + ((py - at.y()) / height) ** 2)])

        chart.plot.scene().sigMouseClicked.connect(clicked)

    def _clicked(self, plot, event):
        self.activate(plot)
        view = plot.plotItem.vb
        if self.linked and view.sceneBoundingRect().contains(event.scenePos()):
            self.select(view.mapSceneToView(event.scenePos()).x())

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
        with self._holding():
            plot = Panel(self)
            plot.settings, plot.extras = {}, []
            plot.scene().sigMouseClicked.connect(lambda event, p=plot: self._clicked(p, event))
            dock = self.docks[plot] = PanelDock(self, plot)
            self.plots.append(plot)
            self._name_docks()
            if len(self.plots) == 1:
                self.panel_area.addDockWidget(Qt.TopDockWidgetArea, dock)
            else:
                self.panel_area.splitDockWidget(self.docks[self.plots[-2]], dock, Qt.Vertical)
            dock.show()
            self.activate(plot)
            self._relink()
            if self.cursor_x:
                self._add_cursor_lines(plot)
            if self.selected is not None:
                self._show_selection()

    def _relink(self):
        """X ekseni, eğrisi olan ilk panele bağlanır; boş bir panel diğerlerini sürüklemez."""
        used = [plot for plot, _ in self.curves.values()]
        master = next((p for p in self.plots if p in used), self.plots[0])
        master.setXLink(None)
        for plot in self.plots:
            if plot is not master:
                plot.setXLink(master)

    def _name_docks(self):
        for n, plot in enumerate(self.plots):
            self.docks[plot].setObjectName(f"panel{n}")  # saveState/restoreState bu adla eşler
            mark = "● " if plot is self.plot and len(self.plots) > 1 else ""
            self.docks[plot].setWindowTitle(mark + tr("Panel {n}", n=n + 1))

    def activate(self, plot):
        self.plot = plot
        self._name_docks()

    def remove_panel(self, plot=None):
        gone = plot or self.plot
        if gone not in self.docks:
            return
        if len(self.plots) == 1:
            self.clear_plot()
            return
        with self._holding():
            for item in self._items():
                entry = self.curves.get(self._key(item))
                if entry and entry[0] is gone:
                    item.setCheckState(0, Qt.Unchecked)
            self.plots.remove(gone)
            self.cursor_lines.pop(gone, None)
            self.markers.pop(gone, None)
            self._relink()
            dock = self.docks.pop(gone)
            self.panel_area.removeDockWidget(dock)
            dock.deleteLater()
            self.activate(self.plots[-1] if self.plot is gone else self.plot)

    def _sort_panels(self):
        """Panel sırasını ekrandaki konuma (yukarıdan aşağı, soldan sağa) göre günceller."""
        self.plots.sort(key=lambda p: (self.docks[p].y(), self.docks[p].x()))
        self._name_docks()

    def dock_state(self):
        return bytes(self.panel_area.saveState().toBase64()).decode("ascii")

    def restore_docks(self, state):
        if state:
            self.panel_area.restoreState(QByteArray.fromBase64(state.encode("ascii")))

    def drop_channels(self, plot, items):
        """Sürüklenen kanalları bu panele çizer; başka paneldeyse taşır."""
        wanted = [i for i in items if i.data(0, Qt.UserRole) is not None and (e := self.curves.get(self._key(i)), not e or e[0] is not plot)[1]]
        if not wanted or not self.tree.isEnabled():
            return
        jobs = [(item, *item.data(0, Qt.UserRole)) for item in wanted]

        def load():
            return [core.read(self.sources[index], channel) for _, index, channel in jobs]

        def done(results):
            with self._holding():
                self.activate(plot)
                for (item, index, channel), (x, y) in zip(jobs, results):
                    self._remove_curve((index, channel.key))
                    self._draw(index, channel, x, y)
                    self._check_silently(item)

        self._run(tr("Okunuyor: {name}", name=", ".join(c.label for _, _, c in jobs)), load, done)

    # --- geri al / yinele: panellerin ve çizili kanalların anlık görüntüleri
    # shortcut: formül, eşleme ve yakınlaştırma geri alınmaz; gerekirse komut tabanlı geçmişe geç.
    def _snapshot(self):
        panels = [
            [(key, key in self.right, curve.opts["pen"], self.styles.get(key))
             for key, (plot, curve) in self.curves.items() if plot is p]
            for p in self.plots
        ]
        places = [(self.docks[p].y(), self.docks[p].x()) for p in self.plots]
        order = tuple(sorted(range(len(places)), key=places.__getitem__))
        settings = [dict(p.settings) for p in self.plots]
        signature = (tuple(tuple(sorted((str(k), r, str(st)) for k, r, _, st in panel)) for panel in panels),
                     order, json.dumps(settings, sort_keys=True))
        return signature, panels, self.dock_state(), settings

    @contextmanager
    def _holding(self):
        """İçindeki değişiklikler tek bir geri alma adımı olur."""
        self._held += 1
        try:
            yield
        finally:
            self._held -= 1
            self._record()

    def _record(self):
        if self._held or self._current is None:
            return
        snapshot = self._snapshot()
        if snapshot[0] != self._current[0]:
            self.undo_stack = [*self.undo_stack, self._current][-50:]
            self.redo_stack.clear()
        self._current = snapshot

    def _reset_history(self):
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._current = self._snapshot()

    def undo(self):
        self._step(self.undo_stack, self.redo_stack)

    def redo(self):
        self._step(self.redo_stack, self.undo_stack)

    def _step(self, source_stack, target_stack):
        if not source_stack or not self.tree.isEnabled():
            return
        _, panels, state, settings = snapshot = source_stack[-1]
        items = {self._key(item): item for item in self._items()}
        keys = [key for panel in panels for key, *_ in panel if key in items]

        def load():
            return {k: core.read(self.sources[k[0]], items[k].data(0, Qt.UserRole)[1]) for k in keys}

        def done(data):
            source_stack.pop()
            target_stack.append(self._current)
            self._held += 1
            try:
                for key in list(self.curves):
                    self._remove_curve(key)
                while len(self.plots) > len(panels):
                    self.remove_panel(self.plots[-1])
                while len(self.plots) < len(panels):
                    self.add_panel()
                self.tree.blockSignals(True)
                for item in items.values():
                    item.setCheckState(0, Qt.Unchecked)
                self.tree.blockSignals(False)
                for plot, panel in zip(self.plots, panels):
                    self.plot = plot
                    for key, right, pen, style in panel:
                        if key in data:
                            self._set_style(key, style)
                            self._draw(key[0], items[key].data(0, Qt.UserRole)[1], *data[key], right, pen)
                            self._check_silently(items[key])
                self.restore_docks(state)
                self._set_panels(settings)
                self.activate(self.plots[-1])
            finally:
                self._held -= 1
            self._current = snapshot

        self._run(tr("Geri alınıyor"), load, done)

    @staticmethod
    def _key(item):
        index, channel = item.data(0, Qt.UserRole)
        return index, channel.key

    # --- layout, rapor, toplu işlem, script
    def _panels(self):
        """Panel başına (kaynak, kanal, eğri, sağ_eksen)."""
        self._sort_panels()
        panels = [[] for _ in self.plots]
        for item in self._items():
            if entry := self.curves.get(self._key(item)):
                index, channel = item.data(0, Qt.UserRole)
                panels[self.plots.index(entry[0])].append(
                    (self.sources[index], channel, entry[1], self._key(item) in self.right, self.styles.get(self._key(item))))
        return panels

    def layout_data(self):
        data = layout.build([[(s, c, r, st) for s, c, _, r, st in p] for p in self._panels()], self.sources)
        data["dock"] = self.dock_state()
        data["panels"] = [plot.settings for plot in self.plots]
        if self.template:
            data["template"] = self.template
        return data

    def save_layout(self, path=None):
        path = path or QFileDialog.getSaveFileName(self, tr("Layout kaydet"), "", "Layout (*.layout.json)")[0]
        if path:
            try:
                layout.save(self.layout_data(), path)
            except OSError as e:
                self.show_error(str(e))

    def choose_layout(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Layout aç"), "", "Layout (*.json)")
        if path:
            self.apply_layout(path)

    def _current_index(self):
        current = self.tree.currentItem()
        root = current or self.tree.topLevelItem(0)
        while root and root.parent():
            root = root.parent()
        return self.tree.indexOfTopLevelItem(root)

    def apply_layout(self, path):
        """Layout'u seçili dosyaya uygular; grafik yeniden kurulur."""
        if not self.sources:
            self.show_error(tr("Önce bir ölçüm dosyası açın."))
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
            self.template = data.get("template", self.template)
            for channel in new:
                self._add_item(root, index, channel)
            with self._holding():
                self.clear_plot()
                while len(self.plots) > 1:
                    self.remove_panel()
                items = {self._key(i)[1]: i for i in self._items() if self._key(i)[0] == index}
                for n, panel in enumerate(panels):
                    if n:
                        self.add_panel()
                    right = data.get("right", [])
                    styles = data.get("styles", [])
                    for channel, (x, y) in panel:
                        style = (styles[n] if n < len(styles) else {}).get(channel.label)
                        self._set_style((index, channel.key), style)
                        self._draw(index, channel, x, y, channel.label in (right[n] if n < len(right) else []))
                        self._check_silently(items[channel.key])
                self.restore_docks(data.get("dock"))
                self._set_panels(data.get("panels", []))
            if errors:
                header = tr("Layout eksik uygulandı. Eksik kanala sağ tıklayıp standart ad verebilirsiniz:")
                self.show_error("\n".join([header, *errors]))

        self._run(tr("Layout uygulanıyor"), load, done)

    def _check_silently(self, item):
        self.tree.blockSignals(True)
        item.setCheckState(0, Qt.Checked)
        self.tree.blockSignals(False)
        self.tree.viewport().update()

    def save_report(self, path=None):
        path = path or QFileDialog.getSaveFileName(
            self, tr("Rapor kaydet"), tr("rapor.pdf"),
            "PDF (*.pdf);;PNG (*.png);;SVG (*.svg);;PowerPoint (*.pptx);;Word (*.docx);;Excel (*.xlsx)")[0]
        if not path:
            return
        panels = self._panels()
        curves = [[(report.label(s, c), *curve.getOriginalDataset(), r, st) for s, c, curve, r, st in p] for p in panels]
        settings = [plot.settings for plot in self.plots]
        sources = list({id(s): s for p in panels for s, *_ in p}.values())
        template = self.template
        self._run(tr("Rapor yazılıyor"), lambda: report.render(curves, path, sources, settings, template),
                  lambda _: self.statusBar().showMessage(tr("Rapor kaydedildi: {path}", path=path)))

    def choose_batch(self):
        data = self.layout_data()
        if not any(data["plots"]):
            self.show_error(tr("Önce grafiğe kanal ekleyin; toplu rapor bu düzeni kullanır."))
            return
        folder = QFileDialog.getExistingDirectory(self, tr("Ölçüm klasörü"))
        out = folder and QFileDialog.getExistingDirectory(self, tr("Rapor klasörü"))
        if not out:
            return
        options = tools.form(self, tr("Toplu rapor"), [
            ("kind", tr("Çıktı biçimi"), [(k[1:].upper(), k) for k in (".pdf", ".png", *report.OFFICE)]),
            ("jobs", tr("Paralel iş sayısı"), [(str(n), n) for n in dict.fromkeys((report.default_jobs(), 1, 2, 4, 8))]),
        ])
        if not options:
            return

        def done(result):
            count, errors = result
            summary = tr("{count} rapor üretildi. Günlük: {log}", count=count, log=Path(out) / "rapor_gunlugu.txt")
            QMessageBox.information(self, tr("Toplu rapor"), "\n".join([summary, *errors[:15]]))

        self._run(tr("Toplu rapor"), lambda: report.batch(folder, data, out, self.channel_map, **options), done)

    def open_script(self):
        if not self.sources:
            self.show_error(tr("Önce bir ölçüm dosyası açın."))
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
            messages += tr("Eklendi: {name}", name=name) + "\n"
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
        QMessageBox.warning(self, tr("Hata"), message)

    def choose_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, tr("Ölçüm dosyası aç"), "",
            tr("Ölçüm dosyaları ({patterns});;Tüm dosyalar (*)", patterns=" ".join(f"*{s}" for s in sorted(core.suffixes())))
        )
        self.open_files(paths)

    def open_files(self, paths):
        # Önce tüm pencereler sorulur, sonra dosyalar sırayla okunur.
        jobs = []
        for path in paths:
            if not core.is_table(path):
                jobs.append((path, lambda p=path: core.open_file(p)))
                continue
            try:
                dialog = CsvDialog(path, self)
            except Exception as e:  # bozuk Excel çok çeşitli hata verir
                self.show_error(f"{path}\n{e}")
                continue
            if dialog.exec() == QDialog.Accepted:
                options, x_name = dialog.options(), dialog.x_axis.currentData()
                jobs.append((path, lambda p=path, o=options, x=x_name: core.CsvSource(p, o, x)))
        if core.PLUGIN_ERRORS:
            self.show_error("\n".join([tr("Yüklenemeyen eklentiler:"), *core.PLUGIN_ERRORS]))
        self._open_next(jobs)

    def _open_next(self, jobs):
        if not jobs:
            return
        (path, load), rest = jobs[0], jobs[1:]

        def done(source):
            self.add_source(source)
            self._open_next(rest)

        self._run(tr("Okunuyor: {name}", name=path), load, done, failed=lambda: self._open_next(rest))

    def add_source(self, source):
        self.originals.append({c.key: c for c in source.channels})
        source.channels = [self.channel_map.apply(c) for c in source.channels]
        self.sources.append(source)
        root = QTreeWidgetItem([source.path.name])
        root.setToolTip(0, str(source.path))
        self.tree.addTopLevelItem(root)
        groups = {}
        if len({c.group for c in source.channels}) > 1:
            for name in dict.fromkeys(c.group for c in source.channels if c.group):
                groups[name] = QTreeWidgetItem([name])
                root.addChild(groups[name])
        for channel in source.channels:
            self._add_item(groups.get(channel.group, root), len(self.sources) - 1, channel)
        root.setExpanded(True)
        for node in groups.values():
            node.setExpanded(True)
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
        tooltip = tr("Dosyadaki ad: {name}", name=channel.name)
        item.setToolTip(0, f"{tooltip}\n{channel.description}" if channel.description else tooltip)
        item.setData(0, Qt.UserRole, (index, channel))

    def _items(self):
        """Kanal öğeleri (dosya ve grup düğümleri hariç)."""
        stack = [self.tree.topLevelItem(r) for r in reversed(range(self.tree.topLevelItemCount()))]
        while stack:
            node = stack.pop()
            if node.data(0, Qt.UserRole) is not None:
                yield node
            stack.extend(node.child(i) for i in reversed(range(node.childCount())))

    def _item(self, index, key):
        return next(item for item in self._items() if self._key(item) == (index, key))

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

        self._run(tr("Hesaplanıyor: {name}", name=name), lambda: core.calculate(source, name, text, unit), done)

    def edit_mapping(self, field):
        item = self.tree.currentItem()
        if not item or item.data(0, Qt.UserRole) is None:
            return
        index, channel = item.data(0, Qt.UserRole)
        original = self.originals[index].get(channel.key)  # hesap kanalında yoktur
        if original is None:
            return
        if field == "unit" and original.unit:
            self.show_error(tr("Bu kanalın birimi dosyadan geliyor. Dönüştürmek için hesapta hedef birim verin."))
            return
        label = tr("Standart ad (boş: kaldır)") if field == "alias" else tr("Birim (boş: kaldır)")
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
            if field != "interp":
                item.setCheckState(0, Qt.Unchecked)  # eski etiketli eğri kaldırılır
            self._show_channel(item, index, updated)
            changed.add(index)
        stale = [self.sources[i] for i in changed if field in ("unit", "interp") and self.sources[i].formulas]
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

        self._run(tr("Hesaplar yenileniyor"), lambda: [e for s in sources for e in core.recalculate(s)], done)

    def _filter(self, text):
        """Ad, birim, grup ve açıklamada arar; boş kalan grup gizlenir."""
        text = text.casefold()
        for item in self._items():
            channel = item.data(0, Qt.UserRole)[1]
            haystack = f"{item.text(0)} {item.text(1)} {channel.group} {channel.description}"
            item.setHidden(text not in haystack.casefold())
        for r in range(self.tree.topLevelItemCount()):
            root = self.tree.topLevelItem(r)
            for i in range(root.childCount()):
                node = root.child(i)
                if node.data(0, Qt.UserRole) is None:
                    node.setHidden(all(node.child(j).isHidden() for j in range(node.childCount())))

    def _toggle(self, item, column):
        data = item.data(0, Qt.UserRole)
        if data is None or column != 0:
            return
        index, channel = data
        key = (index, channel.key)
        if item.checkState(0) != Qt.Checked:
            self._remove_curve(key)
            self._record()
            return
        if key in self.curves:
            return
        source = self.sources[index]

        def done(xy):
            self._draw(index, channel, *xy)
            self._record()

        self._run(tr("Okunuyor: {name}", name=channel.name), lambda: core.read(source, channel), done,
                  failed=lambda: item.setCheckState(0, Qt.Unchecked))

    def _draw(self, index, channel, x, y, right=False, pen=None):
        key = (index, channel.key)
        if key in self.curves:
            return
        name = report.label(self.sources[index], channel)
        if key in self.styles:
            pen = self._pen(self.styles[key])
        elif pen is None:
            pen = pg.mkPen(report.PALETTE[self.color_index % len(report.PALETTE)])
            self.color_index += 1
        self.curves[key] = (self.plot, self._place(self.plot, name, pen, x, y, right))
        if right:
            self.right.add(key)
        self._relink()
        self._apply_y(self.plot)
        self._refresh_cursors()

    # --- eğri stili, panel ayarları, interpolasyon
    @staticmethod
    def _pen(style):
        color, line, width = style
        styles = {"solid": Qt.SolidLine, "dash": Qt.DashLine, "dot": Qt.DotLine}
        return pg.mkPen(color, width=width, style=styles[line])

    def _set_style(self, key, style):
        if style:
            self.styles[key] = list(style)
        else:
            self.styles.pop(key, None)

    def set_style(self, key, style):
        self._set_style(key, style)
        self.curves[key][1].setPen(self._pen(style))
        self._record()

    def edit_style(self):
        item = self.tree.currentItem()
        if not item or item.data(0, Qt.UserRole) is None or self._key(item) not in self.curves:
            self.show_error(tr("Önce grafikteki bir kanalı seçin."))
            return
        key = self._key(item)
        pen = pg.mkPen(self.curves[key][1].opts["pen"])
        current = self.styles.get(key) or [pen.color().name(), "solid", 1.0]
        dialog = CurveStyleDialog(current, self)
        if dialog.exec() == QDialog.Accepted:
            self.set_style(key, dialog.style_value())

    def edit_panel(self):
        dialog = PanelDialog(self.plot.settings, self)
        if dialog.exec() == QDialog.Accepted:
            self.set_panel(self.plot, dialog.settings())

    def set_panel(self, plot, settings):
        self._apply_panel(plot, settings)
        self._record()

    def _set_panels(self, settings):
        for n, plot in enumerate(self.plots):
            self._apply_panel(plot, settings[n] if n < len(settings) else {})

    def _apply_panel(self, plot, settings):
        fixed = "ymin" in plot.settings or "ymax" in plot.settings
        plot.settings = dict(settings)
        for item in plot.extras:
            plot.removeItem(item)
        plot.extras = []
        plot.setTitle(settings.get("title") or None)
        plot.setLabel("left", settings.get("ylabel", ""))
        plot.getAxis("left").showLabel(bool(settings.get("ylabel")))
        for value, text in settings.get("limits", []):
            line = pg.InfiniteLine(value, angle=0, pen=pg.mkPen("r", style=Qt.DashLine),
                                   label=text.replace("{", "{{").replace("}", "}}") or None,
                                   labelOpts={"position": 0.1, "color": "r"})
            plot.extras.append(line)
        for x, y, text in settings.get("notes", []):
            note = pg.TextItem(text, anchor=(0, 1))
            note.setPos(x, y)
            plot.extras.append(note)
        for item in plot.extras:
            plot.addItem(item, ignoreBounds=True)
        if fixed:
            plot.enableAutoRange(y=True)
        self._apply_y(plot)

    def _apply_y(self, plot):
        """Sabit Y sınırı; tek uç verilmişse diğeri veriden alınır."""
        low, high = plot.settings.get("ymin"), plot.settings.get("ymax")
        if low is None and high is None:
            return
        if low is None or high is None:
            data = [curve.getOriginalDataset()[1] for key, (p, curve) in self.curves.items()
                    if p is plot and key not in self.right]
            data = [y[np.isfinite(y)] for y in data]
            data = [y for y in data if y.size]
            if low is None:
                low = min([y.min() for y in data], default=high - 1)
            if high is None:
                high = max([y.max() for y in data], default=low + 1)
        plot.setYRange(low, max(high, low + 1e-9), padding=0)

    def edit_interp(self):
        item = self.tree.currentItem()
        if not item or item.data(0, Qt.UserRole) is None:
            return
        index, channel = item.data(0, Qt.UserRole)
        if channel.key not in self.originals[index]:
            return
        methods = {tr("Doğrusal"): "linear", tr("Önceki değeri tut"): "previous", tr("En yakın örnek"): "nearest"}
        current = list(methods.values()).index(channel.interp)
        name, ok = QInputDialog.getItem(self, channel.name, tr("Farklı eksene hizalarken"), list(methods), current, False)
        if ok:
            self.set_mapping(channel.name, "interp", "" if methods[name] == "linear" else methods[name])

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
            self._relink()
            self._refresh_cursors()

    def toggle_right_axis(self):
        item = self.tree.currentItem()
        if not item or item.data(0, Qt.UserRole) is None or self._key(item) not in self.curves:
            self.show_error(tr("Önce grafikteki bir kanalı seçin."))
            return
        key = self._key(item)
        plot, curve = self.curves[key]
        right = key in self.right
        name, pen, data = curve.name(), curve.opts["pen"], curve.getOriginalDataset()
        self._unplace(plot, curve, right)
        self.curves[key] = (plot, self._place(plot, name, pen, *data, not right))
        self.right ^= {key}
        self._apply_y(plot)
        self._refresh_cursors()
        self._record()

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
            line = pg.InfiniteLine(self.cursor_x[number], movable=True, label=name, pen=pg.mkPen(pg.getConfigOption("foreground"), style=Qt.DashLine))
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
            self.show_error(tr("Önce grafiğe kanal ekleyin."))
            return
        StatsDialog(rows, low, high, self).exec()

    def new_chart(self):
        if not self.sources or not self.tree.isEnabled():
            self.show_error(tr("Önce bir ölçüm dosyası açın."))
            return
        source = self.sources[self._current_index()]
        dialog = ChartDialog(source, self)
        if dialog.exec() == QDialog.Accepted:
            self.open_chart(source, dialog.kind.currentData(), dialog.x.currentData(), dialog.y.currentData())

    def open_chart(self, source, kind, x_channel, y_channel):
        index = self.sources.index(source)
        plotted = [i.data(0, Qt.UserRole)[1] for i in self._items()
                   if self._key(i) in self.curves and self._key(i)[0] == index]

        def load_table():
            base = core.read(source, x_channel)
            columns = [(report.label(source, x_channel), base[1])]
            for channel in [c for c in plotted if c.key != x_channel.key] or [y_channel]:
                x, y = core.read(source, channel)
                columns.append((report.label(source, channel),
                                formula.align(base[0], x, y, channel.label, channel.interp)))
            return columns

        if kind == "table":
            self._run(tr("Grafik hazırlanıyor"), load_table,
                      lambda columns: self.charts.append(table_window(self, columns)))
            return

        def load():
            base, x = core.read(source, x_channel)
            if kind == "histogram":
                return x, None
            if kind == "value":
                return base, x
            other, y = core.read(source, y_channel)
            return x, formula.align(base, other, y, y_channel.label, y_channel.interp)

        def load_points():
            data = load()
            times = core.read(source, x_channel)[0] if kind in ("scatter", "line") else None
            return data, times

        def done(result):
            data, times = result
            try:
                if kind == "value":
                    window = value_window(self, report.label(source, x_channel), *data)
                else:
                    window = chart_window(self, kind, report.label(source, x_channel), data[0],
                                          report.label(source, y_channel), data[1])
            except ValueError as e:
                self.show_error(str(e))
                return
            if times is not None:
                self._link_chart(window, times, *data)
            self.charts.append(window)

        self._run(tr("Grafik hazırlanıyor"), load_points, done)

    def export_data(self, path=None):
        if not self.sources:
            self.show_error(tr("Önce bir ölçüm dosyası açın."))
            return
        index = self._current_index()
        source = self.sources[index]
        channels = [item.data(0, Qt.UserRole)[1] for item in self._items()
                    if self._key(item) in self.curves and item.data(0, Qt.UserRole)[0] == index]
        path = path or QFileDialog.getSaveFileName(
            self, tr("Dışa aktar"), tr("veri.csv"), "CSV (*.csv);;Excel (*.xlsx);;Parquet (*.parquet)")[0]
        if not path:
            return
        self._run(tr("Dışa aktarılıyor"), lambda: core.export(source, channels, path),
                  lambda _: self.statusBar().showMessage(tr("Kaydedildi: {path}", path=path)))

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
        panels = self._panels()
        plots = [[[order[id(s)], c.label, r] for s, c, _, r, _ in p] for p in panels]
        styles = [{f"{order[id(s)]}:{c.label}": st for s, c, _, _, st in p if st} for p in panels]
        return {"sources": sources, "plots": plots, "styles": styles, "template": self.template,
                "panels": [plot.settings for plot in self.plots], "dock": self.dock_state()}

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
            self.statusBar().showMessage(tr("Otomatik kayıt yapılamadı: {e}", e=e))

    def restore_session(self, data):
        def load():
            opened, errors = [], []
            for entry in data["sources"]:
                try:
                    if entry["csv"] is None:
                        source = core.open_file(entry["path"])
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
                    source = self.sources[index]
                    try:
                        channel = core.find_channel(source, label)
                        styles = data.get("styles", [])
                        style = (styles[n] if n < len(styles) else {}).get(f"{number}:{label}")
                        if style:
                            layout.check_style(style)
                        self._set_style((index, channel.key), style)
                        self._draw(index, channel, *core.read(source, channel), right)
                    except (ValueError, AssertionError) as e:
                        errors.append(str(e))
                        continue
                    self._check_silently(self._item(index, channel.key))
            self.restore_docks(data.get("dock"))
            try:
                layout.check_template(data.get("template", {}))
                self.template = data.get("template", {})
            except (AssertionError, TypeError, AttributeError):
                errors.append(tr("Geçerli bir rapor şablonu değil: {name}", name="oturum"))
            try:
                for settings in data.get("panels", []):
                    layout.check_settings(settings)
                self._set_panels(data.get("panels", []))
            except (AssertionError, TypeError, ValueError):
                errors.append(tr("Panel ayarları okunamadı."))
            self._reset_history()
            if errors:
                self.show_error("\n".join([tr("Oturum eksik geri yüklendi:"), *errors]))

        self._run(tr("Oturum geri yükleniyor"), load, done)


    def clear_plot(self):
        with self._holding():
            for item in self._items():
                item.setCheckState(0, Qt.Unchecked)

    def closeEvent(self, event):
        if self.watcher:
            self.watcher.stop()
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

    import h5py  # noqa: F401  MATLAB v7.3 okuyucusu pakete girmiş olmalı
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
            tools.figure_window(window, "t", lambda figure: figure.subplots()).close()  # Qt matplotlib arka ucu
            assert core.CsvSource(Path(tmp) / "e.xlsx", core.CsvOptions(unit_row=True)).channels
            formula.evaluate("lowpass([a], 0.1)", {"a": (np.arange(64.0), np.zeros(64), "", "s")})
            for suffix in ("pdf", "png", "svg", "pptx", "docx", "xlsx"):
                report.render([[("a", x, y)]], Path(tmp) / f"r.{suffix}", [source])
            source.close()


def start_autosave(window):
    path = window.channel_map.path.with_name("oturum.json")
    if path.exists():
        answer = QMessageBox.question(
            window, tr("Kurtarma"), tr("Uygulama düzgün kapanmamış. Önceki oturum geri yüklensin mi?"))
        if answer == QMessageBox.Yes:
            try:
                window.restore_session(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, KeyError, TypeError) as e:
                window.show_error(tr("Oturum okunamadı: {e}", e=e))
    window.autosave_path = path
    timer = QTimer(window)
    timer.timeout.connect(window.autosave)
    timer.start(10_000)


def parse_args(argv):
    parser = argparse.ArgumentParser(prog="olcum-analiz")
    parser.add_argument("--layout", help=tr("toplu rapor için layout dosyası"))
    parser.add_argument("--batch", help=tr("ölçüm klasörü (arayüzsüz çalışır)"))
    parser.add_argument("--out", help=tr("rapor klasörü"))
    parser.add_argument("--jobs", type=int, default=report.default_jobs(), help=tr("paralel iş sayısı"))
    parser.add_argument("--format", default="pdf", choices=["pdf", "png", "svg", "pptx", "docx", "xlsx"],
                        help=tr("rapor biçimi"))
    parser.add_argument("--script", help=tr("arayüzsüz çalıştırılacak Python script"))
    parser.add_argument("--input", nargs="+", default=[], help=tr("script için ölçüm dosyaları"))
    parser.add_argument("--smoke", action="store_true")
    args, rest = parser.parse_known_args(argv)
    if args.batch and not (args.layout and args.out):
        parser.error(tr("--batch için --layout ve --out gerekir"))
    if args.script and not args.out:
        parser.error(tr("--script için --out gerekir"))
    return args, rest


def run_script(path, inputs, out):
    """Arayüzsüz script. Çıktı script_gunlugu.txt'ye, eklenen kanallar parquet'e yazılır.

    Çıkış kodu: 0 başarılı, 1 script veya bir dosya hatalı, 2 başlanamadı.
    """
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    log = out / "script_gunlugu.txt"
    try:
        code = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as e:
        log.write_text(tr("HATA: {e}", e=e) + "\n", encoding="utf-8")
        return 2
    sources, messages, failed = [], [], False
    channel_map = core.ChannelMap()
    for name in inputs:
        try:
            source = core.open_auto(name)
            source.channels = [channel_map.apply(c) for c in source.channels]
            sources.append(source)
        except Exception as e:  # hatalı dosya günlüğe yazılır
            messages.append(f"{name}: {e}\n")
            failed = True
    text, added = script.run(code, sources)
    failed |= "Traceback" in text
    new = {}
    for index, name, x, y, unit in added:
        try:
            new.setdefault(index, []).append(core.add_channel(sources[index], name, x, y, unit))
        except ValueError as e:
            messages.append(f"{e}\n")
            failed = True
    for index, channels in new.items():
        try:
            core.export(sources[index], channels, out / f"{sources[index].path.name}.sonuc.parquet")
        except (OSError, ValueError) as e:
            messages.append(f"{e}\n")
            failed = True
    for source in sources:
        source.close()
    log.write_text("".join([*messages, text]), encoding="utf-8")
    return int(failed)


def apply_theme(app, theme):
    """theme: light, dark veya None (sistem). Grafikler oluşturulmadan önce çağrılır."""
    if theme not in ("light", "dark"):
        return
    app.setStyle("Fusion")
    palette = app.style().standardPalette()
    if theme == "dark":
        for role, color in ((QPalette.Window, "#2b2b2b"), (QPalette.WindowText, "#e6e6e6"), (QPalette.Base, "#1e1e1e"),
                            (QPalette.AlternateBase, "#2b2b2b"), (QPalette.Text, "#e6e6e6"), (QPalette.Button, "#353535"),
                            (QPalette.ButtonText, "#e6e6e6"), (QPalette.ToolTipBase, "#353535"),
                            (QPalette.ToolTipText, "#e6e6e6"), (QPalette.Highlight, "#0072B2"),
                            (QPalette.HighlightedText, "#ffffff"), (QPalette.PlaceholderText, "#9a9a9a")):
            palette.setColor(role, QColor(color))
    app.setPalette(palette)
    if theme == "dark":  # Fusion onay kutusu çerçevesini Window renginden türetir; koyuda görünmez olur
        boxes = QPalette(palette)
        boxes.setColor(QPalette.Window, QColor("#c8c8c8"))
        for widget in ("QAbstractItemView", "QCheckBox"):
            app.setPalette(boxes, widget)
    pg.setConfigOptions(background="#1e1e1e" if theme == "dark" else "w", foreground="#d0d0d0" if theme == "dark" else "k")


def main():
    i18n.load()
    args, rest = parse_args(sys.argv[1:])
    if args.batch:
        try:
            _, errors = report.batch(args.batch, layout.load(args.layout), args.out,
                                     jobs=args.jobs, kind=f".{args.format}")
        except (OSError, ValueError) as e:
            # windowed exe'de konsol yok; neden dosyaya yazılır
            Path(args.out).mkdir(parents=True, exist_ok=True)
            (Path(args.out) / "rapor_gunlugu.txt").write_text(tr("HATA: {e}", e=e) + "\n", encoding="utf-8")
            return 2
        return 1 if errors else 0
    if args.script:
        return run_script(args.script, args.input, args.out)
    app = QApplication(sys.argv[:1] + rest)
    translator = QTranslator(app)
    if translator.load(f"qtbase_{i18n.language}", QLibraryInfo.path(QLibraryInfo.TranslationsPath)):
        app.installTranslator(translator)
    apply_theme(app, i18n.setting("theme"))
    window = MainWindow()
    window.show()
    if args.smoke:
        i18n.language = "en"  # iki dil yolu da paketli exe'de yüklenebilsin
        MainWindow().close()
        i18n.language = "tr"
    if not args.smoke:
        start_autosave(window)
    if args.smoke:
        smoke_test(window)
        app.processEvents()
        return 0
    return app.exec()
