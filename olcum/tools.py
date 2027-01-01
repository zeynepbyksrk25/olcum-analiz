"""Analiz, harita, katalog, kütüphane ve klasör izleme pencereleri."""

import json
import tempfile
from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from . import analysis, catalog, combustion, core, formula, i18n, layout, library, report
from .dialogs import chart_window
from .i18n import tr

POLL_MS = 2000


# --- ortak pencereler
def form(parent, title, fields):
    """fields: (ad, etiket, varsayılan). Liste -> seçim, bool -> onay kutusu, str -> metin.

    Onaylanırsa {ad: değer}, vazgeçilirse None.
    """
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    box = QFormLayout(dialog)
    widgets = {}
    for name, label, default in fields:
        if isinstance(default, list):
            widget = QComboBox()
            for text, data in default:
                widget.addItem(text, data)
        elif isinstance(default, bool):
            widget = QCheckBox(checked=default)
        elif "\n" in default:
            widget = QPlainTextEdit(default.strip("\n"))
        else:
            widget = QLineEdit(default)
        widgets[name] = widget
        box.addRow(label, widget)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    box.addRow(buttons)
    if dialog.exec() != QDialog.Accepted:
        return None
    return {name: w.currentData() if isinstance(w, QComboBox) else w.isChecked() if isinstance(w, QCheckBox)
            else w.toPlainText() if isinstance(w, QPlainTextEdit) else w.text().strip()
            for name, w in widgets.items()}


def rows_window(parent, title, headers, rows, note=""):
    window = QDialog(parent)
    window.setWindowTitle(title)
    window.resize(820, 420)
    window.table = QTableWidget(len(rows), len(headers))
    window.table.setHorizontalHeaderLabels(headers)
    window.table.setEditTriggers(QTableWidget.NoEditTriggers)
    window.table.setSelectionBehavior(QTableWidget.SelectRows)
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            window.table.setItem(r, c, QTableWidgetItem(f"{value:.6g}" if isinstance(value, float) else str(value)))
    window.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    box = QVBoxLayout(window)
    if note:
        box.addWidget(QLabel(note, wordWrap=True))
    box.addWidget(window.table)
    window.show()
    return window


def figure_window(parent, title, draw):
    """draw(figure) ile çizilen matplotlib penceresi."""
    from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg, NavigationToolbar2QT
    from matplotlib.figure import Figure

    window = QDialog(parent)
    window.setWindowTitle(title)
    window.resize(820, 600)
    window.figure = Figure(layout="constrained")
    draw(window.figure)
    canvas = FigureCanvasQTAgg(window.figure)
    box = QVBoxLayout(window)
    box.addWidget(NavigationToolbar2QT(canvas, window))
    box.addWidget(canvas)
    window.show()
    return window


def _source(window):
    if not window.sources or not window.tree.isEnabled():
        window.show_error(tr("Önce bir ölçüm dosyası açın."))
        return None
    return window.sources[window._current_index()]


def _channels(source, extra=()):
    return [*extra, *((c.label, c) for c in source.channels)]


def _number(text, optional=False):
    if optional and not text.strip():
        return None
    try:
        return float(text.replace(",", "."))
    except ValueError:
        raise ValueError(tr("Geçersiz sayı: '{text}'", text=text)) from None


def _aligned(source, channels):
    """Kanalları ilkinin eksenine hizalar: (x, [y...])."""
    base, first = core.read(source, channels[0])
    columns = [first]
    for channel in channels[1:]:
        x, y = core.read(source, channel)
        columns.append(formula.align(base, x, y, channel.label, channel.interp))
    return base, columns


def _seconds(source, x):
    """Zaman ekseni saniyeye çevrilir; birimsiz eksen saniye sayılır."""
    unit = formula.parse_unit(core.x_unit(source))
    quantity = formula.registry().Quantity(x, unit)
    if quantity.dimensionless:
        return x
    if not quantity.check("[time]"):
        raise ValueError(tr("Bu analiz zaman ekseni ister; eksen birimi: {unit}", unit=core.x_unit(source)))
    return quantity.to("s").magnitude


