"""PDF/PNG/SVG rapor ve toplu işlem. Arayüz olmadan da çalışır."""

from datetime import datetime
from pathlib import Path

import numpy as np

from . import core, layout

BUCKETS = 3000


def envelope(x, y):
    """Uzun sinyali dilim başına min/max'a indirir; tepeler kaybolmaz, NaN yok sayılır."""
    if len(y) <= 2 * BUCKETS or not np.all(np.diff(x) >= 0):
        return x, y
    starts = np.linspace(0, len(y), BUCKETS + 1).astype(int)[:-1]
    low, high = np.fmin.reduceat(y, starts), np.fmax.reduceat(y, starts)
    return np.repeat(x[starts], 2), np.column_stack([low, high]).ravel()


def render(panels, path, sources):
    """panels: panel başına (etiket, x, y) listesi. Biçim dosya uzantısından gelir."""
    from matplotlib.figure import Figure  # yavaş yüklenir

    panels = [p for p in panels if p]
    if not panels:
        raise ValueError("Raporda çizilecek kanal yok.")
    figure = Figure(figsize=(11.69, max(8.27, 3 * len(panels))), layout="constrained")
    axes = figure.subplots(len(panels), 1, sharex=True, squeeze=False)[:, 0]
    for axis, panel in zip(axes, panels):
        for label, x, y in panel:
            x, y = envelope(x, y)
            axis.plot(x, y, linewidth=0.8, label=label)
        axis.grid(alpha=0.3)
        axis.legend(loc="upper right", fontsize=8)
    lines = [f"Kaynak: {s.path}" for s in sources]
    lines += [f"{n} = {t}" + (f" [{u}]" if u else "") for s in sources for n, (t, u) in s.formulas.items()]
    lines.append(f"Oluşturma: {datetime.now():%Y-%m-%d %H:%M}")
    # "$" matplotlib'de formül başlatır, kaçırılır.
    figure.suptitle("\n".join(dict.fromkeys(lines)).replace("$", r"\$"), fontsize=7, x=0.01, ha="left")
    figure.savefig(path, dpi=150)


def label(source, channel):
    unit = f" [{channel.unit}]" if channel.unit else ""
    return f"{channel.label}{unit} – {source.path.name}"


def batch(folder, data, out, channel_map=None):
    """Klasördeki her ölçüme layout'u uygular. Hatalı dosya diğerlerini durdurmaz.

    (üretilen rapor sayısı, hata satırları) döndürür; günlük çıktı klasörüne yazılır.
    """
    channel_map = channel_map or core.ChannelMap()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    suffixes = core.MDF_SUFFIXES | {".csv", ".txt"}
    files = sorted(
        p for p in Path(folder).iterdir()
        if p.is_file() and p.suffix.lower() in suffixes and p.name != "rapor_gunlugu.txt"
    )
    log, errors, count = [], [], 0
    for path in files:
        source = None
        try:
            source = layout.open_source(path, data, channel_map)
            panels, problems = layout.apply(source, data)
            curves = [[(label(source, c), *core.read(source, c)) for c in panel] for panel in panels]
            render(curves, out / f"{path.name}.pdf", [source])
            count += 1
            errors += [f"{path.name}: {p}" for p in problems]
            log.append(f"{path.name}: {'eksikli rapor' if problems else 'tamam'}")
            log += [f"    {p}" for p in problems]
        except Exception as e:  # tek dosyanın her hatası günlüğe gider, işlem sürer
            errors.append(f"{path.name}: {e}")
            log.append(f"{path.name}: HATA: {e}")
        finally:
            if source:
                source.close()
    if not files:
        errors.append("Klasörde ölçüm dosyası yok.")
        log.append(errors[-1])
    (out / "rapor_gunlugu.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
    return count, errors
