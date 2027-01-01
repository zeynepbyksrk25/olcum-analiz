"""Güvenli formül değerlendirici: eval yok, yalnız izin verilen işlemler; birimler pint ile izlenir."""

import ast
import operator
import re
from functools import lru_cache

import numpy as np

from .i18n import tr

MAX_LENGTH = 500  # özyineleme sınırının altında kalır
TEMPLATES = [  # (ad, formül, hedef birim)
    ("Efektif güç", "2*pi*[Devir]*[Tork]", "kW"),
    ("BSFC", "[Yakit]/(2*pi*[Devir]*[Tork])", "g/kWh"),
    ("Efektif verim", '2*pi*[Devir]*[Tork]/([Yakit]*q(42.6, "MJ/kg"))', "%"),
    ("BMEP (4 zamanlı, 2 litre)", '4*pi*[Tork]/q(2.0, "l")', "bar"),
    ("Emisyon: kuru → yaş", "[NOx_kuru]*(1-[H2O])", "ppm"),
    ("Emisyon: NOx kütle debisi", 'q(0.001586, "g/kg/ppm")*[NOx]*[Egzoz_debi]', "g/h"),
    ("Emisyon: NOx özgül", 'q(0.001586, "g/kg/ppm")*[NOx]*[Egzoz_debi]/[Guc]', "g/kWh"),
    ("Emisyon: NOx ppm → mg/m³ (0 °C)", '[NOx]*q(46.01, "g/mol")/q(22.414, "l/mol")', "mg/m^3"),
    ("Emisyon: gaz gecikmesi", 'delay([NOx], q(1.5, "s"))', ""),
]


@lru_cache(maxsize=1)
def registry():
    import pint  # yavaş yüklenir, yalnız gerekince

    return pint.UnitRegistry()


def parse_unit(text):
    text = (text or "").strip()
    if text in ("", "-"):
        return registry().dimensionless
    # pint "Nm"yi nanometre okur. "rpm" radyan içerir; "1/min" sayılır ki P = 2·pi·n·T hep doğru olsun.
    fixed = re.sub(r"\bNm\b", "N*m", text)
    fixed = re.sub(r"\b(rpm|U/min|d/dk)(?!\w)", "(1/min)", fixed)
    fixed = fixed.replace("°CA", "deg").replace("degCA", "deg")
    try:
        return registry().parse_units(fixed)
    except Exception:  # pint çok çeşitli hata türü fırlatır
        raise ValueError(tr("Birim tanınmadı: '{unit}'", unit=text)) from None


def align(base_x, x, y, name, method="linear"):
    """y'yi base_x eksenine hizalar; aralık dışı NaN olur."""
    if np.array_equal(x, base_x):
        return y
    if not np.all(np.diff(x) >= 0):
        raise ValueError(tr("'{name}' ekseni artan değil, hizalanamaz.", name=name))
    if method == "linear":
        return np.interp(base_x, x, y, left=np.nan, right=np.nan)
    last = len(x) - 1
    if method == "previous":  # son bilinen değer tutulur (vites, durum sinyali)
        index = np.searchsorted(x, base_x, side="right") - 1
    else:  # nearest
        after = np.clip(np.searchsorted(x, base_x), 0, last)
        before = np.clip(after - 1, 0, last)
        index = np.where(base_x - x[before] <= x[after] - base_x, before, after)
    result = np.asarray(y, dtype=np.float64)[np.clip(index, 0, last)]
    result[(base_x < x[0]) | (base_x > x[-1])] = np.nan
    return result


def _butter(kind, y, cutoffs, x, x_unit):
    from scipy.signal import butter, sosfiltfilt  # yavaş yüklenir

    steps = np.diff(x)
    if len(y) <= 27 or steps.min() <= 0 or np.ptp(steps) > 0.01 * np.median(steps):
        raise ValueError(tr("Filtre için eşit aralıklı, artan eksen ve en az 28 örnek gerekir."))
    if not np.all(np.isfinite(y.magnitude)):
        raise ValueError(tr("Filtre eksik değer (NaN) içeren kanala uygulanamaz."))
    unit = parse_unit(x_unit)
    step = registry().Quantity(float(np.median(steps)), unit)
    seconds = step.magnitude if step.dimensionless else step.to("s").magnitude
    rate = 1 / seconds
    if not all(0 < c < rate / 2 for c in cutoffs) or list(cutoffs) != sorted(set(cutoffs)):
        raise ValueError(tr("Kesim frekansı 0 ile {limit} Hz arasında ve artan sırada olmalı.", limit=f"{rate / 2:g}"))
    sos = butter(4, cutoffs[0] if len(cutoffs) == 1 else cutoffs, kind, fs=rate, output="sos")
    return registry().Quantity(sosfiltfilt(sos, y.magnitude), y.units)