def _open(window, message, load, show):
    """load arka planda, show(sonuç) arayüzde çalışır; açılan pencere saklanır."""

    def done(result):
        try:
            window.charts.append(show(result))
        except Exception as e:  # matplotlib/qhull kendi hata türlerini fırlatır
            window.show_error(str(e))

    window._run(message, load, done)


# --- sinyal analizi
def frequency(window, kind):
    """kind: fft, spectrogram, order."""
    if not (source := _source(window)):
        return
    fields = [("signal", tr("Sinyal"), _channels(source))]
    if kind == "order":
        fields.append(("rpm", tr("Devir (1/min)"), _channels(source)))
    titles = {"fft": "FFT", "spectrogram": tr("Spektrogram"), "order": tr("Order analizi")}
    if values := form(window, titles[kind], fields):
        show_frequency(window, source, kind, values["signal"], values.get("rpm"))


def show_frequency(window, source, kind, signal, rpm=None):
    label = report.label(source, signal)

    def load():
        x, columns = _aligned(source, [signal, *([rpm] if rpm else [])])
        x = _seconds(source, x)
        if kind == "fft":
            return analysis.spectrum(x, columns[0])
        if kind == "spectrogram":
            return analysis.spectrogram(x, columns[0])
        return analysis.order_map(x, columns[0], columns[1])

    def show(result):
        if kind == "fft":
            return chart_window(window, "line", tr("Frekans [Hz]"), result[0], tr("Genlik – {name}", name=label), result[1])
        time, values, amplitude = result

        def draw(figure):
            axis = figure.subplots()
            mesh = axis.pcolormesh(time, values, amplitude, shading="nearest", cmap="viridis")
            axis.set_xlabel(tr("Zaman [s]"))
            axis.set_ylabel("Order" if kind == "order" else tr("Frekans [Hz]"))
            figure.colorbar(mesh, label=tr("Genlik"))

        return figure_window(window, label, draw)

    _open(window, tr("Hesaplanıyor: {name}", name=label), load, show)


# --- uydurma ve haritalar
def curve_fit(window):
    if not (source := _source(window)):
        return
    values = form(window, tr("Eğri uydurma"), [
        ("x", "X", _channels(source)), ("y", "Y", _channels(source)),
        ("degree", tr("Polinom derecesi"), [(str(n), n) for n in range(1, 7)]),
    ])
    if values:
        show_fit(window, source, values["x"], values["y"], values["degree"])


def show_fit(window, source, x_channel, y_channel, degree):
    def load():
        _, (x, y) = _aligned(source, [x_channel, y_channel])
        return x, y, *analysis.fit_curve(x, y, degree)

    def show(result):
        x, y, poly, error = result
        chart = chart_window(window, "scatter", report.label(source, x_channel), x,
                             report.label(source, y_channel), y)
        line = np.linspace(*poly.domain, 400)
        chart.plot.plot(line, poly(line), pen=pg.mkPen(report.PALETTE[4], width=2))
        terms = "  ".join(f"c{i}={c:.6g}" for i, c in enumerate(poly.convert().coef))
        chart.report = QLabel(f"RMSE={error['RMSE']:.6g}  R²={error['R2']:.6g}  "
                              + tr("en büyük hata") + f"={error['maks']:.6g}  n={error['adet']}\n{terms}", wordWrap=True)
        chart.layout().addWidget(chart.report)
        return chart

    _open(window, tr("Grafik hazırlanıyor"), load, show)


def surface_map(window):
    if not (source := _source(window)):
        return
    values = form(window, tr("Harita (contour / 3D)"), [
        ("x", tr("X (ör. devir)"), _channels(source)), ("y", tr("Y (ör. tork)"), _channels(source)),
        ("z", tr("Z (harita değeri)"), _channels(source)),
        ("view", tr("Görünüm"), [("Contour", "contour"), (tr("3D yüzey"), "3d")]),
        ("degree", tr("Yüzey uydurma derecesi"), [(tr("yok (üçgenleme)"), 0), *((str(n), n) for n in range(1, 6))]),
        ("full", tr("Tam yük eğrisini çiz"), True),
    ])
    if values:
        show_map(window, source, *(values[k] for k in ("x", "y", "z", "view", "degree", "full")))


