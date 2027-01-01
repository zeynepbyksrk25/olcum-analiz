import ast
import os
import re
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from olcum import app, core, formula, i18n, layout, script
from olcum.dialogs import ChartDialog

PACKAGE = Path(core.__file__).parent


def test_every_ui_text_has_english():
    used = {script.HELP, "bulunamadı", *(t[0] for t in formula.TEMPLATES), *(k[0] for k in ChartDialog.KINDS),
            *core.stats(*[core.np.arange(3.0)] * 2)}
    for path in PACKAGE.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef))
                      and n.body and isinstance(n.body[0], ast.Expr)}
        wrapped = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr" and node.args:
                if isinstance(node.args[0], ast.Constant):
                    used.add(node.args[0].value)
                    wrapped.add(id(node.args[0]))
        if path.name == "i18n.py":
            continue
        # Türkçe harfli, tr() dışında kalan metin: yalnız veri kimlikleri ve tablodan çevrilen sabitler olabilir
        for node in ast.walk(tree):
            if (isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in wrapped | docstrings
                    and re.search("[çğışöüÇĞİŞÖÜ]", node.value)):
                assert node.value in i18n.EN or node.value in ("süre", "°CA", "Satır")  # "Satır": dışa aktarılan sütun adı, veri kimliği, (path.name, node.value)
    missing = used - set(i18n.EN)
    assert not missing, missing
    for turkish, english in i18n.EN.items():
        assert set(re.findall(r"\{(\w+)", turkish)) == set(re.findall(r"\{(\w+)", english)) or turkish == script.HELP, turkish


def test_english_window_and_language_setting(monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(i18n, "language", "tr")
    i18n.save("en")
    i18n.load()
    assert i18n.language == "en"
    window = app.MainWindow()
    titles = [a.text() for a in window.menuBar().actions()]
    assert titles == ["File", "Edit", "Graph", "Calculate", "Dil / Language"]
    assert window.tree.headerItem().text(0) == "Channel"
    assert window.docks[window.plot].windowTitle() == "Panel 1"
    with pytest.raises(ValueError, match="at least one"):
        formula.parse("1+1")
    window.close()


def settle(window):
    while True:
        worker = window.worker
        worker.wait()
        QApplication.processEvents()
        if window.worker is worker:
            return


def test_drop_move_and_undo(tmp_path):
    QApplication.instance() or QApplication([])
    path = tmp_path / "a.csv"
    path.write_text("t;a;b\n0;1;10\n1;2;20\n")
    window = app.MainWindow()
    window.show_error = pytest.fail
    window.add_source(core.CsvSource(path, core.CsvOptions(), "t"))
    window.resize(1000, 700)
    window.show()
    a, b = (window.tree.topLevelItem(0).child(i) for i in (1, 2))

    def view():
        return [sorted(curve.name().split()[0] for plot, curve in window.curves.values() if plot is p)
                for p in window.plots]

    def step(action):
        action()
        settle(window)
        return view()

    first = window.plot
    window.drop_channels(first, [a, b])
    settle(window)
    assert view() == [["a", "b"]] and a.checkState(0) == b.checkState(0) == Qt.Checked
    window.add_panel()
    second = window.plot
    window.drop_channels(second, [b])  # başka panelden taşınır
    settle(window)
    assert view() == [["a"], ["b"]]
    window.remove_panel(second)
    assert view() == [["a"]] and b.checkState(0) == Qt.Unchecked

    assert step(window.undo) == [["a"], ["b"]] and b.checkState(0) == Qt.Checked
    assert step(window.undo) == [["a", "b"], []]
    assert step(window.undo) == [["a", "b"]]
    assert step(window.undo) == [[]] and a.checkState(0) == Qt.Unchecked
    assert not window.undo_stack
    for _ in range(4):
        step(window.redo)
    assert view() == [["a"]]
    step(window.undo)
    a.setCheckState(0, Qt.Unchecked)  # yeni değişiklik yinele geçmişini siler
    assert not window.redo_stack
    window.close()


def test_panel_arrangement_saved_in_layout(tmp_path):
    QApplication.instance() or QApplication([])
    path = tmp_path / "a.csv"
    path.write_text("t;a;b\n0;1;10\n1;2;20\n")

    def make():
        window = app.MainWindow()
        window.show_error = pytest.fail
        window.add_source(core.CsvSource(path, core.CsvOptions(), "t"))
        window.resize(1200, 700)
        window.show()
        QApplication.processEvents()
        return window

    window = make()
    items = window.tree.topLevelItem(0)
    window.drop_channels(window.plot, [items.child(1)])
    settle(window)
    window.add_panel()
    window.drop_channels(window.plot, [items.child(2)])
    settle(window)
    # yan yana: ikinci paneli birincinin soluna koy
    window.panel_area.splitDockWidget(window.docks[window.plots[1]], window.docks[window.plots[0]], Qt.Horizontal)
    QApplication.processEvents()
    saved = tmp_path / "d.layout.json"
    window.save_layout(saved)
    assert layout.load(saved)["plots"] == [["b"], ["a"]]

    other = make()
    other.apply_layout(saved)
    settle(other)
    left, right = (other.docks[p] for p in other.plots)
    assert left.x() < right.x() and left.y() == right.y()
    for _ in range(2):
        QApplication.processEvents()
        other.grab()
    first, second = (p.viewRange()[0] for p in other.plots)
    assert first == pytest.approx(second) and first[0] <= 0 and first[1] >= 1
    other.plots[0].setXRange(0.2, 0.4, padding=0)
    assert other.plots[1].viewRange()[0] == pytest.approx([0.2, 0.4])
    window.close()
    other.close()
