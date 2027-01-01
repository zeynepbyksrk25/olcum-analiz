import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from asammdf import MDF, Signal
from PySide6.QtWidgets import QApplication
from scipy.io import savemat

from olcum import analysis, app, catalog, combustion, core, formula, layout, library, report, script, tools


def settle(window):
    while True:
        QApplication.processEvents()
        if window.tree.isEnabled():
            return


@pytest.fixture
def window():
    QApplication.instance() or QApplication([])
    w = app.MainWindow()
    w.errors = []
    w.show_error = w.errors.append
    yield w
    w.close()


def data_file(tmp_path, n=2000):
    t = np.arange(n) / 1000
    rows = "\n".join(f"{a};{np.sin(2 * np.pi * 50 * a):.6f};{1500 + 200 * a:.3f};{10 + 20 * a + 5 * a * a:.3f}" for a in t)
    path = tmp_path / "veri.csv"
    path.write_text("time;sinyal;devir;tork\n" + rows.replace(".", ",") + "\n", encoding="utf-8")
    return path


def test_mat_plugin_and_auto_open(tmp_path):
    savemat(tmp_path / "a.mat", {"time": np.arange(5.0), "n": np.arange(5) * 2, "s": {"p": np.ones(5)}, "k": 3})
    source = core.open_file(tmp_path / "a.mat")
    assert [c.name for c in source.channels] == ["n", "s.p"] and core.x_unit(source) == "s"
    np.testing.assert_array_equal(core.read(source, source.channels[0])[0], np.arange(5))

    core.plugin_dir().mkdir(parents=True)
    (core.plugin_dir() / "xyz.py").write_text(
        'SUFFIXES = (".xyz",)\ndef read(path):\n    return [("v", "V", [0, 1], [2, 3])]\n', encoding="utf-8")
    (core.plugin_dir() / "bozuk.py").write_text("1/0\n", encoding="utf-8")
    (tmp_path / "b.xyz").write_text("x", encoding="utf-8")
    assert core.open_auto(tmp_path / "b.xyz").channels[0].unit == "V"
    assert core.PLUGIN_ERRORS and "bozuk.py" in core.PLUGIN_ERRORS[0]
    assert core.open_auto(data_file(tmp_path)).x_name == "time"


def test_mat_v73(tmp_path):
    import h5py

    path = tmp_path / "v73.mat"
    with h5py.File(path, "w", userblock_size=512) as file:
        for name, data, kind in (("Time_s", np.arange(4.0)[None], "double"), ("n", np.arange(4.0)[None] * 2, "double"),
                                 ("ad", np.array([[65, 66, 67, 68]], np.uint16), "char")):
            file.create_dataset(name, data=data).attrs["MATLAB_class"] = np.bytes_(kind)
        group = file.create_group("s")
        group.attrs["MATLAB_class"] = np.bytes_("struct")
        group.create_dataset("p", data=np.ones((4, 1))).attrs["MATLAB_class"] = np.bytes_("double")
    with open(path, "r+b") as file:  # MATLAB başlığı: scipy sürümü buradan anlar
        file.write(b"MATLAB 7.3 MAT-file".ljust(124) + b"\x00\x02IM")
    source = core.open_file(path)
    assert [c.name for c in source.channels] == ["n", "s.p"] and core.x_unit(source) == "s"
    x, y = core.read(source, source.channels[0])
    np.testing.assert_array_equal(x, np.arange(4))
    np.testing.assert_array_equal(y, np.arange(4) * 2)


