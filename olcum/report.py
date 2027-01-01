"""PDF/PNG/SVG rapor ve toplu işlem. Arayüz olmadan da çalışır."""

from datetime import datetime
from pathlib import Path

import numpy as np

from . import core, layout
from .i18n import tr

BUCKETS = 3000


def envelope(x, y):
    """Uzun sinyali dilim başına min/max'a indirir; tepeler kaybolmaz, NaN yok sayılır."""
    if len(y) <= 2 * BUCKETS or not np.all(np.diff(x) >= 0):
        return x, y
    starts = np.linspace(0, len(y), BUCKETS + 1).astype(int)[:-1]
    low, high = np.fmin.reduceat(y, starts), np.fmax.reduceat(y, starts)
    return np.repeat(x[starts], 2), np.column_stack([low, high]).ravel()


def render(panels, path, sources, settings=None):
    """panels: panel başına (etiket, x, y[, sağ_eksen[, stil]]) listesi. Biçim dosya uzantısından gelir."""
    from matplotlib.figure import Figure  # yavaş yüklenir

    settings = list(settings or [])
    settings += [{}] * (len(panels) - len(settings))
    used = [(p, s) for p, s in zip(panels, settings) if p]
    panels, settings = [p for p, _ in used], [s for _, s in used]
    if not panels:
        raise ValueError(tr("Raporda çizilecek kanal yok."))
    figure = Figure(figsize=(11.69, max(8.27, 3 * len(panels))), layout="constrained")
    axes = figure.subplots(len(panels), 1, sharex=True, squeeze=False)[:, 0]
    for axis, panel, options in zip(axes, panels, settings):
        twin, handles = None, []
        for number, (label, x, y, *extra) in enumerate(panel):
            right, style = [*extra, None, None][:2]
            x, y = envelope(x, y)
            target = axis
            if right:
                target = twin = twin or axis.twinx()
            color, line, width = style or (f"C{number % 10}", "solid", 1)
            line = {"solid": "-", "dash": "--", "dot": ":"}[line]
            handles += target.plot(x, y, linewidth=0.8 * float(width), linestyle=line, label=label, color=color)
        _decorate(axis, options)
        axis.grid(alpha=0.3)
        (twin or axis).legend(handles=handles, loc="upper right", fontsize=8)
    lines = [tr("Kaynak: {path}", path=s.path) for s in sources]
    lines += [f"{n} = {t}" + (f" [{u}]" if u else "") for s in sources for n, (t, u) in s.formulas.items()]
    lines.append(tr("Oluşturma: {time}", time=f"{datetime.now():%Y-%m-%d %H:%M}"))
    # "$" matplotlib'de formül başlatır, kaçırılır.
    figure.suptitle("\n".join(dict.fromkeys(lines)).replace("$", r"\$"), fontsize=7, x=0.01, ha="left")
    figure.savefig(path, dpi=150)


def _plain(text):
    return text.replace("$", r"\$")  # "$" matplotlib'de formül başlatır


def _decorate(axis, options):
    axis.set_title(_plain(options.get("title", "")), fontsize=9)
    axis.set_ylabel(_plain(options.get("ylabel", "")))
    for value, text in options.get("limits", []):
        axis.axhline(value, color="red", linestyle="--", linewidth=0.8)
        axis.annotate(_plain(text), (0.01, value), xycoords=("axes fraction", "data"), color="red", fontsize=7)
    for x, y, text in options.get("notes", []):
        axis.text(x, y, _plain(text), fontsize=8)
    axis.set_ylim(bottom=options.get("ymin"), top=options.get("ymax"))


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
    suffixes = core.MDF_SUFFIXES | core.TABLE_SUFFIXES
    files = sorted(
        p for p in Path(folder).iterdir()
        if p.is_file() and p.suffix.lower() in suffixes and p.name != "rapor_gunlugu.txt" and not p.name.startswith("~$")  # Excel kilit dosyası
    
    )
    log, errors, count = [], [], 0
    for path in files:
        source = None
        try:
            source = layout.open_source(path, data, channel_map)
            panels, problems = layout.apply(source, data)
            right, styles = data.get("right", []), data.get("styles", [])
            curves = [
                [(label(source, c), *core.read(source, c), c.label in (right[i] if i < len(right) else []),
                  (styles[i] if i < len(styles) else {}).get(c.label))
                 for c in panel]
                for i, panel in enumerate(panels)
            ]
            render(curves, out / f"{path.name}.pdf", [source], data.get("panels"))
            count += 1
            errors += [f"{path.name}: {p}" for p in problems]
            log.append(f"{path.name}: {tr('eksikli rapor') if problems else tr('tamam')}")
            log += [f"    {p}" for p in problems]
        except Exception as e:  # tek dosyanın her hatası günlüğe gider, işlem sürer
            errors.append(f"{path.name}: {e}")
            log.append(f"{path.name}: " + tr("HATA: {e}", e=e))
        finally:
            if source:
                source.close()
    if not files:
        errors.append(tr("Klasörde ölçüm dosyası yok."))
        log.append(errors[-1])
    (out / "rapor_gunlugu.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
    return count, errors
