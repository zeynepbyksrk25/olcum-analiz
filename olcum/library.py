"""Ortak kütüphane: ağ klasöründe sürümlü script, formül, layout ve şablon paylaşımı.

Düzen: <klasör>/<ad>/<sürüm>/<dosya> ve bilgi.json
"""

import getpass
import json
import shutil
from datetime import datetime
from pathlib import Path


def versions(root, name):
    folder = Path(root) / name
    return sorted((int(p.name) for p in folder.iterdir() if p.name.isdigit() and (p / "bilgi.json").exists()), reverse=True)


def publish(root, path, note=""):
    """Dosyayı yeni sürüm olarak kopyalar; eski sürümlere dokunmaz. Sürüm numarasını döndürür."""
    path = Path(path)
    folder = Path(root) / path.name
    folder.mkdir(parents=True, exist_ok=True)
    number = max((int(p.name) for p in folder.iterdir() if p.name.isdigit()), default=0)
    while True:  # aynı anda yayımlayan iki kişi aynı numarayı alamaz
        number += 1
        try:
            (folder / str(number)).mkdir()
            break
        except FileExistsError:
            continue
    shutil.copyfile(path, folder / str(number) / path.name)
    info = {"author": getpass.getuser(), "date": f"{datetime.now():%Y-%m-%d %H:%M}", "note": note}
    (folder / str(number) / "bilgi.json").write_text(json.dumps(info, ensure_ascii=False), encoding="utf-8")
    return number


def entries(root):
    """(ad, sürüm, bilgi, yol); her adın sürümleri yeniden eskiye."""
    result = []
    for folder in sorted(p for p in Path(root).iterdir() if p.is_dir()):
        for number in versions(root, folder.name):
            info = json.loads((folder / str(number) / "bilgi.json").read_text(encoding="utf-8"))
            result.append((folder.name, number, info, folder / str(number) / folder.name))
    return result