def test_frequency_fit_quality():
    t = np.arange(4096) / 1000
    frequency, amplitude = analysis.spectrum(t, 3 * np.sin(2 * np.pi * 125 * t))
    assert frequency[np.argmax(amplitude)] == pytest.approx(125, abs=0.3)
    assert amplitude.max() == pytest.approx(3, rel=0.02)

    rpm = np.full(20000, 1200.0)  # 20 devir/s
    t = np.arange(20000) / 1000
    _, order, values = analysis.order_map(t, np.sin(2 * np.pi * 40 * t), rpm)
    assert order[np.argmax(values.mean(axis=1))] == pytest.approx(2, abs=0.1)

    x = np.linspace(0, 5, 20)
    poly, error = analysis.fit_curve(x, 2 + 3 * x**2, 2)
    assert error["RMSE"] < 1e-9 and poly(2) == pytest.approx(14)
    a, b = np.meshgrid(x, x)
    surface, error, _ = analysis.fit_surface(a.ravel(), b.ravel(), (a * b + 1).ravel(), 2)
    assert error["maks"] < 1e-8 and surface(2, 3) == pytest.approx(7)

    y = np.array([1.0, 9.0, np.nan, 5.0, 5.0, 5.0, 2.0])
    found = analysis.check_quality(np.arange(7.0), y, high=8, frozen=2)
    assert [(f[0], f[1], f[2]) for f in found] == [("eksik", 2, 2), ("yüksek", 1, 1), ("donmuş", 3, 5)]
    assert analysis.parse_rules("*; ; 8,5; 2") == [("*", None, 8.5, 2.0)]
    with pytest.raises(ValueError):
        analysis.parse_rules("a; x")


def synthetic_cycles(count=3):
    """Politropik sıkıştırma/genişleme + 10° çevresinde Wiebe ısı salımı."""
    engine = combustion.Engine()
    angle = np.arange(-360, 360, 0.5)
    volume = engine.volume(angle)
    burnt = 1 - np.exp(-5 * np.clip((angle + 5) / 40, 0, 1) ** 3)
    pressure = np.ones_like(angle)
    closed = np.abs(angle) <= 180
    p, v, q = 1e5, volume[closed][0], burnt[closed]
    values = [p]
    for i, new in enumerate(volume[closed][1:], 1):
        g = combustion.GAMMA
        p += (g - 1) / v * (800 * (q[i] - q[i - 1]) - g / (g - 1) * p * (new - v))
        v = new
        values.append(p)
    pressure[closed] = np.array(values) / 1e5
    return engine, np.tile(angle, count), np.tile(pressure, count)


def test_combustion():
    engine, angle, pressure = synthetic_cycles()
    table = combustion.analyse(angle, pressure + 0.3, engine, reference=1.0, rpm=2000)
    assert len(table["IMEP [bar]"]) == 3
    assert table["Q [J]"][0] == pytest.approx(800 * (1 - np.exp(-5)), rel=0.03)
    assert table["MFB10 [°KA]"][0] < table["MFB50 [°KA]"][0] < table["MFB90 [°KA]"][0]
    assert table["MFB50 [°KA]"][0] == pytest.approx(-5 + 40 * (np.log(2) / 5) ** (1 / 3), abs=2)
    assert table["IMEP [bar]"][0] > 3 and abs(table["PMEP [bar]"][0]) < 0.5
    assert table["Vuruntu"][0] == 0
    assert combustion.summary(table)["IMEP [bar]"][2] < 1e-6  # aynı çevrimler: COV 0
    ringing = pressure + 5 * np.sin(2 * np.pi * angle / 1.7) * ((angle > 10) & (angle < 30))
    assert combustion.analyse(angle, ringing, engine, rpm=2000)["Vuruntu"][0] == 1
    with pytest.raises(ValueError):
        combustion.analyse(angle[:100], pressure[:100], engine)


def test_emission_formulas_and_delay():
    x = np.arange(5.0)
    channels = {"c": (x, np.full(5, 100.0), "ppm", "s"), "q": (x, np.full(5, 200.0), "kg/h", "s")}
    _, y, unit = formula.evaluate('q(0.001586, "g/kg/ppm")*[c]*[q]', channels, "g/h")
    assert y[0] == pytest.approx(0.001586 * 100 * 200) and unit == "g/h"
    _, y, _ = formula.evaluate('delay([c], q(2, "s"))', {"c": (x, x * 10, "", "s")})
    np.testing.assert_array_equal(y, [20, 30, 40, np.nan, np.nan])


