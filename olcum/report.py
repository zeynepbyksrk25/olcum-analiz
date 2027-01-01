"""PDF/PNG/SVG rapor ve toplu işlem. Arayüz olmadan da çalışır."""

import hashlib
import io
import os
from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from datetime import datetime
from pathlib import Path

import numpy as np

from . import __version__, core, i18n, layout
from .i18n import tr

BUCKETS = 3000
# Okabe-Ito: renk körlüğünde ayırt edilebilen palet
PALETTE = ("#E69F00", "#56B4E9", "#009E73", "#0072B2", "#D55E00", "#CC79A7", "#F0E442", "#999999")
OFFICE = (".pptx", ".docx", ".xlsx")


def envelope(x, y):
    """Uzun sinyali dilim başına min/max'a indirir; tepeler kaybolmaz, NaN yok sayılır."""
    if len(y) <= 2 * BUCKETS or not np.all(np.diff(x) >= 0):
        return x, y
    starts = np.linspace(0, len(y), BUCKETS + 1).astype(int)[:-1]
    low, high = np.fmin.reduceat(y, starts), np.fmax.reduceat(y, starts)
    return np.repeat(x[starts], 2), np.column_stack([low, high]).ravel()


def render(panels, path, sources, settings=None, template=None):
    """panels: panel başına (etiket, x, y[, sağ_eksen[, stil]]) listesi. Biçim dosya uzantısından gelir."""
    from matplotlib.figure import Figure  # yavaş yüklenir

    settings = list(settings or [])
    settings += [{}] * (len(panels) - len(settings))
    used = [(p, s) for p, s in zip(panels, settings) if p]
    panels, settings = [p for p, _ in used], [s for _, s in used]
    if not panels:
        raise ValueError(tr("Raporda çizilecek kanal yok."))
    template = template or {}
    height = max(8.27, 3 * len(panels))
    figure = Figure(figsize=(11.69, height), layout="constrained")
    body = figure
    if template:
        head, body = figure.subfigures(2, 1, height_ratios=[1, height - 1])
        _title_block(head, template)
    axes = body.subplots(len(panels), 1, sharex=True, squeeze=False)[:, 0]
    for axis, panel, options in zip(axes, panels, settings):
        twin, handles = None, []
        for number, (label, x, y, *extra) in enumerate(panel):
            right, style = [*extra, None, None][:2]
            x, y = envelope(x, y)
            target = axis
            if right:
                target = twin = twin or axis.twinx()
            color, line, width = style or (PALETTE[number % len(PALETTE)], "solid", 1)
            line = {"solid": "-", "dash": "--", "dot": ":"}[line]
            handles += target.plot(x, y, linewidth=0.8 * float(width), linestyle=line, label=label, color=color)
        _decorate(axis, options)
        axis.grid(alpha=0.3)
        (twin or axis).legend(handles=handles, loc="upper right", fontsize=8)
    lines = provenance(sources)
    # "$" matplotlib'de formül başlatır, kaçırılır.
    body.suptitle(_plain("\n".join(lines)), fontsize=7, x=0.01, ha="left")
    if Path(path).suffix.lower() in OFFICE:
        image = io.BytesIO()
        figure.savefig(image, format="png", dpi=150)
        _office(Path(path), image, lines, template, panels)
    else:
        figure.savefig(path, dpi=150)


def calc_version(source):
    """Formül metinleri değişince değişen kısa özet."""
    text = "\n".join(f"{n}={t}|{u}" for n, (t, u) in source.formulas.items())
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def provenance(sources):
    """Raporun izlenebilirlik satırları: kaynak, hesaplar, hesap sürümü, oluşturma tarihi."""
    lines = []
    for s in sources:
        changed = f"{datetime.fromtimestamp(s.path.stat().st_mtime):%Y-%m-%d %H:%M}" if s.path.exists() else "?"
        lines.append(tr("Kaynak: {path}", path=s.path) + f" ({changed})")
    lines += [f"{n} = {t}" + (f" [{u}]" if u else "") for s in sources for n, (t, u) in s.formulas.items()]
    lines += [tr("Hesap sürümü: {v}", v=calc_version(s)) + f" – {s.path.name}" for s in sources if s.formulas]
    lines.append(tr("Oluşturma: {time}", time=f"{datetime.now():%Y-%m-%d %H:%M}") + f" – olcum-analiz {__version__}")
    return list(dict.fromkeys(lines))


def _heading(template):
    text = [template.get("company", ""), template.get("title", "")]
    return [t for t in text if t], [f"{k}: {v}" for k, v in template.get("fields", {}).items()]


def _title_block(figure, template):
    main, fields = _heading(template)
    figure.text(0.5, 0.6, _plain(" – ".join(main)), ha="center", fontsize=14, weight="bold")
    figure.text(0.5, 0.15, _plain("    ".join(fields)), ha="center", fontsize=9)
    if logo := template.get("logo"):
        from matplotlib.image import imread

        axis = figure.add_axes((0.01, 0.05, 0.12, 0.9))
        axis.imshow(imread(logo))
        axis.axis("off")