def show_map(window, source, x_channel, y_channel, z_channel, view="contour", degree=0, full=True):
    names = [report.label(source, c) for c in (x_channel, y_channel, z_channel)]

    def load():
        _, columns = _aligned(source, [x_channel, y_channel, z_channel])
        keep = np.all([np.isfinite(c) for c in columns], axis=0)
        x, y, z = (c[keep] for c in columns)
        if len(x) < 4 or np.linalg.matrix_rank(np.column_stack([x - x.mean(), y - y.mean()])) < 2:
            raise ValueError(tr("Harita için aynı doğru üzerinde olmayan en az 4 (X, Y) noktası gerekir."))
        return x, y, z, analysis.fit_surface(x, y, z, degree) if degree else None

    def show(result):
        x, y, z, fit = result

        def draw(figure):
            from matplotlib.tri import Triangulation
            from scipy.spatial import Delaunay

            axis = figure.subplots(subplot_kw={"projection": "3d"} if view == "3d" else None)
            # büyük veride üçgenleme yavaşlar: en çok 5000 nokta
            step = max(1, len(x) // 5000)
            px, py, pz = x[::step], y[::step], z[::step]
            # ölçekleri farklı eksenler (devir, tork) için üçgenleme 0..1'e alınarak yapılır
            unit = lambda v, base: (v - base.min()) / np.ptp(base)  # noqa: E731
            scaled = Triangulation(unit(px, px), unit(py, py))
            if fit:
                gx, gy = np.meshgrid(np.linspace(px.min(), px.max(), 60), np.linspace(py.min(), py.max(), 60))
                hull = Delaunay(np.column_stack([unit(px, px), unit(py, py)]))
                outside = hull.find_simplex(np.stack([unit(gx, px), unit(gy, py)], axis=-1)) < 0
                gz = np.ma.array(fit[0](gx, gy), mask=outside)  # ölçüm dışı gösterilmez
                if view == "3d":
                    shape = axis.plot_surface(gx, gy, np.ma.filled(gz, np.nan), cmap="viridis")
                else:
                    shape = axis.contourf(gx, gy, gz, 20, cmap="viridis")
                figure.suptitle(f"{degree}. RMSE={fit[1]['RMSE']:.6g}  R²={fit[1]['R2']:.6g}  max={fit[1]['maks']:.6g}", fontsize=9)
            else:
                tri = Triangulation(px, py, scaled.triangles)
                if view == "3d":
                    shape = axis.plot_trisurf(tri, pz, cmap="viridis")
                else:
                    shape = axis.tricontourf(tri, pz, 20, cmap="viridis")
            figure.colorbar(shape, ax=axis, label=names[2])
            axis.scatter(px, py, *([pz] if view == "3d" else []), s=8, c="black", label=tr("Ölçüm noktaları"))
            if full:
                fx, fy = analysis.full_load(x, y)
                height = []
                if view == "3d":
                    index = [int(np.flatnonzero((x == a) & (y == b))[0]) for a, b in zip(fx, fy)]
                    height = [z[index]]
                    axis.set_zlabel(names[2])
                axis.plot(fx, fy, *height, color="red", linewidth=2, label=tr("Tam yük eğrisi"))
            axis.set_xlabel(names[0])
            axis.set_ylabel(names[1])
            figure.legend(loc="outside lower center", ncols=2, fontsize=8)

        return figure_window(window, names[2], draw)

    _open(window, tr("Grafik hazırlanıyor"), load, show)


# --- kalite kontrol
def quality(window):
    if not (source := _source(window)):
        return
    values = form(window, tr("Kalite kontrol"), [
        ("rules", tr("Kurallar\n(kanal; min; max; donma süresi)\n* = tüm kanallar"), "*; ; ; 5\n\n"),
    ])
    if values:
        show_quality(window, source, values["rules"])


def show_quality(window, source, text):
    try:
        rules = analysis.parse_rules(text)
    except ValueError as e:
        window.show_error(str(e))
        return

    def show(result):
        rows, errors = result
        note = "\n".join([tr("{n} bulgu", n=len(rows)), *errors[:10]])
        headers = [tr("Kanal"), tr("Bulgu"), tr("Başlangıç"), tr("Bitiş"), tr("Örnek")]
        rows = [(name, tr(kind), float(a), float(b), count) for name, kind, a, b, count in rows[:5000]]
        return rows_window(window, tr("Kalite kontrol"), headers, rows, note)

    _open(window, tr("Kalite kontrol"), lambda: analysis.run_quality(source, rules), show)


# --- yanma
def combustion_analysis(window):
    if not (source := _source(window)):
        return
    default = combustion.Engine()
    values = form(window, tr("Yanma analizi"), [
        ("pressure", tr("Silindir basıncı"), _channels(source)),
        ("angle", tr("Krank açısı (0 = ateşleme ÜÖN)"), _channels(source, [(tr("X ekseni"), None)])),
        ("bore", tr("Çap [mm]"), f"{default.bore:g}"), ("stroke", tr("Strok [mm]"), f"{default.stroke:g}"),
        ("rod", tr("Biyel boyu [mm]"), f"{default.rod:g}"), ("ratio", tr("Sıkıştırma oranı"), f"{default.ratio:g}"),
        ("reference", tr("Emme AÖN referans basıncı [bar] (boş: düzeltme yok)"), ""),
        ("shift", tr("ÜÖN kayması düzeltmesi [°KA]"), "0"),
        ("rpm", tr("Devir [1/min] (vuruntu için; boş: yok)"), ""),
        ("limit", tr("Vuruntu eşiği [bar]"), "1"),
    ])
    if not values:
        return
    try:
        engine = combustion.Engine(*(_number(values[k]) for k in ("bore", "stroke", "rod", "ratio")))
        settings = {"reference": _number(values["reference"], True), "shift": _number(values["shift"]),
                    "rpm": _number(values["rpm"], True), "knock_limit": _number(values["limit"])}
    except ValueError as e:
        window.show_error(str(e))
        return
    show_combustion(window, source, values["pressure"], values["angle"], engine, **settings)


def show_combustion(window, source, pressure, angle, engine, **settings):
    def load():
        if angle is None:
            x, p = core.read(source, pressure)
        else:
            _, (p, x) = _aligned(source, [pressure, angle])  # açı basıncın eksenine hizalanır
        if pressure.unit:  # birimsiz kanal bar sayılır
            try:
                p = formula.registry().Quantity(p, formula.parse_unit(pressure.unit)).to("bar").magnitude
            except Exception:
                raise ValueError(tr("Basınç birimi bar'a çevrilemiyor: {unit}", unit=pressure.unit)) from None
        return combustion.analyse(x, p, engine, **settings)

    def show(table):
        names = list(table)
        count = len(table[names[0]])
        rows = [[i + 1, *(float(table[n][i]) for n in names)] for i in range(count)]
        stats = combustion.summary(table)
        for label, column in ((tr("ortalama"), 0), (tr("std"), 1), ("COV %", 2)):
            rows.append([label, *(float(stats[n][column]) if n in stats else "–" for n in names)])
        cov = stats.get("IMEP [bar]", (0, 0, np.nan))[2]
        note = tr("{n} çevrim, IMEP COV = %{cov}", n=count, cov=f"{cov:.3g}")
        return rows_window(window, tr("Yanma analizi"), [tr("Çevrim"), *map(tr, names)], rows, note)

    _open(window, tr("Yanma analizi"), load, show)


# --- katalog
def open_catalog(window):
    folder = QFileDialog.getExistingDirectory(window, tr("Ölçüm klasörü"))
    if folder:
        window._run(tr("Katalog taranıyor"), lambda: catalog.scan(folder),
                    lambda records: window.charts.append(catalog_window(window, records)))


def catalog_window(window, records):
    dialog = rows_window(window, tr("Ölçüm kataloğu"), [tr("Dosya"), tr("Tarih"), tr("Meta veri")], [])
    dialog.search = QLineEdit(placeholderText=tr("Ara: motor, test no, tarih…  (çift tıkla aç)"))
    dialog.layout().insertWidget(0, dialog.search)
    shown = []

    def fill(text=""):
        shown[:] = catalog.search(records, text)
        dialog.table.setRowCount(len(shown))
        for r, (path, data) in enumerate(shown):
            rest = "; ".join(f"{k}: {v}" for k, v in data.items() if k != "tarih")
            for c, value in enumerate((path.name, data.get("tarih", ""), rest)):
                dialog.table.setItem(r, c, QTableWidgetItem(value))
            dialog.table.item(r, 0).setToolTip(str(path))

    dialog.search.textChanged.connect(fill)
    dialog.table.cellDoubleClicked.connect(lambda row, _: window.open_files([str(shown[row][0])]))
    fill()
    return dialog


# --- klasör izleme: test otomasyonu ve yanma ölçüm sistemlerinin dışa aktardığı dosyalar
class FolderWatcher:
    """Klasöre yeni gelen dosyayı, boyutu iki yoklama arasında değişmeyince açar."""

    def __init__(self, window, folder):
        self.window, self.folder = window, Path(folder)
        self.suffixes = core.suffixes()
        self.done = self._scan()  # izleme başlarken var olanlar alınmaz
        self.pending = {}
        self.timer = QTimer(window)
        self.timer.timeout.connect(self.poll)
        self.timer.start(POLL_MS)

    def _scan(self):
        found = {}
        try:
            for path in self.folder.iterdir():
                if path.suffix.lower() in self.suffixes and not path.name.startswith("~$") and not path.name.endswith(".meta.json"):
                    stat = path.stat()
                    found[path] = (stat.st_size, stat.st_mtime_ns)
        except OSError as e:  # ağ klasörü geçici olarak kaybolabilir
            self.window.statusBar().showMessage(str(e))
        return found

    def poll(self):
        if not self.window.tree.isEnabled():
            return
        current = self._scan()
        ready = [p for p, state in current.items()
                 if state[0] and self.pending.get(p) == state and self.done.get(p) != state]
        self.pending = current
        if not ready:
            return
        path = ready[0]
        self.done[path] = current[path]  # hatalı dosya değişmedikçe yeniden denenmez

        def load():
            try:
                return core.open_auto(path), ""
            except Exception as e:  # izleme bir hata penceresiyle durmaz
                return None, tr("Alınamadı: {name}: {e}", name=path.name, e=e)

        def finished(result):
            source, error = result
            if source:
                self.window.add_source(source)
                error = tr("Alındı: {name}", name=path.name)
            self.window.statusBar().showMessage(error)

        self.window._run(tr("Okunuyor: {name}", name=path.name), load, finished)

    def stop(self):
        self.timer.stop()


def watch_folder(window):
    if window.watcher:
        window.watcher.stop()
        window.watcher = None
        window.statusBar().showMessage(tr("Klasör izleme durduruldu."))
        return
    if folder := QFileDialog.getExistingDirectory(window, tr("İzlenecek klasör")):
        window.watcher = FolderWatcher(window, folder)
        window.statusBar().showMessage(tr("İzleniyor: {folder} (durdurmak için menüyü yeniden seçin)", folder=folder))


# --- rapor şablonu ve kütüphane
def choose_template(window):
    path, _ = QFileDialog.getOpenFileName(window, tr("Rapor şablonu"), "", tr("Rapor şablonu") + " (*.json)")
    if path:
        load_template(window, path)


def load_template(window, path):
    try:
        window.template = layout.load_template(path)
    except (OSError, ValueError) as e:
        window.show_error(str(e))
        return
    window.statusBar().showMessage(tr("Rapor şablonu yüklendi."))


def apply_formulas(window, path):
    """*.formulas.json: [{"name", "formula", "unit"}] listesini seçili dosyaya ekler."""
    if not (source := _source(window)):
        return
    index = window.sources.index(source)
    try:
        wanted = [(f["name"], f["formula"], f["unit"]) for f in json.loads(Path(path).read_text(encoding="utf-8"))]
        assert all(isinstance(v, str) for item in wanted for v in item)
    except (OSError, ValueError, KeyError, TypeError, AssertionError):
        window.show_error(tr("Formül dosyası okunamadı: {name}", name=Path(path).name))
        return
    known = len(source.channels)

    def load():
        errors = []
        for name, text, unit in wanted:
            try:
                core.calculate(source, name, text, unit)
            except ValueError as e:
                errors.append(f"{name}: {e}")
        return errors

    def done(errors):
        for channel in source.channels[known:]:
            window._add_item(window.tree.topLevelItem(index), index, channel)
        if errors:
            window.show_error("\n".join(errors))

    window._run(tr("Hesaplar yenileniyor"), load, done)


def open_library_item(window, path):
    """Dosya türüne göre uygular. Script yalnız düzenleyicide açılır, kendiliğinden çalışmaz."""
    name = Path(path).name.lower()
    try:
        if name.endswith(".layout.json"):
            window.apply_layout(path)
        elif name.endswith(".formulas.json"):
            apply_formulas(window, path)
        elif name.endswith(".template.json"):
            load_template(window, path)
        elif name.endswith(".py"):
            window.script_text = Path(path).read_text(encoding="utf-8")
            window.open_script()
        else:
            window.show_error(tr("Bu dosya türü kütüphaneden açılamaz: {name}", name=name))
    except (OSError, UnicodeDecodeError) as e:
        window.show_error(str(e))


def open_library(window):
    root = i18n.setting("library")
    if not root or not Path(root).is_dir():
        root = QFileDialog.getExistingDirectory(window, tr("Ortak kütüphane klasörü"))
        if not root:
            return
        i18n.set_setting("library", root)
    try:
        library_window(window, root).exec()
    except (OSError, ValueError) as e:
        window.show_error(str(e))


def library_window(window, root):
    dialog = QDialog(window)
    dialog.setWindowTitle(tr("Kütüphane: {root}", root=root))
    dialog.resize(760, 420)
    dialog.table = QTableWidget(0, 5)
    dialog.table.setHorizontalHeaderLabels([tr("Ad"), tr("Sürüm"), tr("Yayımlayan"), tr("Tarih"), tr("Not")])
    dialog.table.setEditTriggers(QTableWidget.NoEditTriggers)
    dialog.table.setSelectionBehavior(QTableWidget.SelectRows)
    shown = []

    def fill():
        shown[:] = library.entries(root)
        dialog.table.setRowCount(len(shown))
        for r, (name, number, info, _) in enumerate(shown):
            for c, value in enumerate((name, str(number), info["author"], info["date"], info["note"])):
                dialog.table.setItem(r, c, QTableWidgetItem(value))
        dialog.table.resizeColumnsToContents()

    def publish(path=None):
        path = path or QFileDialog.getOpenFileName(dialog, tr("Yayımlanacak dosya"), "", "(*.py *.json)")[0]
        if path and (note := form(dialog, tr("Yayımla"), [("note", tr("Not"), "")])) is not None:
            try:
                library.publish(root, path, note["note"])
                fill()
            except OSError as e:
                window.show_error(str(e))

    def publish_formulas():
        if not (source := _source(window)):
            return
        if not source.formulas:
            window.show_error(tr("Seçili dosyada hesap yok."))
            return
        if values := form(dialog, tr("Yayımla"), [("name", tr("Ad"), "")]):
            name = Path(values["name"]).name or "hesaplar"
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / f"{name}.formulas.json"
                items = [{"name": n, "formula": t, "unit": u} for n, (t, u) in source.formulas.items()]
                path.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
                publish(path)

    def use():
        if dialog.table.currentRow() >= 0:
            path = shown[dialog.table.currentRow()][3]
            dialog.accept()
            open_library_item(window, path)

    def move():
        if folder := QFileDialog.getExistingDirectory(dialog, tr("Ortak kütüphane klasörü")):
            i18n.set_setting("library", folder)
            dialog.accept()

    box = QVBoxLayout(dialog)
    box.addWidget(dialog.table)
    for text, slot in ((tr("Aç / uygula"), use), (tr("Dosya yayımla…"), lambda: publish()),
                       (tr("Hesapları yayımla…"), publish_formulas), (tr("Klasörü değiştir…"), move)):
        button = QPushButton(text)
        button.clicked.connect(lambda _=False, slot=slot: slot())
        box.addWidget(button)
    dialog.table.cellDoubleClicked.connect(lambda *_: use())
    fill()
    return dialog