def test_report_template_office_and_parallel_batch(tmp_path):
    from docx import Document
    from openpyxl import load_workbook
    from PIL import Image
    from pptx import Presentation

    Image.new("RGB", (40, 20), "red").save(tmp_path / "logo.png")
    (tmp_path / "s.template.json").write_text(
        json.dumps({"company": "Kurum $", "logo": "logo.png", "fields": {"Motor": "M1"}}), encoding="utf-8")
    template = layout.load_template(tmp_path / "s.template.json")
    source = core.open_auto(data_file(tmp_path, 100))
    core.calculate(source, "iki", "[tork]*2")
    curve = [[("=tork", *core.read(source, source.channels[-1]))]]
    for suffix in ("pdf", "pptx", "docx", "xlsx"):
        report.render(curve, tmp_path / f"r.{suffix}", [source], template=template)
    assert Presentation(tmp_path / "r.pptx").slides[0].shapes.title.text == "Kurum $"
    text = "\n".join(p.text for p in Document(tmp_path / "r.docx").paragraphs)
    assert "veri.csv" in text and report.calc_version(source) in text
    book = load_workbook(tmp_path / "r.xlsx")
    assert book["Veri 1"]["B1"].value == "=tork" and book["Veri 1"].max_row == 101

    folder = tmp_path / "olcum"
    folder.mkdir()
    (folder / "a.csv").write_text("time;tork\n0;1\n1;2\n", encoding="utf-8")
    (folder / "b.csv").write_text("time;tork\n0;1\n1;x\n", encoding="utf-8")
    (folder / "c.mf4").write_text("bozuk", encoding="utf-8")
    data = {"version": 1, "csv": None, "x_name": "time", "formulas": [], "plots": [["tork"]]}
    count, errors = report.batch(folder, data, tmp_path / "out", jobs=2)
    assert count >= 1 and errors and (tmp_path / "out" / "a.csv.pdf").exists()
    log = (tmp_path / "out" / "rapor_gunlugu.txt").read_text(encoding="utf-8")
    assert "a.csv" in log and "c.mf4" in log


def test_catalog_library_headless_script_and_debugger(tmp_path):
    mdf = MDF(version="4.10")
    mdf.header.comment = "motor K9 test 42"
    mdf.append([Signal(np.arange(3.0), np.arange(3.0), name="a")])
    mdf.save(tmp_path / "m.mf4")
    mdf.close()
    (tmp_path / "m.mf4.meta.json").write_text('{"test_no": "T-7"}', encoding="utf-8")
    records = catalog.scan(tmp_path)
    assert [p.name for p, _ in catalog.search(records, "k9 t-7")] == ["m.mf4"]
    assert not catalog.search(records, "yok")

    root = tmp_path / "lib"
    root.mkdir()
    item = tmp_path / "x.py"
    item.write_text("a = 1\n", encoding="utf-8")
    assert library.publish(root, item) == 1
    item.write_text("a = 2\n", encoding="utf-8")
    assert library.publish(root, item, "yeni") == 2
    found = library.entries(root)
    assert [(e[1], e[3].read_text()) for e in found] == [(2, "a = 2\n"), (1, "a = 1\n")]

    item.write_text('x, y = channel("a")\nadd("b", y * 2)\nprint("tamam")\n', encoding="utf-8")
    assert app.run_script(item, [tmp_path / "m.mf4"], tmp_path / "out") == 0
    assert (tmp_path / "out" / "m.mf4.sonuc.parquet").exists()
    assert app.run_script(item, [tmp_path / "yok.mf4"], tmp_path / "out") == 1

    seen = []

    def pause(line, values):
        seen.append((line, values))
        return "step" if line == 2 else "stop"

    code = "total = 0\nfor i in range(3):\n    total += i\nprint(total)\n"
    output, _ = script.run(code, [], script.Debugger([2], pause, ["total + 1"]))
    assert [s[0] for s in seen] == [2, 3] and seen[0][1]["total + 1"] == "1"
    assert "Durduruldu" in output
    output, _ = script.run(code, [], script.Debugger([4], lambda *a: "continue"))
    assert output == "3\n"


