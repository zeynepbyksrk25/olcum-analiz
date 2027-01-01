"""Veri okuma katmanı. Qt'ye bağımlı değildir; kaynak dosyayı asla değiştirmez."""

import csv
import hashlib
import html
import itertools
import json
import os
import re
from dataclasses import astuple, dataclass, replace
from datetime import datetime
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from . import formula
from .i18n import tr

MDF_SUFFIXES = {".mf4", ".mdf", ".dat"}
TABLE_SUFFIXES = {".csv", ".txt", ".xlsx", ".parquet"}
EXCEL_MAX_ROWS = 1_048_576


@dataclass
class CsvOptions:
    delimiter: str = ";"
    decimal: str = ","
    header_row: int = 1  # 1'den başlar
    unit_row: bool = False
    encoding: str = "utf-8"
    sheet: str = ""  # Excel sayfası; boşsa ilk sayfa


@dataclass(frozen=True)
class Channel:
    name: str
    unit: str
    key: object  # CSV: sütun adı, MDF: (grup, indeks), hesap: ("calc", ad)
    alias: str = ""  # eşleme tablosundaki standart ad
    group: str = ""  # MDF kanal grubu
    description: str = ""
    interp: str = "linear"  # başka eksene hizalanırken: linear, previous, nearest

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
        return replace(channel, alias=entry.get("alias", ""), unit=channel.unit or entry.get("unit", ""),
                       interp=entry.get("interp", "linear"))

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
        problem = tr("bulunamadı") if not matches else tr("birden çok kez var")
        raise ValueError(tr("'{name}' kanalı {problem}: {file}", name=name, problem=problem, file=source.path.name))
    return matches[0]


def x_unit(source) -> str:
    if isinstance(source, ArraySource):
        return source.x_unit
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
        inputs[used] = (*read(source, channel), channel.unit, x_unit(source), channel.interp)
    return formula.evaluate(text, inputs, unit)


def add_channel(source, name, x, y, unit=""):
    name = name.strip()
    if not name or any(name in (c.name, c.alias) for c in source.channels):
        raise ValueError(tr("Yeni kanal için kullanılmayan bir ad verin: '{name}'", name=name))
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


def stats(x, y, low=-np.inf, high=np.inf):
    """[low, high] X aralığındaki sonlu değerlerin istatistiği."""
    values = y[(x >= low) & (x <= high) & np.isfinite(y)]
    if not values.size:
        return None
    p5, p50, p95 = np.percentile(values, [5, 50, 95])
    return {"min": values.min(), "maks": values.max(), "ortalama": values.mean(),
            "std": values.std(), "P5": p5, "P50": p50, "P95": p95, "adet": values.size}


