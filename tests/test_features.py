import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from openpyxl import Workbook
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from olcum import app, core, layout, report

T = np.arange(1000) / 100  # 100 Hz


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "a.csv"
    signal = np.sin(2 * np.pi * 0.5 * T) + np.sin(2 * np.pi * 20 * T)
    path.write_text("t;s;n\ns;bar;rpm\n" + "".join(f"{t};{v};{1000 + i}\n" for i, (t, v) in enumerate(zip(T, signal))))
    return core.CsvSource(path, core.CsvOptions(decimal=".", unit_row=True), "t")


def values(source, name, text, unit=""):
    return core.read(source, core.calculate(source, name, text, unit))[1]


def test_filters_keep_the_right_frequency(source):
    slow, fast = np.sin(2 * np.pi * 0.5 * T), np.sin(2 * np.pi * 20 * T)
    middle = slice(150, -150)
    for name, text, expected in (("l", "lowpass([s], 3)", slow), ("h", "highpass([s], 5)", fast),
                                 ("b", "bandpass([s], 10, 30)", fast)):
        assert np.abs(values(source, name, text) - expected)[middle].max() < 0.02, text
    assert core.find_channel(source, "l").unit == "bar"
    for bad in ("lowpass([s], 60)", "lowpass([s], [n])", "bandpass([s], 30, 10)"):
        with pytest.raises(ValueError):
            values(source, "x", bad)


def test_moving_window_and_keep(source):
    average = values(source, "a", "movavg([n], 5)")
    assert average[0] == 1001 and average[500] == 1500 and average[-1] == 1998
    assert values(source, "d", "movstd([n], 3)")[500] == pytest.approx(np.std([1, 2, 3]))
    kept = values(source, "k", "keep([s], ([t] >= q(2, 's')) & ([t] < q(3, 's')))")
    assert np.isfinite(kept).sum() == 100 and core.find_channel(source, "k").unit == "bar"
    assert np.isfinite(values(source, "w", "where([n] > q(1500, 'rpm'), [n], nan)")).sum() == 499
    with pytest.raises(ValueError, match="düz sayıyla"):
        values(source, "z", "[t] < 2")


def test_statistics():
    result = core.stats(np.arange(5.0), np.array([1, 2, 3, np.nan, 100.0]), 0, 3)
    assert (result["min"], result["maks"], result["ortalama"], result["adet"]) == (1, 3, 2, 3)
    assert core.stats(np.arange(2.0), np.arange(2.0), 5, 6) is None


@pytest.mark.parametrize("suffix", [".csv", ".xlsx", ".parquet"])
def test_export_round_trip(source, tmp_path, suffix):
    core.calculate(source, "k", "keep([s], [t] < q(1, 's'))")
    path = tmp_path / f"out{suffix}"
    core.export(source, [core.find_channel(source, "t"), core.find_channel(source, "k")], path)
    options = core.guess_options(path)
    options.unit_row = suffix != ".parquet"
    again = core.CsvSource(path, options, "t")
    assert [(c.name, c.unit) for c in again.channels] == [("t", "s"), ("k", "bar")]
    x, y = again.read(again.channels[1])
    assert np.allclose(x, T) and np.isfinite(y).sum() == 100
    with pytest.raises(ValueError, match="üzerine"):
        core.export(source, [core.find_channel(source, "k")], source.path)


def test_excel_dates_and_bad_row(tmp_path):
    from datetime import datetime, timedelta

    book = Workbook()
    sheet = book.create_sheet("veri")
    sheet.append(["zaman", "v"])
    for i in range(3):
        sheet.append([datetime(2026, 1, 1) + timedelta(seconds=2 * i), i])
    path = tmp_path / "a.xlsx"
    book.save(path)
    found = core.CsvSource(path, core.CsvOptions(sheet="veri"), "zaman")
    assert list(found.read(found.channels[1])[0]) == [0, 2, 4]
    for i in range(50_000):  # tür ilk parçadan alınır, sonraki parçadaki metin reddedilir
        sheet.append([datetime(2026, 1, 1), i])
    sheet.append([datetime(2026, 1, 1), "bozuk"])
    book.save(path)
    with pytest.raises(ValueError, match="Satır 50005, 'v'"):
        core.CsvSource(path, core.CsvOptions(sheet="veri"))
    assert not list(core.cache_dir().glob("*.part"))


def settle(window):
    while True:
        worker = window.worker
        worker.wait()
        QApplication.processEvents()
        if window.worker is worker:
            return


def make_window(source):
    QApplication.instance() or QApplication([])
    window = app.MainWindow()
    window.errors = []
    window.show_error = window.errors.append
    window.add_source(source)
    for i in (1, 2):
        window.tree.topLevelItem(0).child(i).setCheckState(0, Qt.Checked)
        settle(window)
    return window


def test_right_axis_cursors_charts_and_session(source, tmp_path):
    window = make_window(source)
    window.tree.setCurrentItem(window.tree.topLevelItem(0).child(2))
    window.toggle_right_axis()
    window.resize(1000, 600)
    window.show()
    QApplication.processEvents()
    window.grab()
    low, high = window.plot.right_view.viewRange()[1]
    assert low <= 1000 and 1999 <= high < 2500
    assert window.layout_data()["right"] == [["n"]]
    window.save_report(str(tmp_path / "r.png"))
    settle(window)

    window.toggle_cursors()
    window.move_cursor(0, 1.0)
    window.move_cursor(1, 2.0)
    rows = {window.readout.topLevelItem(i).text(0): window.readout.topLevelItem(i).text(3)
            for i in range(window.readout.topLevelItemCount())}
    assert rows["X"] == "1" and rows["n [rpm] – a.csv"] == "100"
    window.add_panel()
    assert len(window.cursor_lines) == 2
    window.remove_panel()
    window.toggle_cursors()
    assert not window.cursor_lines

    channels = window.sources[0].channels
    for kind in ("scatter", "line", "histogram"):
        window.open_chart(window.sources[0], kind, channels[1], channels[2])
        settle(window)
    assert len(window.charts) == 3

    window.add_formula(0, "k", "[n]*2", "")
    settle(window)
    window.autosave_path = tmp_path / "oturum.json"
    window.autosave()
    saved = window.session_data()
    saved.pop("dock")  # boyutlar gösterilmeyen pencerede farklı olabilir
    assert window.autosave_path.exists() and not window.errors

    restored = app.MainWindow()
    restored.errors = []
    restored.show_error = restored.errors.append
    restored.restore_session(layout.json.loads(window.autosave_path.read_text(encoding="utf-8")))
    settle(restored)
    again = restored.session_data()
    again.pop("dock")
    assert not restored.errors and again == saved
    window.close()
    assert not (tmp_path / "oturum.json").exists()
    restored.close()


def test_batch_reads_excel_and_skips_lock_files(source, tmp_path):
    folder = tmp_path / "in"
    folder.mkdir()
    core.export(source, [core.find_channel(source, "n")], folder / "b.parquet")
    (folder / "~$x.xlsx").write_text("kilit")
    data = {"version": 1, "csv": None, "x_name": "t", "formulas": [], "plots": [["n"]], "right": [["n"]]}
    assert report.batch(folder, data, tmp_path / "out") == (1, [])