def test_windows_linked_selection_and_watcher(window, tmp_path, monkeypatch):
    window.add_source(core.open_auto(data_file(tmp_path)))
    source = window.sources[0]
    _, sinyal, devir, tork = source.channels
    for kind, rpm in (("fft", None), ("spectrogram", None), ("order", devir)):
        tools.show_frequency(window, source, kind, sinyal, rpm)
        settle(window)
    tools.show_fit(window, source, devir, tork, 2)
    settle(window)
    for view, degree in (("contour", 0), ("contour", 2), ("3d", 0), ("3d", 2)):
        tools.show_map(window, source, devir, tork, sinyal, view, degree)
        settle(window)
    tools.show_quality(window, source, "*; ; ; 1\ntork; 11; ;")
    settle(window)
    assert window.charts[-1].table.rowCount() >= 1
    assert not window.errors, window.errors
    assert len(window.charts) == 9
    tools.show_map(window, source, devir, devir, sinyal)  # doğru üzerindeki noktalar: hata, çökme değil
    settle(window)
    assert window.errors and len(window.charts) == 9
    window.errors.clear()

    item = window._item(0, "tork")
    item.setCheckState(0, app.Qt.Checked)
    settle(window)
    window.open_chart(source, "scatter", devir, tork)
    settle(window)
    chart = window.charts[-1]
    window.toggle_linked()
    window.select(1.0)
    assert window.markers[window.plot].value() == 1.0
    assert chart.marker.getData()[0][0] == pytest.approx(1700)
    window.add_panel()
    assert len(window.markers) == 2
    window.toggle_linked()
    assert not window.markers and not len(chart.marker.getData()[0])

    folder = tmp_path / "gelen"
    folder.mkdir()
    watcher = tools.FolderWatcher(window, folder)
    (folder / "yeni.csv").write_text("time;a\n0;1\n1;2\n", encoding="utf-8")
    watcher.poll()
    assert len(window.sources) == 1  # ilk yoklamada boyut henüz doğrulanmadı
    watcher.poll()
    settle(window)
    watcher.poll()
    settle(window)
    watcher.stop()
    assert [s.path.name for s in window.sources] == ["veri.csv", "yeni.csv"]

    monkeypatch.setattr(window, "open_files", lambda paths: None)
    assert tools.catalog_window(window, catalog.scan(folder)).table.rowCount() == 1


def test_combustion_window_and_library_apply(window, tmp_path):
    engine, angle, pressure = synthetic_cycles(2)
    continuous = np.arange(len(angle)) * 0.5 - 360
    savemat(tmp_path / "c.mat", {"aci": continuous, "p": pressure})
    window.add_source(core.open_file(tmp_path / "c.mat"))
    source = window.sources[0]
    tools.show_combustion(window, source, source.channels[1], source.channels[0], engine)
    settle(window)
    assert not window.errors, window.errors
    assert window.charts[-1].table.rowCount() == 2 + 3

    (tmp_path / "h.formulas.json").write_text('[{"name": "iki", "formula": "[p]*2", "unit": ""}]', encoding="utf-8")
    tools.open_library_item(window, tmp_path / "h.formulas.json")
    settle(window)
    assert source.channels[-1].name == "iki" and not window.errors


def test_theme_and_palette(window, tmp_path):
    window.add_source(core.open_auto(data_file(tmp_path, 50)))
    window._item(0, "tork").setCheckState(0, app.Qt.Checked)
    settle(window)
    pen = next(iter(window.curves.values()))[1].opts["pen"]
    assert pen.color().name().upper() == report.PALETTE[0]
    instance = QApplication.instance()
    style, palette = instance.style().objectName(), instance.palette()
    config = app.pg.getConfigOption("background"), app.pg.getConfigOption("foreground")
    app.apply_theme(instance, "dark")
    assert instance.palette().window().color().name() == "#2b2b2b"
    instance.setStyle(style)
    instance.setPalette(palette)
    app.pg.setConfigOptions(background=config[0], foreground=config[1])