def export(source, channels, path):
    """Kanalları ilk kanalın eksenine hizalayıp CSV, Excel veya Parquet yazar."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".xlsx", ".parquet"):
        raise ValueError(tr("Uzantı .csv, .xlsx veya .parquet olmalı."))
    if path.resolve() == source.path.resolve():
        raise ValueError(tr("Kaynak dosyanın üzerine yazılamaz."))
    x_name = getattr(source, "x_name", None)
    channels = [c for c in channels if c.key != x_name]
    if not channels:
        raise ValueError(tr("Dışa aktarılacak kanal yok."))
    base_x = read(source, channels[0])[0]
    names = [x_name or ("Zaman" if isinstance(source, (MdfSource, ArraySource)) else "Satır")]
    units, columns = [x_unit(source)], [base_x]
    for channel in channels:
        x, y = read(source, channel)
        columns.append(formula.align(base_x, x, y, channel.label, channel.interp))
        name, n = channel.label, 2
        while name in names:
            name, n = f"{channel.label} ({n})", n + 1
        names.append(name)
        units.append(channel.unit)
    table = pa.table([pa.array(v, from_pandas=True) for v in columns], names=names)  # NaN -> boş
    part = path.with_name(path.name + ".part")
    try:
        if suffix == ".parquet":
            pq.write_table(table.replace_schema_metadata({"units": json.dumps(dict(zip(names, units)))}), part)
        elif suffix == ".csv":
            with open(part, "w", encoding="utf-8", newline="") as f:
                csv.writer(f, lineterminator="\n").writerows([names, units])
            with open(part, "ab") as f:
                pacsv.write_csv(table, f, pacsv.WriteOptions(include_header=False))
        else:
            from openpyxl import Workbook

            if table.num_rows > EXCEL_MAX_ROWS - 2:
                raise ValueError(tr("Excel en çok 1 048 574 satır alır; CSV veya Parquet seçin."))
            book = Workbook(write_only=True)
            sheet = book.create_sheet("Veri")
            sheet.append(names)
            sheet.append(units)
            for batch in table.to_batches(50_000):
                for row in zip(*(column.to_pylist() for column in batch.columns)):
                    sheet.append(row)
            book.save(part)
        os.replace(part, path)
    finally:
        part.unlink(missing_ok=True)


def cache_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or Path.home() / ".cache"
    return Path(base) / "olcum-analiz" / "cache"


def _read_lines(path, encoding, count):
    encoding = "utf-8-sig" if encoding == "utf-8" else encoding
    with open(path, encoding=encoding, newline="") as f:
        return [line for _, line in zip(range(count), f)]


def guess_options(path) -> CsvOptions:
    """İçe aktarma penceresinin varsayılanları; kullanıcı değiştirebilir."""
    if Path(path).suffix.lower() in (".xlsx", ".parquet"):
        return CsvOptions()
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


def excel_sheets(path):
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True)
    try:
        return book.sheetnames
    finally:
        book.close()


def _excel_rows(path, sheet):
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True)
    try:
        yield from (book[sheet] if sheet else book.worksheets[0]).iter_rows(values_only=True)
    finally:
        book.close()


def column_names(path, options: CsvOptions):
    """Başlık satırından benzersiz kanal adları ve birimleri döndürür."""
    suffix = Path(path).suffix.lower()
    if suffix == ".parquet":
        schema = pq.read_schema(path)
        units = json.loads((schema.metadata or {}).get(b"units", b"{}"))
        return schema.names, {n: units.get(n, "") for n in schema.names}
    needed = options.header_row + options.unit_row
    if suffix == ".xlsx":
        rows = list(itertools.islice(_excel_rows(path, options.sheet), needed))
        rows = [["" if v is None else str(v) for v in row] for row in rows]
    else:
        rows = list(csv.reader(_read_lines(path, options.encoding, needed), delimiter=options.delimiter))
    if len(rows) < needed:
        raise ValueError(tr("Dosyada {n} başlık satırı yok.", n=needed))
    rows = rows[options.header_row - 1 :]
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


def _cache_path(path, options) -> Path:
    stat = os.stat(path)
    key = f"{Path(path).resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{astuple(options)}"
    # shortcut: önbellek kendiliğinden temizlenmez, disk sorun olunca boyut sınırı ekle.
    return cache_dir() / f"{hashlib.sha256(key.encode()).hexdigest()}.parquet"


def excel_to_parquet(path, options: CsvOptions) -> Path:
    dest = _cache_path(path, options)
    if dest.exists():
        return dest
    names, units = column_names(path, options)
    first = options.header_row + options.unit_row
    rows = enumerate(itertools.islice(_excel_rows(path, options.sheet), first, None), first + 1)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_suffix(f".{os.getpid()}.part")
    writer = schema = None
    try:
        while True:
            chunk = list(itertools.islice(rows, 50_000))
            data = []
            for number, row in chunk:
                if any(v is not None for v in row[len(names) :]):
                    raise ValueError(tr("Satır {n}: başlıktan fazla sütun var.", n=number))
                row = list(row[: len(names)])
                if any(v is not None for v in row):  # boş satırlar atlanır
                    data.append((number, row + [None] * (len(names) - len(row))))
            if writer is None:
                fields = []
                for i, name in enumerate(names):
                    kinds = {type(row[i]) for _, row in data if row[i] is not None}
                    if kinds <= {int, float, bool}:
                        kind = pa.float64()
                    elif kinds == {datetime}:
                        kind = pa.timestamp("us")
                    else:
                        kind = pa.string()
                    fields.append(pa.field(name, kind))
                schema = pa.schema(fields, metadata={"units": json.dumps(units)})
                writer = pq.ParquetWriter(part, schema)
            if data:
                arrays = []
                for i, field in enumerate(schema):
                    values = [row[i] for _, row in data]
                    if pa.types.is_string(field.type):
                        values = [None if v is None else str(v) for v in values]
                    try:
                        arrays.append(pa.array(values, field.type))
                    except (pa.ArrowException, TypeError, ValueError):
                        wanted = (int, float) if pa.types.is_floating(field.type) else datetime
                        bad = next(n for n, row in data if row[i] is not None and not isinstance(row[i], wanted))
                        raise ValueError(tr("Satır {n}, '{name}': beklenmeyen değer türü.", n=bad, name=field.name)) from None
                writer.write_batch(pa.record_batch(arrays, schema=schema))
            if not chunk:
                break
        writer.close()
        os.replace(part, dest)
    finally:
        if writer:
            writer.close()
        part.unlink(missing_ok=True)
    return dest


def csv_to_parquet(path, options: CsvOptions) -> Path:
    """CSV'yi parça parça Parquet'e çevirir; dosya belleğe tümüyle alınmaz."""
    dest = _cache_path(path, options)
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
        raise ValueError(tr("'{name}' sayısal bir kanal değil.", name=name))
    return values.astype(np.float64, copy=False)


class CsvSource:
    """Tablo dosyaları: CSV/TXT, Excel ve Parquet."""

    def __init__(self, path, options: CsvOptions, x_name: str | None = None):
        self.path = Path(path)
        suffix = self.path.suffix.lower()
        if suffix == ".parquet":
            self._parquet = self.path
        else:
            self._parquet = (excel_to_parquet if suffix == ".xlsx" else csv_to_parquet)(path, options)
        schema = pq.read_schema(self._parquet)
        units = json.loads((schema.metadata or {}).get(b"units", b"{}"))
        self.channels = [Channel(n, units.get(n, ""), n) for n in schema.names]
        self.x_name = x_name
        self.options = options
        self.computed, self.formulas = {}, {}

    def read(self, channel: Channel):
        wanted = [channel.key] + ([self.x_name] if self.x_name not in (None, channel.key) else [])
        table = pq.read_table(self._parquet, columns=wanted)

        def column(name):
            values = table[name].to_numpy()
            if values.dtype.kind == "M":  # tarih-saat: ilk örnekten itibaren saniye
                values = (values - values[:1]) / np.timedelta64(1, "s")
            return _to_float(values, name)

        y = column(channel.key)
        x = column(self.x_name) if self.x_name else np.arange(len(y), dtype=np.float64)
        return x, y

    def close(self):
        pass


def plain_text(comment):
    """MDF4 açıklaması XML olabilir; yalnız <TX> metni alınır (XML ayrıştırıcı kullanılmaz)."""
    comment = (comment or "").strip()
    if comment.startswith("<"):
        found = re.search(r"<TX>(.*?)</TX>", comment, re.S)
        comment = html.unescape(found.group(1)).strip() if found else ""
    return comment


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
            info = group.channel_group
            title = plain_text(getattr(info, "acq_name", "") or getattr(info, "comment", ""))
            title = f"{g + 1}. {title}" if title else tr("Grup {n}", n=g + 1)
            for i, ch in enumerate(group.channels):
                if i != master:
                    unit = ch.unit or getattr(ch.conversion, "unit", "")
                    self.channels.append(Channel(ch.name, unit, (g, i), group=title, description=plain_text(ch.comment)))

    def read(self, channel: Channel):
        group, index = channel.key
        signal = self._mdf.get(group=group, index=index)
        if signal.samples.dtype.kind not in "biuf":  # metin karşılıklı sinyal: ham değeri çiz
            signal = self._mdf.get(group=group, index=index, raw=True)
        return signal.timestamps, _to_float(signal.samples, channel.name)

    def close(self):
        self._mdf.close()


class ArraySource:
    """Belleğe tümüyle okunan kaynak: MAT dosyaları ve okuyucu eklentileri."""

    def __init__(self, path, signals, x_unit="s"):
        """signals: (ad, birim, x, y) dizisi."""
        self.path = Path(path)
        self.x_unit = x_unit
        self.channels, self._data = [], {}
        self.computed, self.formulas = {}, {}
        for i, (name, unit, x, y) in enumerate(signals):
            name, base, n = str(name), str(name), 2
            while any(c.name == name for c in self.channels):
                name, n = f"{base} ({n})", n + 1
            x, y = _to_float(x, name), _to_float(y, name)
            if len(x) != len(y):
                raise ValueError(tr("'{name}' için x ve y uzunluğu farklı.", name=name))
            self.channels.append(Channel(name, str(unit), ("data", i)))
            self._data[("data", i)] = (x, y)
        if not self.channels:
            raise ValueError(tr("Dosyada sayısal kanal yok."))

    def read(self, channel: Channel):
        return self._data[channel.key]

    def close(self):
        pass


TIME_NAME = re.compile(r"(time|zaman|t)(_s|_sec)?", re.IGNORECASE)


def _is_time(name):
    return TIME_NAME.fullmatch(name.rsplit(".", 1)[-1]) is not None


def _mat73(path):
    """v7.3 (HDF5) dosyasındaki sayısal diziler: {"ad" veya "yapi.alan": dizi}."""
    import h5py  # yavaş yüklenir

    found = {}

    def walk(group, prefix):
        for name, item in group.items():
            kind = item.attrs.get("MATLAB_class", b"")
            if name.startswith("#"):  # MATLAB'ın iç başvuru tablosu
                continue
            if isinstance(item, h5py.Group):
                if kind == b"struct" and "MATLAB_sparse" not in item.attrs:
                    walk(item, f"{prefix}{name}.")
            elif kind != b"char" and "MATLAB_empty" not in item.attrs and item.dtype.kind in "biuf":
                found[prefix + name] = np.squeeze(item[()])

    with h5py.File(path, "r") as file:
        walk(file, "")
    return found


def read_mat(path) -> ArraySource:
    """MATLAB v4-v7.3 dosyası. Her sayısal vektör bir kanaldır; aynı uzunluktaki time/t/zaman X ekseni olur."""
    from scipy.io import loadmat  # yavaş yüklenir

    try:
        content = loadmat(path, squeeze_me=True, struct_as_record=False)
    except NotImplementedError:  # v7.3
        content = _mat73(path)
    vectors = {}

    def collect(name, value):
        if hasattr(value, "_fieldnames"):
            for field in value._fieldnames:
                collect(f"{name}.{field}", getattr(value, field))
        elif isinstance(value, np.ndarray) and value.ndim == 1 and value.dtype.kind in "biuf" and value.size > 1:
            vectors[name] = value

    for name, value in content.items():
        if not name.startswith("__"):
            collect(name, value)
    times = [v for n, v in vectors.items() if _is_time(n)]
    signals = []
    for name, values in vectors.items():
        if _is_time(name):
            continue
        x = next((t for t in times if len(t) == len(values)), np.arange(len(values)))
        signals.append((name, "", x, values))
    return ArraySource(path, signals, "s" if times else "")


def plugin_dir() -> Path:
    base = os.environ.get("APPDATA") or Path.home() / ".config"
    return Path(base) / "olcum-analiz" / "plugins"


def plugins():
    """Uzantı -> okuyucu. Eklenti: SUFFIXES = (".xyz",) ve read(path) -> [(ad, birim, x, y)].

    Eklentiler tam Python yetkisiyle çalışır; yalnız kullanıcının kendi klasöründen yüklenir.
    Bozuk eklenti atlanır, nedeni PLUGIN_ERRORS'a yazılır.
    """
    readers = {}
    PLUGIN_ERRORS.clear()
    for file in sorted(plugin_dir().glob("*.py")):
        try:
            space = {"__name__": file.stem, "__file__": str(file)}
            exec(compile(file.read_text(encoding="utf-8"), str(file), "exec"), space)
            for suffix in space["SUFFIXES"]:
                readers[suffix.lower()] = space["read"]
        except Exception as e:
            PLUGIN_ERRORS.append(f"{file.name}: {e}")
    return readers


PLUGIN_ERRORS = []


def suffixes():
    return MDF_SUFFIXES | TABLE_SUFFIXES | {".mat"} | set(plugins())


def is_table(path):
    """CSV ayarları isteyen dosya mı (eklenti aynı uzantıyı üstlenmediyse)."""
    suffix = Path(path).suffix.lower()
    return suffix in TABLE_SUFFIXES and suffix not in plugins()


def guess_x(names):
    """İlk sütun zaman gibi adlandırılmışsa X ekseni odur."""
    return names[0] if names and any(k in names[0].lower() for k in ("time", "zaman", "süre")) else None


def open_auto(path):
    """Soru sormadan açar (klasör izleme, arayüzsüz script): tablo ayarları ve X ekseni tahmin edilir."""
    if not is_table(path):
        return open_file(path)
    options = guess_options(path)
    return CsvSource(path, options, guess_x(column_names(path, options)[0]))


def open_file(path, options: CsvOptions | None = None, x_name=None):
    """Uzantıya göre kaynak açar. Tablo dosyasında ayar verilmezse tahmin edilir."""
    suffix = Path(path).suffix.lower()
    readers = plugins()
    if suffix in readers:
        return ArraySource(path, readers[suffix](path))
    if suffix in MDF_SUFFIXES:
        return MdfSource(path)
    if suffix == ".mat":
        return read_mat(path)
    if suffix in TABLE_SUFFIXES:
        return CsvSource(path, options or guess_options(path), x_name)
    raise ValueError(tr("Desteklenmeyen dosya türü: {suffix}", suffix=suffix))
