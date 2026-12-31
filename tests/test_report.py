import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from olcum import app, core, layout, report, script


def write(path, rpm=3000):
    path.write_text(f"t;n;M\n0;{rpm};100\n1;{rpm};110\n")
    return path


def window_with(*paths):
    QApplication.instance() or QApplication([])
    window = app.MainWindow()
    window.errors = []
    window.show_error = window.errors.append
    for path in paths:
        window.add_source(core.CsvSource(path, core.CsvOptions(), "t"))
    return window


def settle(window):
    while True:
        window.worker.wait()
        worker = window.worker
        QApplication.processEvents()
        if window.worker is worker:
            return


def test_layout_round_trip_report_and_batch(tmp_path):
    window = window_with(write(tmp_path / "a.csv"))
    window.add_formula(0, "P", "2*pi*[n]*[M]*q(1, 'N*m/min')", "kW")
    settle(window)
    window.add_panel()
    window.tree.topLevelItem(0).child(2).setCheckState(0, Qt.Checked)
    settle(window)
    saved = tmp_path / "d.layout.json"
    window.save_layout(saved)
    data = layout.load(saved)
    assert data["plots"] == [["P"], ["M"]] and data["x_name"] == "t"

    other = window_with(write(tmp_path / "b.csv", 1500))
    other.apply_layout(saved)
    settle(other)
    assert not other.errors and len(other.plots) == 2 and len(other.curves) == 2
    assert other.layout_data()["plots"] == data["plots"]
    for suffix in ("pdf", "png", "svg"):
        other.save_report(str(tmp_path / f"r.{suffix}"))
        settle(other)
        assert (tmp_path / f"r.{suffix}").stat().st_size > 1000
    other.remove_panel()
    assert len(other.plots) == 1 and len(other.curves) == 1

    data_dir = tmp_path / "in"
    data_dir.mkdir()
    write(data_dir / "1.csv")
    write(data_dir / "2.csv", 2000)
    (data_dir / "bozuk.csv").write_text("t;n;M\n1;2\n")
    (data_dir / "eksik.csv").write_text("t;n\n0;1\n")
    out = tmp_path / "out"
    assert app.parse_args(["--batch", "x", "--layout", "y", "--out", "z"])[0].batch == "x"
    count, errors = report.batch(data_dir, data, out)
    assert count == 2
    assert sorted(p.name for p in out.glob("*.pdf")) == ["1.csv.pdf", "2.csv.pdf"]
    log = (out / "rapor_gunlugu.txt").read_text(encoding="utf-8")
    assert "bozuk.csv: HATA" in log and "eksik.csv" in log and errors
    window.close()
    other.close()


def test_invalid_layout_is_rejected(tmp_path):
    path = tmp_path / "x.json"
    for content in ("{", "[]", '{"version": 1}', '{"version": 9}'):
        path.write_text(content)
        with pytest.raises(ValueError):
            layout.load(path)


def test_script_adds_channel_and_reports_errors(tmp_path):
    window = window_with(write(tmp_path / "a.csv"))
    text, added = script.run('x, y = channel("M")\nadd("M2", y * 2, unit="N*m")\nprint(y.mean())', window.sources)
    assert text == "105.0\n"
    assert "Eklendi: M2" in window.add_script_channels(added)
    assert list(core.read(window.sources[0], core.find_channel(window.sources[0], "M2"))[1]) == [200, 220]
    text, added = script.run('x, y = channel("M")\nadd("Z", y)\n1/0', window.sources)
    assert "ZeroDivisionError" in text and not added
    window.close()


def test_envelope_keeps_peaks():
    y = np.zeros(1_000_000)
    y[123_456], y[500_000] = 9, np.nan
    x, small = report.envelope(np.arange(len(y), dtype=float), y)
    assert len(small) == 2 * report.BUCKETS == len(x) and small.max() == 9 and np.isfinite(small).all()