def _window(y, n):
    if n != int(n) or not 1 <= n <= len(y):
        raise ValueError(tr("Pencere 1 ile {n} arasında tam sayı olmalı.", n=len(y)))
    kernel = np.ones(int(n))
    full = len(y)
    start = (int(n) - 1) // 2
    count = np.convolve(np.ones(full), kernel)[start : start + full]
    return lambda values: np.convolve(values, kernel)[start : start + full] / count


def _movavg(y, n):
    return registry().Quantity(_window(y, n)(y.magnitude), y.units)


def _movstd(y, n):
    mean = _window(y, n)
    centred = y.magnitude - np.nanmean(y.magnitude)
    variance = mean(centred**2) - mean(centred) ** 2
    return registry().Quantity(np.sqrt(np.maximum(variance, 0)), y.units)


def _derivative(y, x):
    return np.gradient(y.magnitude, x.magnitude) * (y.units / x.units)


def _integral(y, x):
    steps = (y.magnitude[1:] + y.magnitude[:-1]) / 2 * np.diff(x.magnitude)
    return np.concatenate([[0.0], np.cumsum(steps)]) * (y.units * x.units)


FUNCTIONS = {
    "abs": (1, np.abs), "sqrt": (1, np.sqrt), "exp": (1, np.exp), "log": (1, np.log),
    "log10": (1, np.log10), "sin": (1, np.sin), "cos": (1, np.cos), "tan": (1, np.tan),
    "min": (2, np.minimum), "max": (2, np.maximum), "where": (3, np.where),
    "cumsum": (1, np.cumsum), "delay": (2, None), "keep": (2, None), "movavg": (2, None), "movstd": (2, None),
    "lowpass": (2, None), "highpass": (2, None), "bandpass": (3, None), "ddt": (1, None), "integral": (1, None), "q": (2, None),
}
BINARY = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Pow: operator.pow,
    ast.BitAnd: np.logical_and, ast.BitOr: np.logical_or,
}
COMPARE = {
    ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt,
    ast.GtE: operator.ge, ast.Eq: operator.eq, ast.NotEq: operator.ne,
}


def parse(text):
    """Sözdizimini denetler. (ağaç, kullanılan kanal adları) döndürür."""
    if len(text) > MAX_LENGTH:
        raise ValueError(tr("Formül çok uzun."))
    names = []

    def placeholder(match):
        name = match.group(1).strip()
        if name not in names:
            names.append(name)
        return f"__c{names.index(name)}"

    source = re.sub(r"\[([^\[\]]+)\]", placeholder, text)
    try:
        tree = ast.parse(source.strip(), mode="eval").body
    except (SyntaxError, RecursionError):
        raise ValueError(tr("Sözdizimi hatası: parantez ve işleçleri kontrol edin.")) from None
    _check(tree, {f"__c{i}" for i in range(len(names))})
    if not names:
        raise ValueError(tr("Formülde en az bir [kanal] olmalı."))
    return tree, names


def _check(node, channels):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return
    if isinstance(node, ast.Name) and (node.id in channels or node.id in ("pi", "nan")):
        return
    if isinstance(node, ast.BinOp) and type(node.op) in BINARY:
        children = [node.left, node.right]
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd, ast.Invert)):
        children = [node.operand]
    elif isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARE:
        children = [node.left, node.comparators[0]]
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS:
        name = node.func.id
        if node.keywords or len(node.args) != FUNCTIONS[name][0]:
            raise ValueError(tr("{name}() {n} değer alır.", name=name, n=FUNCTIONS[name][0]))
        if name == "q":
            value, unit = node.args
            if not (isinstance(unit, ast.Constant) and isinstance(unit.value, str)):
                raise ValueError(tr('q() kullanımı: q(42.6, "MJ/kg")'))
            children = [value]
        else:
            children = node.args
    else:
        raise ValueError(tr("Formülde izin verilmeyen bir ifade var."))
    for child in children:
        _check(child, channels)


