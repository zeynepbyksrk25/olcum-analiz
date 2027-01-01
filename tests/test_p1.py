import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from asammdf import MDF, Signal
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from olcum import app, core, formula, layout, report
from olcum.dialogs import PanelDialog

STYLE = ["#00ff00", "dash", 2.0]
PANEL = {"title": "Güç $", "ylabel": "kW", "ymin": 0.0, "ymax": 50.0, "limits": [[40.0, "maks {x}"]],
         "notes": [[0.5, 20.0, "not"]]}


def settle(window):
    while True:
        worker = window.worker
        worker.wait()
        QApplication.processEvents()
        if window.worker is worker:
            return


def make_window(path):
    QApplication.instance() or QApplication([])
    window = app.MainWindow()
    window.show_error = pytest.fail
    window.add_source(core.CsvSource(path, core.CsvOptions(), "t"))
    window.resize(1000, 700)
    window.show()
    return window


@pytest.fixture
def csv_path(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("t;a;b\n0;1;10\n1;2;20\n2;3;30\n")
    return path


@pytest.mark.parametrize("method,expected", [("linear", [0, 5, 10]), ("previous", [0, 0, 10]),
                                             ("nearest", [0, 0, 10])])
def test_interpolation_methods(method, expected):
    base = np.array([0.0, 0.5, 1.0, 2.0])
    result = formula.align(base, np.array([0.0, 1.0]), np.array([0.0, 10.0]), "a", method)
    assert list(result[:3]) == expected and np.isnan(result[3])


def test_mdf_groups_description_and_interp(tmp_path):
    mdf = MDF(version="4.10")
    mdf.append([Signal(np.arange(5.0), np.arange(5) * 0.5, name="hizli", comment="<CNcomment><TX>Emme &amp; basınç</TX></CNcomment>")],
               acq_name="motor")
    mdf.append([Signal(np.array([1.0, 3.0]), np.array([0.0, 2.0]), name="vites")], comment="şanzıman")
    saved = mdf.save(tmp_path / "g.mf4")
    mdf.close()
    QApplication.instance() or QApplication([])
    window = app.MainWindow()
    window.show_error = pytest.fail
    window.add_source(core.MdfSource(saved))
    root = window.tree.topLevelItem(0)
    assert [root.child(i).text(0) for i in range(root.childCount())] == ["1. motor", "2. şanzıman"]
    window.search.setText("basınç")
    assert not root.child(0).isHidden() and root.child(1).isHidden()
    window.search.setText("")

    source = window.sources[0]
    window.set_mapping("vites", "interp", "previous")
    channel = core.calculate(source, "k", "[hizli] + [vites]")
    assert list(core.read(source, channel)[1]) == [1, 2, 3, 4, 7]
    window.drop_channels(window.plot, [i for i in window._items() if i.text(0) == "vites"])
    settle(window)
    window.set_mapping("vites", "interp", "")
    settle(window)
    assert len(window.curves) == 1
    assert list(core.read(source, channel)[1]) == [1, 2.5, 4, 5.5, 7]
    window.drop_channels(window.plot, list(window._items()))
    settle(window)
    assert len(window.curves) == 2  # "k" ağaca elle eklenmedi, yalnız dosya kanalları
    window.close()


def test_style_and_panel_settings_survive_layout_report_undo_session(csv_path, tmp_path):
    window = make_window(csv_path)
    window.drop_channels(window.plot, [window.tree.topLevelItem(0).child(1)])
    settle(window)
    key = (0, "a")
    window.set_style(key, STYLE)
    window.set_panel(window.plot, PANEL)
    assert window.plot.viewRange()[1] == pytest.approx([0, 50])
    assert window.curves[key][1].opts["pen"].color().name() == "#00ff00" and len(window.plot.extras) == 2

    saved = tmp_path / "d.layout.json"
    window.save_layout(saved)
    data = layout.load(saved)
    assert data["styles"] == [{"a": STYLE}] and data["panels"] == [PANEL]
    other = make_window(csv_path)
    other.apply_layout(saved)
    settle(other)
    assert other.styles[key] == STYLE and other.plot.settings == PANEL
    window.save_report(str(tmp_path / "r.png"))
    settle(window)
    assert (tmp_path / "r.png").stat().st_size > 1000
    assert report.batch(tmp_path, data, tmp_path / "out")[0] == 1

    window.undo()
    settle(window)
    assert window.plot.settings == {} and not window.plot.extras and window.styles[key] == STYLE
    window.undo()
    settle(window)
    assert key not in window.styles
    window.redo()
    settle(window)
    window.redo()
    settle(window)
    assert window.plot.settings == PANEL and window.styles[key] == STYLE

    session = window.session_data()
    restored = app.MainWindow()
    restored.show_error = pytest.fail
    restored.restore_session(session)
    settle(restored)
    assert restored.styles[key] == STYLE and restored.plot.settings == PANEL
    for w in (window, other, restored):
        w.close()


def test_bad_layout_settings_are_rejected(tmp_path):
    base = {"version": 1, "csv": None, "x_name": None, "formulas": [], "plots": [[]]}
    for bad in ({"panels": [{"ymin": float("inf")}]}, {"panels": [{"x": 1}]}, {"styles": [{"a": ["red", "solid", 1]}]}):
        layout.save({**base, **bad}, tmp_path / "x.json")
        with pytest.raises(ValueError):
            layout.load(tmp_path / "x.json")


def test_panel_dialog_parses_and_validates():
    QApplication.instance() or QApplication([])
    dialog = PanelDialog(PANEL)
    assert dialog.settings() == PANEL
    dialog.ymin.setText("60")
    dialog.accept()
    assert dialog.error.text()


def test_bar_table_and_single_value(csv_path):
    window = make_window(csv_path)
    window.drop_channels(window.plot, [window.tree.topLevelItem(0).child(i) for i in (1, 2)])
    settle(window)
    source = window.sources[0]
    t, a, b = source.channels
    for kind in ("bar", "table", "value"):
        window.open_chart(source, kind, b if kind == "value" else t, a)
        settle(window)
    bar, table, value = window.charts
    model = table.view.model()
    assert (model.rowCount(), model.columnCount()) == (3, 3) and model.data(model.index(2, 2)) == "30"
    assert value.value.text() == "30"
    window.close()
