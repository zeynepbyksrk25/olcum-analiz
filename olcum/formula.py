"""Güvenli formül değerlendirici: eval yok, yalnız izin verilen işlemler; birimler pint ile izlenir."""

import ast
import operator
import re
from functools import lru_cache

import numpy as np

MAX_LENGTH = 500  # özyineleme sınırının altında kalır
TEMPLATES = [  # (ad, formül, hedef birim)
    ("Efektif güç", "2*pi*[Devir]*[Tork]", "kW"),
    ("BSFC", "[Yakit]/(2*pi*[Devir]*[Tork])", "g/kWh"),
    ("Efektif verim", '2*pi*[Devir]*[Tork]/([Yakit]*q(42.6, "MJ/kg"))', "%"),
    ("BMEP (4 zamanlı, 2 litre)", '4*pi*[Tork]/q(2.0, "l")', "bar"),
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
        raise ValueError(f"Birim tanınmadı: '{text}'") from None


def _derivative(y, x):
    return np.gradient(y.magnitude, x.magnitude) * (y.units / x.units)


def _integral(y, x):
    steps = (y.magnitude[1:] + y.magnitude[:-1]) / 2 * np.diff(x.magnitude)
    return np.concatenate([[0.0], np.cumsum(steps)]) * (y.units * x.units)


FUNCTIONS = {
    "abs": (1, np.abs), "sqrt": (1, np.sqrt), "exp": (1, np.exp), "log": (1, np.log),
    "log10": (1, np.log10), "sin": (1, np.sin), "cos": (1, np.cos), "tan": (1, np.tan),
    "min": (2, np.minimum), "max": (2, np.maximum), "where": (3, np.where),
    "cumsum": (1, np.cumsum), "ddt": (1, None), "integral": (1, None), "q": (2, None),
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
        raise ValueError("Formül çok uzun.")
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
        raise ValueError("Sözdizimi hatası: parantez ve işleçleri kontrol edin.") from None
    _check(tree, {f"__c{i}" for i in range(len(names))})
    if not names:
        raise ValueError("Formülde en az bir [kanal] olmalı.")
    return tree, names


def _check(node, channels):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return
    if isinstance(node, ast.Name) and (node.id in channels or node.id == "pi"):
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
            raise ValueError(f"{name}() {FUNCTIONS[name][0]} değer alır.")
        if name == "q":
            value, unit = node.args
            if not (isinstance(unit, ast.Constant) and isinstance(unit.value, str)):
                raise ValueError('q() kullanımı: q(42.6, "MJ/kg")')
            children = [value]
        else:
            children = node.args
    else:
        raise ValueError("Formülde izin verilmeyen bir ifade var.")
    for child in children:
        _check(child, channels)


def evaluate(text, channels, unit=""):
    """channels: ad -> (x, y, birim, x_birimi). (x, y, birim metni) döndürür.

    Farklı zaman tabanlı kanallar ilk kanalın eksenine doğrusal olarak hizalanır.
    """
    tree, names = parse(text)
    Q = registry().Quantity
    base_x, _, _, x_unit = channels[names[0]]
    values = {"pi": np.pi}
    for i, name in enumerate(names):
        x, y, y_unit, _ = channels[name]
        if not np.array_equal(x, base_x):
            if not np.all(np.diff(x) >= 0):
                raise ValueError(f"'{name}' ekseni artan değil, hizalanamaz.")
            y = np.interp(base_x, x, y, left=np.nan, right=np.nan)
        values[f"__c{i}"] = Q(y, parse_unit(y_unit))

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
        raise ValueError(f"Birim uyuşmuyor: {e.units1} ile {e.units2}") from None
    except (pint.errors.OffsetUnitCalculusError, OverflowError, TypeError) as e:
        raise ValueError(f"Hesaplanamadı: {e}") from None
    y = np.asarray(result.magnitude, dtype=np.float64)
    if y.shape != base_x.shape:
        raise ValueError("Sonuç bir kanal değil.")
    return base_x, y, unit.strip() or f"{result.units:~P}"
