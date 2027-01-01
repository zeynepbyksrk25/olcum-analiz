"""Silindir basıncından yanma analizi. Açı °KA, 0 = ateşleme ÜÖN; basınç bar."""

from dataclasses import dataclass

import numpy as np

from .i18n import tr

GAMMA = 1.32  # shortcut: sabit politropik üs; sıcaklığa bağlı gamma gerekirse genişlet.


@dataclass
class Engine:
    bore: float = 86.0  # mm
    stroke: float = 86.0  # mm
    rod: float = 143.0  # mm
    ratio: float = 10.0  # sıkıştırma oranı

    def volume(self, angle):
        """Silindir hacmi, m³."""
        if not (self.bore > 0 and self.stroke > 0 and self.rod > self.stroke / 2 and self.ratio > 1):
            raise ValueError(tr("Motor ölçüleri geçersiz."))
        theta = np.radians(angle)
        radius, rod = self.stroke / 2000, self.rod / 1000
        area = np.pi * (self.bore / 2000) ** 2
        travel = radius + rod - radius * np.cos(theta) - np.sqrt(rod**2 - (radius * np.sin(theta)) ** 2)
        return self.swept / (self.ratio - 1) + area * travel

    @property
    def swept(self):
        return np.pi * (self.bore / 2000) ** 2 * self.stroke / 1000


def cycles(angle, pressure):
    """Tam çevrimleri verir: [(açı -360..360, basınç)]. Açı sarılı (-360..360) veya sürekli olabilir."""
    angle = np.unwrap(np.asarray(angle, dtype=np.float64), period=720)
    step = np.median(np.diff(angle)) if len(angle) > 1 else 0
    if not 0 < step <= 10 or not (np.diff(angle) > 0).all():
        raise ValueError(tr("Açı kanalı °KA olarak artan ve en çok 10° adımlı olmalı."))
    number = np.floor((angle + 360) / 720).astype(int)
    result = []
    for n in np.unique(number):
        mask = number == n
        local = angle[mask] - 720 * n
        if local[0] <= -360 + 1.5 * step and local[-1] >= 360 - 1.5 * step and np.isfinite(pressure[mask]).all():
            result.append((local, pressure[mask]))
    if not result:
        raise ValueError(tr("Veride tam (720°) çevrim yok."))
    return result


def peg(angle, pressure, reference):
    """Basınç sıfır seviyesi: emme AÖN (-180°) çevresindeki ortalama `reference` bara taşınır."""
    window = pressure[np.abs(angle + 180) <= 5]
    return pressure if not window.size else pressure + reference - window.mean()


def _work(volume, pressure):
    """∫p dV, joule (basınç bar)."""
    return float(((pressure[1:] + pressure[:-1]) / 2 * np.diff(volume)).sum() * 1e5)


def heat_release(angle, pressure, volume):
    """Tek bölgeli ısı salımı, kümülatif joule."""
    p = pressure * 1e5
    mid_p, mid_v = (p[1:] + p[:-1]) / 2, (volume[1:] + volume[:-1]) / 2
    steps = GAMMA / (GAMMA - 1) * mid_p * np.diff(volume) + mid_v * np.diff(p) / (GAMMA - 1)
    return np.concatenate([[0], np.cumsum(steps)])


def knock_amplitude(angle, pressure, rpm, band=(5000.0, 20000.0)):
    """-10..60° aralığında bant geçiren basıncın en büyük genliği (MAPO), bar."""
    from scipy.signal import butter, sosfiltfilt

    rate = rpm * 6 / np.median(np.diff(angle))
    high = min(band[1], 0.45 * rate)
    if not 0 < band[0] < high:
        raise ValueError(tr("Vuruntu için örnekleme hızı yetersiz: {rate} Hz", rate=f"{rate:.0f}"))
    filtered = sosfiltfilt(butter(4, (band[0], high), "bandpass", fs=rate, output="sos"), pressure)
    return float(np.abs(filtered[(angle >= -10) & (angle <= 60)]).max())


def analyse(angle, pressure, engine, reference=None, shift=0.0, rpm=None, knock_limit=1.0):
    """Çevrim başına sonuçlar: {ad: dizi}. shift: açıya eklenen ÜÖN düzeltmesi, °KA."""
    rows = []
    for local, p in cycles(np.asarray(angle) + shift, np.asarray(pressure, dtype=np.float64)):
        if reference is not None:
            p = peg(local, p, reference)
        volume = engine.volume(local)
        pumping = np.abs(local) >= 180
        gross = np.abs(local) <= 180
        # pompa çevrimi iki parçadır (egzoz sonu ve emme başı); ayrı ayrı toplanır
        pmep = sum(_work(volume[m], p[m]) for m in (local <= -180, local >= 180)) / engine.swept / 1e5
        net = _work(volume, p) / engine.swept / 1e5
        rise = np.diff(p) / np.diff(local)
        window = (local >= -30) & (local <= 90)
        heat = heat_release(local[window], p[window], volume[window])
        burnt = heat - heat[: int(np.argmax(heat)) + 1].min()
        peak = int(np.argmax(burnt))
        row = {
            "IMEP [bar]": net,
            "IMEPg [bar]": _work(volume[gross], p[gross]) / engine.swept / 1e5,
            "PMEP [bar]": pmep,
            "Pmax [bar]": p.max(),
            "θPmax [°KA]": local[int(np.argmax(p))],
            "dp/dθ max [bar/°KA]": rise[gross[:-1] & ~pumping[1:]].max(),
            "Q [J]": burnt[peak],
        }
        for percent in (10, 50, 90):
            target = burnt[peak] * percent / 100
            # en yüksek değerden geriye doğru ilk geçiş: gürültüdeki erken sıçramalar sayılmaz
            below = np.flatnonzero(burnt[: peak + 1] < target)
            row[f"MFB{percent} [°KA]"] = (np.interp(target, burnt[below[-1] : below[-1] + 2],
                                                    local[window][below[-1] : below[-1] + 2])
                                          if below.size and burnt[peak] > 0 else np.nan)
        if rpm:
            row["MAPO [bar]"] = knock_amplitude(local, p, rpm)
            row["Vuruntu"] = float(row["MAPO [bar]"] > knock_limit)
        rows.append(row)
    return {key: np.array([row[key] for row in rows], dtype=np.float64) for key in rows[0]}


def summary(table):
    """Sütun başına (ortalama, standart sapma, COV %). Vuruntu için ortalama = vuruntulu çevrim oranı."""
    result = {}
    for name, values in table.items():
        values = values[np.isfinite(values)]
        if values.size:
            mean, std = values.mean(), values.std()
            result[name] = (mean, std, std / abs(mean) * 100 if mean else np.nan)
    return result
