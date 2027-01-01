"""Kullanıcı scriptleri. Tam Python yetkisiyle çalışır: yalnız kullanıcı "Çalıştır" deyince."""

import traceback

import numpy as np

from . import core
from .i18n import tr

HELP = """# Kullanılabilenler: np, files (dosya adları)
# x, y = channel("Devir")            kanal verisi (file=1: ikinci dosya)
# add("Yeni", y * 2, unit="1/min")   yeni kanal ekler (x verilmezse ilk kanalınki)
# print(y.mean())
"""


def run(code, sources):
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
        exec(compile(code, "<script>", "exec"), namespace)
    except Exception:
        output.append(traceback.format_exc(limit=-3))
        added = []  # yarım sonuç eklenmez
    return "".join(output), added
