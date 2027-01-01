"""Layout: paneller, formüller ve CSV ayarları. Veriden ayrıdır, başka ölçüme uygulanır.

Layout dosyasında kod çalışmaz; formüller güvenli değerlendiriciden geçer.
"""

import json
import math
import os
import re
from dataclasses import asdict
from pathlib import Path

from . import core
from .i18n import tr

VERSION = 1


def build(panels, sources):
    """panels: panel başına (kaynak, kanal[, sağ_eksen[, stil]]) listesi."""
    formulas = {}
    for source in sources:
        for name, (text, unit) in source.formulas.items():
            formulas.setdefault(name, {"name": name, "formula": text, "unit": unit})
    used = [entry[0] for panel in panels for entry in panel] + list(sources)
    csv = next((s for s in used if isinstance(s, core.CsvSource)), None)
    return {
        "version": VERSION,
        "csv": asdict(csv.options) if csv else None,
        "x_name": csv.x_name if csv else None,
        "formulas": list(formulas.values()),
        "plots": [list(dict.fromkeys(e[1].label for e in panel)) for panel in panels],
        "right": [list(dict.fromkeys(e[1].label for e in panel if len(e) > 2 and e[2])) for panel in panels],
        "styles": [{e[1].label: e[3] for e in panel if len(e) > 3 and e[3]} for panel in panels],
    }


LINE_STYLES = ("solid", "dash", "dot")


def check_style(style):
    color, line, width = style
    assert re.fullmatch(r"#[0-9a-fA-F]{6}", color) and line in LINE_STYLES and 0 < float(width) <= 5


def check_template(template):
    """Rapor şablonu: {"company", "title", "logo" (resim yolu), "fields": {ad: değer}}."""
    assert set(template) <= {"company", "title", "logo", "fields"}
    assert all(isinstance(template.get(k, ""), str) for k in ("company", "title", "logo"))
    assert all(isinstance(v, str) for v in template.get("fields", {}).values())


def load_template(path):
    try:
        template = json.loads(Path(path).read_text(encoding="utf-8"))
        check_template(template)
    except (ValueError, TypeError, AttributeError, AssertionError):
        raise ValueError(tr("Geçerli bir rapor şablonu değil: {name}", name=Path(path).name)) from None
    if logo := template.get("logo"):  # göreli logo yolu şablonun klasörüne göredir
        template["logo"] = str(Path(path).resolve().parent / logo)
    return template


def check_settings(settings):
    """Panel ayarları: başlık, eksen adı, Y sınırları, limit çizgileri ve notlar."""
    assert set(settings) <= {"title", "ylabel", "ymin", "ymax", "limits", "notes"}
    assert all(isinstance(settings.get(k, ""), str) for k in ("title", "ylabel"))
    assert all(math.isfinite(settings[k]) for k in ("ymin", "ymax") if settings.get(k) is not None)
    for value, text in settings.get("limits", []):
        assert math.isfinite(value) and isinstance(text, str)
    for x, y, text in settings.get("notes", []):
        assert math.isfinite(x) and math.isfinite(y) and isinstance(text, str)


def save(data, path):
    path = Path(path)
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(part, path)


def load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data["version"] > VERSION:
            raise ValueError(tr("Layout daha yeni bir sürümle kaydedilmiş."))
        if data["csv"] is not None:
            core.CsvOptions(**data["csv"])
        assert all(isinstance(n, str) for key in ("plots", "right") for panel in data.get(key, []) for n in panel)
        assert isinstance(data.get("dock", ""), str)
        check_template(data.get("template", {}))
        for styles in data.get("styles", []):
            for style in styles.values():
                check_style(style)
        for settings in data.get("panels", []):
            check_settings(settings)
        assert all(isinstance(f[k], str) for f in data["formulas"] for k in ("name", "formula", "unit"))
    except (KeyError, TypeError, AttributeError, AssertionError, ValueError) as e:
        if isinstance(e, ValueError) and str(e) == tr("Layout daha yeni bir sürümle kaydedilmiş."):
            raise
        raise ValueError(tr("Geçerli bir layout dosyası değil: {name}", name=Path(path).name)) from None
    return data


def open_source(path, data, channel_map):
    """Dosyayı layout'taki CSV ayarlarıyla (yoksa tahminle) açar ve kanal eşlemesini uygular."""
    if not core.is_table(path):
        source = core.open_file(path)
    else:
        options = core.CsvOptions(**data["csv"]) if data["csv"] else core.guess_options(path)
        source = core.CsvSource(path, options, data["x_name"])
        if data["x_name"] and data["x_name"] not in [c.name for c in source.channels]:
            raise ValueError(tr("X ekseni kanalı yok: {name}", name=data["x_name"]))
    source.channels = [channel_map.apply(c) for c in source.channels]
    return source


def apply(source, data):
    """Formülleri ekler, panel kanallarını bulur. (paneller, hata iletileri) döndürür."""
    errors = []
    for f in data["formulas"]:
        if source.formulas.get(f["name"]) == (f["formula"], f["unit"]):
            continue
        try:
            core.calculate(source, f["name"], f["formula"], f["unit"])
        except ValueError as e:
            errors.append(f"{f['name']}: {e}")
    panels = []
    for names in data["plots"]:
        panel = []
        for name in names:
            try:
                panel.append(core.find_channel(source, name))
            except ValueError as e:
                errors.append(str(e))
        panels.append(panel)
    return panels, errors