def evaluate(text, channels, unit=""):
    """channels: ad -> (x, y, birim, x_birimi). (x, y, birim metni) döndürür.

    Farklı zaman tabanlı kanallar ilk kanalın eksenine doğrusal olarak hizalanır.
    """
    tree, names = parse(text)
    Q = registry().Quantity
    base_x, _, _, x_unit, *_ = channels[names[0]]
    values = {"pi": np.pi, "nan": np.nan}
    for i, name in enumerate(names):
        x, y, y_unit, _, *method = channels[name]
        values[f"__c{i}"] = Q(align(base_x, x, y, name, *method), parse_unit(y_unit))

    def walk(node):
        if isinstance(node, ast.Constant):
            return float(node.value)  # float: 10**10**10 donmak yerine hata verir
        if isinstance(node, ast.Name):
            return values[node.id]
        if isinstance(node, ast.BinOp):
            return BINARY[type(node.op)](walk(node.left), walk(node.right))
        if isinstance(node, ast.UnaryOp):
            operand = walk(node.operand)
            if isinstance(node.op, ast.Invert):
                return np.logical_not(operand)
            return -operand if isinstance(node.op, ast.USub) else operand
        if isinstance(node, ast.Compare):
            return COMPARE[type(node.ops[0])](walk(node.left), walk(node.comparators[0]))
        name = node.func.id
        if name == "q":
            return Q(walk(node.args[0]), parse_unit(node.args[1].value))
        args = [walk(a) for a in node.args]
        if name == "keep":
            y = Q(args[0])
            return Q(np.where(np.asarray(getattr(args[1], "magnitude", args[1]), bool), y.magnitude, np.nan), y.units)
        if name in ("lowpass", "highpass", "bandpass", "movavg", "movstd"):
            y = Q(args[0])
            if np.ndim(y.magnitude) != 1:
                raise ValueError(tr("{name}() ilk değer olarak kanal alır.", name=name))
            unit = "Hz" if name.endswith("pass") else ""
            params = [a.to(unit or "dimensionless").magnitude if isinstance(a, Q) else a for a in args[1:]]
            if not all(np.ndim(p) == 0 for p in params):
                raise ValueError(tr("{name}() ayarları sabit sayı olmalı.", name=name))
            if name == "movavg":
                return _movavg(y, params[0])
            if name == "movstd":
                return _movstd(y, params[0])
            return _butter(name, y, params, base_x, x_unit)
        if name == "delay":  # analizör gecikmesi: t+d anındaki ölçüm t anına aittir
            y, shift = Q(args[0]), Q(args[1])
            base = Q(base_x, parse_unit(x_unit))
            if np.ndim(shift.magnitude) != 0 or np.ndim(y.magnitude) != 1:
                raise ValueError(tr("{name}() ayarları sabit sayı olmalı.", name=name))
            if not np.all(np.diff(base_x) >= 0):
                raise ValueError(tr("'{name}' ekseni artan değil, hizalanamaz.", name=name))
            # birimsiz süre saniye sayılır
            shift = shift.magnitude if shift.dimensionless else shift.to(base.units if not base.dimensionless else "s").magnitude
            return Q(np.interp(base_x + shift, base_x, y.magnitude, left=np.nan, right=np.nan), y.units)
        if name in ("ddt", "integral"):
            fn = _derivative if name == "ddt" else _integral
            return fn(Q(args[0]), Q(base_x, parse_unit(x_unit)))
        return FUNCTIONS[name][1](*args)

    pint = __import__("pint")
    try:
        with np.errstate(all="ignore"):
            result = Q(walk(tree))
            if unit.strip():
                result = result.to(parse_unit(unit))
    except pint.DimensionalityError as e:
        raise ValueError(tr("Birim uyuşmuyor: {a} ile {b}", a=e.units1, b=e.units2)) from None
    except (pint.errors.OffsetUnitCalculusError, OverflowError, TypeError) as e:
        raise ValueError(tr("Hesaplanamadı: {e}", e=e)) from None
    except ValueError as e:
        if "Cannot compare" not in str(e):
            raise
        raise ValueError(tr('Birimli değer düz sayıyla karşılaştırılamaz; örnek: [t] < q(2, "s")')) from None
    y = np.asarray(result.magnitude, dtype=np.float64)
    if y.shape != base_x.shape:
        raise ValueError(tr("Sonuç bir kanal değil."))
    return base_x, y, unit.strip() or f"{result.units:~P}"
