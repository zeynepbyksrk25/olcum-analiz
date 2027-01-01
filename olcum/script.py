"""Kullanıcı scriptleri. Tam Python yetkisiyle çalışır: yalnız kullanıcı "Çalıştır" deyince."""

import bdb
import traceback

import numpy as np

from . import core
from .i18n import tr

HELP = """# Kullanılabilenler: np, files (dosya adları)
# x, y = channel("Devir")            kanal verisi (file=1: ikinci dosya)
# add("Yeni", y * 2, unit="1/min")   yeni kanal ekler (x verilmezse ilk kanalınki)
# print(y.mean())
"""


class Debugger(bdb.Bdb):
    """Durma satırlarında ve adım adım ilerlerken pause(satır, değişkenler) çağırır.

    pause "step", "continue" veya "stop" döndürür.
    """

    def __init__(self, breakpoints, pause, watches=()):
        super().__init__()
        self.lines, self.pause, self.watches = set(breakpoints), pause, watches
        self.stepping = self.stopped = False

    def user_line(self, frame):
        if frame.f_code.co_filename != "<script>" or not (self.stepping or frame.f_lineno in self.lines):
            return
        values = {k: _short(v) for k, v in frame.f_locals.items() if not k.startswith("__") and k not in _API}
        for expression in self.watches:  # kullanıcının kendi izleme ifadeleri
            try:
                values[expression] = _short(eval(expression, frame.f_globals, frame.f_locals))
            except Exception as e:
                values[expression] = f"! {e}"
        action = self.pause(frame.f_lineno, values)
        if action == "stop":
            self.stopped = True  # quitting her çalıştırma sonunda True olur
            self.set_quit()
        self.stepping = action == "step"


def _short(value):
    text = repr(value)
    return text if len(text) <= 200 else text[:197] + "..."


_API = ("np", "files", "channel", "add", "print")


def run(code, sources, debugger=None):
    """(çıktı metni, eklenecek kanallar) döndürür. Kaynakları değiştirmez."""
    output, added, last_x = [], [], {}

    def channel(name, file=0):
        source = sources[file]
        x, y = core.read(source, core.find_channel(source, name))
        last_x.setdefault(file, x)
        return x.copy(), y.copy()

    def add(name, y, x=None, unit="", file=0):
        sources[file]  # olmayan dosya numarası burada hata verir
        x = last_x.get(file) if x is None else x
        y = np.asarray(y, dtype=np.float64)
        if x is None or y.ndim != 1 or len(x) != len(y):
            raise ValueError(tr("add(): y tek boyutlu ve x ile aynı uzunlukta olmalı."))
        added.append((file, str(name), np.asarray(x, dtype=np.float64), y, str(unit)))

    def echo(*args, sep=" ", end="\n"):
        output.append(sep.join(map(str, args)) + end)

    namespace = {"np": np, "files": [s.path.name for s in sources], "channel": channel, "add": add, "print": echo}
    try:
        compiled = compile(code, "<script>", "exec")
        if debugger:
            debugger.run(compiled, namespace)
            if debugger.stopped:
                output.append(tr("Durduruldu.") + "\n")
                added = []
        else:
            exec(compiled, namespace)
    except Exception:
        output.append(traceback.format_exc(limit=-3))
        added = []  # yarım sonuç eklenmez
    return "".join(output), added
