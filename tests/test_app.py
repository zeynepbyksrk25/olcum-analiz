import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from olcum import app, core


def test_check_channel_draws_curve(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    qt = QApplication.instance() or QApplication([])
    path = tmp_path / "a.csv"
    path.write_text("t;v;s\n0;1;x\n1;2;y\n")
    window = app.MainWindow()
    errors = []
    window.show_error = errors.append
    window.add_source(core.CsvSource(path, core.CsvOptions(), "t"))
    root = window.tree.topLevelItem(0)

    def check(i, state=Qt.Checked):
        root.child(i).setCheckState(0, state)
        if window.worker:
            window.worker.wait()
        qt.processEvents()

    check(1)
    assert len(window.curves) == 1 and window.tree.isEnabled()
    check(2)  # metin sütunu: hata gösterilir, işaret geri alınır
    assert errors and root.child(2).checkState(0) == Qt.Unchecked
    check(1, Qt.Unchecked)
    assert not window.curves
    window.plot.setXRange(0.4, 0.5)
    check(1)  # yeni kanal zoom sonrası tüm veriyi gösterir
    window.grab()  # görünüm aralığı çizimde güncellenir
    low, high = window.plot.viewRange()[0]
    assert low <= 0 and high >= 1
    window.close()


def test_autorange_restores_full_data_after_zoom():
    qt = QApplication.instance() or QApplication([])
    plot = app.pg.PlotWidget()
    plot.resize(800, 500)
    plot.show()
    x = np.arange(1e6)
    plot.addItem(app.Curve(x, np.sin(x / 1e5)))
    plot.setXRange(1000, 2000)
    plot.grab()
    plot.autoRange()
    qt.processEvents()
    low, high = plot.viewRange()[0]
    assert low <= 0 and high >= x[-1]
