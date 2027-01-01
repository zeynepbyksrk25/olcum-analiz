"""Layout: paneller, formüller ve CSV ayarları. Veriden ayrıdır, başka ölçüme uygulanır.

Layout dosyasında kod çalışmaz; formüller güvenli değerlendiriciden geçer.
"""

import json
import os
from dataclasses import asdict
from pathlib import Path

from . import core
from .i18n import tr

VERSION = 1


def build(panels, sources):
    """panels: panel başına (kaynak, kanal) veya (kaynak, kanal, sağ_eksen) listesi."""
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
    }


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
        assert all(isinstance(f[k], str) for f in data["formulas"] for k in ("name", "formula", "unit"))
    except (KeyError, TypeError, AssertionError, json.JSONDecodeError, UnicodeDecodeError):
        raise ValueError(tr("Geçerli bir layout dosyası değil: {name}", name=Path(path).name)) from None
    return data


def open_source(path, data, channel_map):
    """Dosyayı layout'taki CSV ayarlarıyla (yoksa tahminle) açar ve kanal eşlemesini uygular."""
    if Path(path).suffix.lower() in core.MDF_SUFFIXES:
        source = core.MdfSource(path)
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
