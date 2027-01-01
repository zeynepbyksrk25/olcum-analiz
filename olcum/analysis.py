"""FFT, spektrogram, order analizi, eğri/yüzey uydurma, kalite kontrol ve emisyon yardımcıları. Qt'ye bağımlı değildir."""

import numpy as np

from . import core
from .i18n import tr


def _uniform(x, y):
    """Sonlu, eşit aralıklı sinyal ve örnekleme hızı. Aralık eşit değilse hata verir."""
    steps = np.diff(x)
    if len(y) < 16 or not (steps > 0).all() or np.ptp(steps) > 0.01 * np.median(steps):
        raise ValueError(tr("Frekans analizi için eşit aralıklı, artan eksen ve en az 16 örnek gerekir."))
    if not np.isfinite(y).all():
        raise ValueError(tr("Frekans analizi eksik değer (NaN) içeren kanala uygulanamaz."))
    return 1 / float(np.median(steps))


def spectrum(x, y):
    """Hann pencereli tek yanlı genlik spektrumu: (frekans, genlik)."""
    rate = _uniform(x, y)
    window = np.hanning(len(y))
    amplitude = np.abs(np.fft.rfft((y - y.mean()) * window)) / window.sum() * 2
    return np.fft.rfftfreq(len(y), 1 / rate), amplitude


