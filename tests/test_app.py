import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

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


def test_mapping_then_formula(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("APPDATA", str(tmp_path))
    qt = QApplication.instance() or QApplication([])
    path = tmp_path / "a.csv"
    path.write_text("t;n;M\n0;3000;100\n1;3000;100\n")
    window = app.MainWindow()
    errors = []
    window.show_error = errors.append
    window.add_source(core.CsvSource(path, core.CsvOptions(), "t"))
    for name, alias, unit in (("n", "Devir", "rpm"), ("M", "Tork", "Nm")):
        window.set_mapping(name, "alias", alias)
        window.set_mapping(name, "unit", unit)
    root = window.tree.topLevelItem(0)
    assert (root.child(1).text(0), root.child(1).text(1)) == ("Devir", "rpm")
    window.set_mapping("n", "unit", "Hz")
    assert root.child(1).text(1) == "Hz"
    window.set_mapping("n", "unit", "rpm")
    window.add_formula(0, "Güç", "2*pi*[Devir]*[Tork]", "kW")
    for _ in range(2):  # hesap, ardından grafik için okuma
        window.worker.wait()
        qt.processEvents()
    assert not errors and len(window.curves) == 1 and root.childCount() == 4
    window.close()


def test_file_unit_survives_mapping(tmp_path):
    QApplication.instance() or QApplication([])
    path = tmp_path / "a.csv"
    path.write_text("t;n\ns;Hz\n0;1\n")
    window = app.MainWindow()
    window.add_source(core.CsvSource(path, core.CsvOptions(unit_row=True), "t"))
    window.set_mapping("n", "unit", "Hz")
    window.set_mapping("n", "unit", "rpm")
    assert window.tree.topLevelItem(0).child(1).text(1) == "Hz"
    window.close()