def _office(path, image, lines, template, panels):
    main, fields = _heading(template)
    title = " – ".join(main) or tr("Ölçüm raporu")
    image.seek(0)
    suffix = path.suffix.lower()
    if suffix == ".pptx":
        from pptx import Presentation
        from pptx.util import Inches, Pt

        deck = Presentation()
        deck.slide_width, deck.slide_height = Inches(13.33), Inches(7.5)
        slide = deck.slides.add_slide(deck.slide_layouts[5])  # yalnız başlık
        slide.shapes.title.text = title
        slide.shapes.title.left, slide.shapes.title.top = Inches(0.3), Inches(0.1)
        slide.shapes.title.width, slide.shapes.title.height = Inches(12.7), Inches(0.8)
        picture = slide.shapes.add_picture(image, Inches(0.3), Inches(1.0), height=Inches(5.6))
        picture.left = (deck.slide_width - picture.width) // 2
        frame = slide.shapes.add_textbox(Inches(0.3), Inches(6.65), Inches(12.7), Inches(0.8)).text_frame
        frame.word_wrap = True
        frame.text = " | ".join(fields + lines)
        frame.paragraphs[0].font.size = Pt(8)
        deck.save(path)
    elif suffix == ".docx":
        from docx import Document
        from docx.shared import Inches

        document = Document()
        document.add_heading(title, 1)
        for line in fields:
            document.add_paragraph(line)
        document.add_picture(image, width=Inches(6.2))
        for line in lines:
            document.add_paragraph(line, style="List Bullet")
        document.save(path)
    else:
        from openpyxl import Workbook
        from openpyxl.drawing.image import Image

        book = Workbook()
        sheet = book.active
        sheet.title = "Rapor"
        for line in [title, *fields, *lines]:
            sheet.append([line])
            sheet.cell(sheet.max_row, 1).data_type = "s"  # "=" ile başlayan metin formül sayılmasın
        sheet.add_image(Image(image), f"A{sheet.max_row + 2}")
        for number, (label, x, y, *_) in enumerate((c for p in panels for c in p), 1):
            data = book.create_sheet(f"Veri {number}")
            data.append(["X", label])
            limit = core.EXCEL_MAX_ROWS - 2
            if len(y) > limit:
                sheet.append([tr("{name}: Excel sınırı nedeniyle ilk {n} örnek yazıldı.", name=label, n=limit)])
            for a, b in zip(x[:limit].tolist(), y[:limit].tolist()):
                data.append([a if np.isfinite(a) else None, b if np.isfinite(b) else None])
        book.save(path)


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


def _one(path, data, out, channel_map, kind):
    """Tek dosyanın raporu: (üretildi mi, hata satırları, günlük satırları)."""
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
        render(curves, out / f"{path.name}{kind}", [source], data.get("panels"), data.get("template"))
        log = [f"{path.name}: {tr('eksikli rapor') if problems else tr('tamam')}", *(f"    {p}" for p in problems)]
        return True, [f"{path.name}: {p}" for p in problems], log
    except Exception as e:  # tek dosyanın her hatası günlüğe gider, işlem sürer
        return False, [f"{path.name}: {e}"], [f"{path.name}: " + tr("HATA: {e}", e=e)]
    finally:
        if source:
            source.close()


def _set_language(code):
    i18n.language = code


def batch(folder, data, out, channel_map=None, jobs=1, kind=".pdf"):
    """Klasördeki her ölçüme layout'u uygular. Hatalı dosya diğerlerini durdurmaz.

    jobs > 1 ise dosyalar ayrı süreçlerde işlenir. (üretilen rapor sayısı, hata satırları) döndürür.
    """
    channel_map = channel_map or core.ChannelMap()
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    suffixes = core.suffixes()
    files = sorted(
        p for p in Path(folder).iterdir()
        if p.is_file() and p.suffix.lower() in suffixes and p.name != "rapor_gunlugu.txt"
        and not p.name.endswith(".meta.json") and not p.name.startswith("~$")  # Excel kilit dosyası
    )
    arguments = (data, out, channel_map, kind)
    if jobs > 1 and len(files) > 1:
        # spawn: Qt iş parçacıkları varken fork kilitlenebilir
        with ProcessPoolExecutor(min(jobs, len(files)), get_context("spawn"), initializer=_set_language, initargs=(i18n.language,)) as pool:
            futures = [pool.submit(_one, path, *arguments) for path in files]
            results = []
            for path, future in zip(files, futures):
                try:
                    results.append(future.result())
                except Exception as e:  # süreç çökerse (bellek vb.) günlüğe yazılır
                    results.append((False, [f"{path.name}: {e}"], [f"{path.name}: " + tr("HATA: {e}", e=e)]))
    else:
        results = [_one(path, *arguments) for path in files]
    count = sum(ok for ok, _, _ in results)
    errors = [e for _, found, _ in results for e in found]
    log = [line for _, _, lines in results for line in lines]
    if not files:
        errors.append(tr("Klasörde ölçüm dosyası yok."))
        log.append(errors[-1])
    (out / "rapor_gunlugu.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
    return count, errors


def default_jobs():
    return min(4, os.cpu_count() or 1)
