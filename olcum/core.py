"""Veri okuma katmanı. Qt'ye bağımlı değildir; kaynak dosyayı asla değiştirmez."""

import csv
import hashlib
import json
import os
import re
from dataclasses import astuple, dataclass, replace
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from . import formula

MDF_SUFFIXES = {".mf4", ".mdf", ".dat"}


@dataclass
class CsvOptions:
    delimiter: str = ";"
    decimal: str = ","
    header_row: int = 1  # 1'den başlar
    unit_row: bool = False
    encoding: str = "utf-8"


@dataclass(frozen=True)
class Channel:
    name: str
    unit: str
    key: object  # CSV: sütun adı, MDF: (grup, indeks), hesap: ("calc", ad)
    alias: str = ""  # eşleme tablosundaki standart ad

    @property
    def label(self):
        return self.alias or self.name


class ChannelMap:
    """Dosyadaki kanal adı -> standart ad ve eksik birim. Tüm dosyalarda geçerlidir."""

    def __init__(self, path=None):
        base = os.environ.get("APPDATA") or Path.home() / ".config"
        self.path = Path(path or Path(base) / "olcum-analiz" / "kanallar.json")
        try:
            self.entries = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.entries = {}
        except ValueError:  # bozuk dosya uygulamayı durdurmaz; incelenebilsin diye saklanır
            os.replace(self.path, self.path.with_suffix(".bozuk"))
            self.entries = {}

    def apply(self, channel: Channel) -> Channel:
        entry = self.entries.get(channel.name, {})
        # Dosyadaki birim hiçbir zaman ezilmez; yalnız boşsa doldurulur.
        return replace(channel, alias=entry.get("alias", ""), unit=channel.unit or entry.get("unit", ""))

    def set(self, name, field, value):
        entry = self.entries.setdefault(name, {})
        entry[field] = value.strip()
        if not entry[field]:
            del entry[field]
        if not entry:
            del self.entries[name]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        part = self.path.with_suffix(".part")
        part.write_text(json.dumps(self.entries, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(part, self.path)


def find_channel(source, name) -> Channel:
    matches = [c for c in source.channels if c.alias == name] or [c for c in source.channels if c.name == name]
    if len(matches) != 1:
        problem = "bulunamadı" if not matches else "birden çok kez var"
        raise ValueError(f"'{name}' kanalı {problem}: {source.path.name}")
    return matches[0]


def x_unit(source) -> str:
    if isinstance(source, MdfSource):
        return "s"
    return next((c.unit for c in source.channels if c.name == source.x_name), "")


def read(source, channel: Channel):
    if isinstance(channel.key, tuple) and channel.key[0] == "calc":
        result = source.computed[channel.key[1]]
        if isinstance(result, ValueError):
            raise result
        return result
    return source.read(channel)


def _compute(source, text, unit):
    inputs = {}
    for used in formula.parse(text)[1]:
        channel = find_channel(source, used)
        inputs[used] = (*read(source, channel), channel.unit, x_unit(source))
    return formula.evaluate(text, inputs, unit)


def add_channel(source, name, x, y, unit=""):
    name = name.strip()
    if not name or any(name in (c.name, c.alias) for c in source.channels):
        raise ValueError(f"Yeni kanal için kullanılmayan bir ad verin: '{name}'")
    channel = Channel(name, unit, ("calc", name))
    source.computed[name] = (x, y)
    source.channels.append(channel)
    return channel


def calculate(source, name, text, unit=""):
    """Formülü hesaplar, sonucu kaynağa yeni kanal olarak ekler."""
    x, y, result_unit = _compute(source, text, unit)
    channel = add_channel(source, name, x, y, result_unit)
    source.formulas[channel.name] = (text, unit)
    return channel


def recalculate(source):
    """Girdi birimi değişince hesapları oluşturma sırasıyla yeniler. Hata iletilerini döndürür.

    Hesaplanamayan kanal eski değeriyle kalmaz; okunduğunda hata verir.
    """
    errors = []
    for name, (text, unit) in source.formulas.items():
        try:
            x, y, result_unit = _compute(source, text, unit)
        except ValueError as e:
            source.computed[name] = ValueError(f"'{name}': {e}")
            errors.append(str(source.computed[name]))
            continue
        source.computed[name] = (x, y)
        index = next(i for i, c in enumerate(source.channels) if c.key == ("calc", name))
        source.channels[index] = replace(source.channels[index], unit=result_unit)
    return errors


def cache_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or Path.home() / ".cache"
    return Path(base) / "olcum-analiz" / "cache"


def _read_lines(path, encoding, count):
    encoding = "utf-8-sig" if encoding == "utf-8" else encoding
    with open(path, encoding=encoding, newline="") as f:
        return [line for _, line in zip(range(count), f)]


def guess_options(path) -> CsvOptions:
    """İçe aktarma penceresinin varsayılanları; kullanıcı değiştirebilir."""
    encoding = "utf-8"
    try:
        lines = _read_lines(path, encoding, 50)
    except UnicodeDecodeError:
        encoding = "cp1254"  # Türkçe Windows
        lines = _read_lines(path, encoding, 50)
    header = lines[0] if lines else ""
    delimiter = max(";\t,", key=header.count)
    decimal_comma = delimiter != "," and any(re.search(r"\d,\d", s) for s in lines[1:])
    return CsvOptions(delimiter, "," if decimal_comma else ".", encoding=encoding)


def column_names(path, options: CsvOptions):
    """Başlık satırından benzersiz kanal adları ve birimleri döndürür."""
    needed = options.header_row + options.unit_row
    lines = _read_lines(path, options.encoding, needed)
    if len(lines) < needed:
        raise ValueError(f"Dosyada {needed} başlık satırı yok.")
    rows = list(csv.reader(lines[options.header_row - 1 :], delimiter=options.delimiter))
    names = []
    for i, raw in enumerate(rows[0], 1):
        name = base = raw.strip() or f"Kanal {i}"
        n = 2
        while name in names:
            name, n = f"{base} ({n})", n + 1
        names.append(name)
    units = [u.strip() for u in rows[1]] if options.unit_row else []
    units += [""] * (len(names) - len(units))
    return names, dict(zip(names, units))


def csv_to_parquet(path, options: CsvOptions) -> Path:
    """CSV'yi parça parça Parquet'e çevirir; dosya belleğe tümüyle alınmaz."""
    stat = os.stat(path)
    key = f"{Path(path).resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{astuple(options)}"
    # shortcut: önbellek kendiliğinden temizlenmez, disk sorun olunca boyut sınırı ekle.
    dest = cache_dir() / f"{hashlib.sha256(key.encode()).hexdigest()}.parquet"
    if dest.exists():
        return dest

    names, units = column_names(path, options)
    read = pacsv.ReadOptions(
        skip_rows=options.header_row + options.unit_row,
        column_names=names,
        encoding=options.encoding,
        block_size=32 << 20,
    )
    parse = pacsv.ParseOptions(delimiter=options.delimiter)

    def open_reader(types=None):
        convert = pacsv.ConvertOptions(decimal_point=options.decimal, column_types=types)
        return pacsv.open_csv(path, read, parse, convert)

    # Tipler ilk parçadan alınır; sayılar float64 yapılır ki sonraki parçada ondalık çıkabilsin.
    with open_reader() as reader:
        types = {
            f.name: pa.string() if pa.types.is_string(f.type) or pa.types.is_temporal(f.type) else pa.float64()
            for f in reader.schema
        }
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(f".{os.getpid()}.part")
    try:
        with open_reader(types) as reader:
            schema = reader.schema.with_metadata({"units": json.dumps(units)})
            with pq.ParquetWriter(part, schema) as writer:
                for batch in reader:
                    writer.write_batch(batch)
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)
    return dest


def _to_float(values, name):
    values = np.asarray(values)
    if values.ndim != 1 or values.dtype.kind not in "biuf":
        raise ValueError(f"'{name}' sayısal bir kanal değil.")
    return values.astype(np.float64, copy=False)


class CsvSource:
    def __init__(self, path, options: CsvOptions, x_name: str | None = None):
        self.path = Path(path)
        self._parquet = csv_to_parquet(path, options)
        schema = pq.read_schema(self._parquet)
        units = json.loads(schema.metadata[b"units"])
        self.channels = [Channel(n, units.get(n, ""), n) for n in schema.names]
        self.x_name = x_name
        self.options = options
        self.computed, self.formulas = {}, {}

    def read(self, channel: Channel):
        wanted = [channel.key] + ([self.x_name] if self.x_name not in (None, channel.key) else [])
        table = pq.read_table(self._parquet, columns=wanted)

        def column(name):
            return _to_float(table[name].to_numpy(), name)

        y = column(channel.key)
        x = column(self.x_name) if self.x_name else np.arange(len(y), dtype=np.float64)
        return x, y

    def close(self):
        pass


class MdfSource:
    """MDF 3/4. asammdf yalnız istenen kanalı okur, bu yüzden önbellek gerekmez."""

    def __init__(self, path):
        from asammdf import MDF  # yavaş yüklenir, yalnız gerekince

        self.path = Path(path)
        self._mdf = MDF(path)
        self.computed, self.formulas = {}, {}
        self.channels = []
        for g, group in enumerate(self._mdf.groups):
            master = self._mdf.masters_db.get(g)
            for i, ch in enumerate(group.channels):
                if i != master:
                    unit = ch.unit or getattr(ch.conversion, "unit", "")
                    self.channels.append(Channel(ch.name, unit, (g, i)))

    def read(self, channel: Channel):
        group, index = channel.key
        signal = self._mdf.get(group=group, index=index)
        if signal.samples.dtype.kind not in "biuf":  # metin karşılıklı sinyal: ham değeri çiz
            signal = self._mdf.get(group=group, index=index, raw=True)
        return signal.timestamps, _to_float(signal.samples, channel.name)

    def close(self):
        self._mdf.close()