def spectrogram(x, y, size=1024):
    """(zaman, frekans, genlik[frekans, zaman])."""
    from scipy.signal import spectrogram as stft  # yavaş yüklenir

    rate = _uniform(x, y)
    size = min(size, len(y))
    frequency, time, values = stft(y, rate, "hann", size, size * 3 // 4, scaling="spectrum", mode="magnitude")
    return time + x[0], frequency, values * 2


def order_map(x, y, rpm, samples_per_rev=64, revs=16):
    """Sinyali devir sayısına göre eşit açılı örnekler. (zaman, order, genlik[order, zaman])."""
    from scipy.signal import spectrogram as stft

    _uniform(x, y)
    if not (np.isfinite(rpm).all() and (rpm > 0).all()):
        raise ValueError(tr("Order analizi için devir her örnekte pozitif olmalı."))
    turns = np.concatenate([[0], np.cumsum((rpm[1:] + rpm[:-1]) / 120 * np.diff(x))])
    angle = np.arange(0, turns[-1], 1 / samples_per_rev)
    size = samples_per_rev * revs
    if len(angle) < size:
        raise ValueError(tr("Order analizi için en az {n} devir gerekir.", n=revs))
    signal = np.interp(angle, turns, y)
    # shortcut: açı örneklemesinde örtüşme filtresi yok; samples_per_rev/2 üstü order varsa önce lowpass uygula.
    order, turn, values = stft(signal, samples_per_rev, "hann", size, size * 3 // 4, scaling="spectrum", mode="magnitude")
    return np.interp(turn, turns, x), order, values * 2


def _report(measured, fitted):
    error = measured - fitted
    total = ((measured - measured.mean()) ** 2).sum()
    return {"RMSE": float(np.sqrt((error**2).mean())), "R2": float(1 - (error**2).sum() / total) if total else 1.0,
            "maks": float(np.abs(error).max()), "adet": measured.size}


def fit_curve(x, y, degree):
    """Polinom uydurur. (Polynomial, hata özeti) döndürür."""
    keep = np.isfinite(x) & np.isfinite(y)
    x, y = x[keep], y[keep]
    if len(np.unique(x)) <= degree:
        raise ValueError(tr("{d}. derece için en az {n} farklı X değeri gerekir.", d=degree, n=degree + 1))
    poly = np.polynomial.Polynomial.fit(x, y, degree)
    return poly, _report(y, poly(x))


def fit_surface(x, y, z, degree):
    """Toplam derecesi `degree` olan z = f(x, y) polinomu. (fonksiyon, hata özeti, terimler) döndürür."""
    keep = np.isfinite(x) & np.isfinite(y) & np.isfinite(z)
    x, y, z = x[keep], y[keep], z[keep]
    powers = [(i, j) for i in range(degree + 1) for j in range(degree + 1 - i)]
    offset = np.array([x.mean(), y.mean()]) if x.size else np.zeros(2)
    scale = np.array([np.ptp(x) or 1, np.ptp(y) or 1]) if x.size else np.ones(2)

    def matrix(a, b):
        u, v = (np.asarray(a) - offset[0]) / scale[0], (np.asarray(b) - offset[1]) / scale[1]
        return np.stack([u**i * v**j for i, j in powers], axis=-1)

    design = matrix(x, y)
    if len(z) < len(powers) or np.linalg.matrix_rank(design) < len(powers):
        raise ValueError(tr("{d}. derece yüzey için ölçüm noktaları yetersiz.", d=degree))
    coefficients = np.linalg.lstsq(design, z, rcond=None)[0]

    def surface(a, b):
        return matrix(a, b) @ coefficients

    return surface, _report(z, surface(x, y)), dict(zip(powers, coefficients))


def parse_rules(text):
    """Satır başına "kanal; min; max; donma süresi". Boş alan o denetimi kapatır; kanal * hepsi demektir."""
    rules = []
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        parts = [p.strip() for p in line.split(";")]
        try:
            name, low, high, frozen = parts + [""] * (4 - len(parts))
            values = [float(v.replace(",", ".")) if v else None for v in (low, high, frozen)]
            assert name
        except (ValueError, AssertionError):
            raise ValueError(tr("Kural satırı {n} geçersiz: {line}", n=number, line=line)) from None
        rules.append((name, *values))
    return rules


def _spans(x, mask):
    """mask'ın kesintisiz doğru olduğu aralıklar: (başlangıç x, bitiş x, örnek sayısı)."""
    edges = np.flatnonzero(np.diff(np.concatenate([[0], mask.astype(np.int8), [0]])))
    return [(x[a], x[b - 1], b - a) for a, b in edges.reshape(-1, 2)]


def check_quality(x, y, low=None, high=None, frozen=None):
    """Bulgular: (tür, başlangıç, bitiş, örnek sayısı). Tür: eksik, düşük, yüksek, donmuş."""
    found = [("eksik", *s) for s in _spans(x, ~np.isfinite(y))]
    with np.errstate(invalid="ignore"):
        if low is not None:
            found += [("düşük", *s) for s in _spans(x, y < low)]
        if high is not None:
            found += [("yüksek", *s) for s in _spans(x, y > high)]
    if frozen is not None and len(y) > 1:
        for start, end, count in _spans(x[1:], np.diff(y) == 0):
            first = x[np.searchsorted(x, start) - 1]  # donma önceki örnekte başlar
            if end - first >= frozen:
                found.append(("donmuş", first, end, count + 1))
    return found


def run_quality(source, rules):
    """Kurallardaki kanalları denetler; adı verilen kural "*" kuralının önüne geçer.

    (satırlar, hata iletileri) döndürür; satır: (kanal, tür, başlangıç, bitiş, örnek).
    """
    named = {name: rest for name, *rest in rules}
    default = named.pop("*", None)
    wanted = [(core.find_channel(source, name), rest) for name, rest in named.items()]
    if default is not None:
        taken = {c.key for c, _ in wanted} | {getattr(source, "x_name", None)}
        wanted += [(c, default) for c in source.channels if c.key not in taken]
    rows, errors = [], []
    for channel, limits in wanted:
        try:
            x, y = core.read(source, channel)
        except ValueError as e:  # metin sütunu diğer kanalları durdurmaz
            errors.append(str(e))
            continue
        rows += [(channel.label, *finding) for finding in check_quality(x, y, *limits)]
    return rows, errors


def full_load(x, y, bins=20):
    """Tam yük eğrisi: X dilimi başına en büyük Y'li ölçüm noktası."""
    edges = np.linspace(x.min(), x.max(), bins + 1)
    index = np.clip(np.searchsorted(edges, x, side="right") - 1, 0, bins - 1)
    best = [np.flatnonzero(index == b)[np.argmax(y[index == b])] for b in np.unique(index)]
    order = np.array(best)[np.argsort(x[best])]
    return x[order], y[order]
