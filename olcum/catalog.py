"""Ölçüm kataloğu: klasördeki dosyaların meta verisinde arama."""

import json
from datetime import datetime
from pathlib import Path

from . import core

FIELDS = ("author", "department", "project", "subject")


def metadata(path):
    """Dosya adı, tarih, MDF başlığı ve varsa <dosya>.meta.json (ör. {"motor": "...", "test_no": "..."})."""
    path = Path(path)
    data = {"tarih": f"{datetime.fromtimestamp(path.stat().st_mtime):%Y-%m-%d %H:%M}"}
    try:
        if path.suffix.lower() in core.MDF_SUFFIXES:
            from asammdf import MDF

            with MDF(path) as mdf:
                header = mdf.header
                data["tarih"] = f"{header.start_time:%Y-%m-%d %H:%M}"
                data.update({k: str(getattr(header, k)) for k in FIELDS if getattr(header, k, "")})
                if text := core.plain_text(getattr(header, "comment", "")):
                    data["açıklama"] = text
        sidecar = path.with_name(path.name + ".meta.json")
        if sidecar.exists():
            data.update({str(k): str(v) for k, v in json.loads(sidecar.read_text(encoding="utf-8")).items()})
    except Exception as e:  # tek bozuk dosya kataloğu durdurmaz
        data["hata"] = str(e)
    return data


def scan(folder):
    """Alt klasörler dahil (yol, meta veri) listesi."""
    suffixes = core.suffixes()  # eklentiler bir kez yüklenir
    return [(p, metadata(p)) for p in sorted(Path(folder).rglob("*"))
            if p.is_file() and p.suffix.lower() in suffixes and not p.name.startswith("~$")]


def search(records, text):
    """Boşlukla ayrılan her sözcük yolda veya meta veride geçmeli."""
    words = text.casefold().split()

    def haystack(path, data):
        return " ".join([str(path), *(f"{k}:{v}" for k, v in data.items())]).casefold()

    return [(p, d) for p, d in records if all(w in haystack(p, d) for w in words)]
