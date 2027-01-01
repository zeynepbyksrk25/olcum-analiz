"""Arayüz dili. Kaynak metin Türkçe'dir; İngilizce karşılığı EN tablosundadır.

Kanal adları (ör. Devir, Kanal 1) veri kimliğidir, çevrilmez: layout'lar iki dilde de çalışsın.
"""

import json
import os
from pathlib import Path

LANGUAGES = {"tr": "Türkçe", "en": "English"}
language = "tr"


def _settings():
    base = os.environ.get("APPDATA") or Path.home() / ".config"
    return Path(base) / "olcum-analiz" / "ayarlar.json"


def load():
    global language
    try:
        chosen = json.loads(_settings().read_text(encoding="utf-8"))["language"]
    except (OSError, ValueError, KeyError, TypeError):
        return
    if chosen in LANGUAGES:
        language = chosen


def save(chosen):
    path = _settings()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"language": chosen}), encoding="utf-8")


def tr(text, **values):
    if language == "en":
        text = EN.get(text, text)
    return text.format(**values) if values else text


EN = {
    'Kanal ara (ad veya birim)': 'Search channels (name or unit)',
    'Birim': 'Unit',
    'Yeni hesap…': 'New calculation…',
    'Standart ad ver…': 'Set standard name…',
    'Eksik birimi tanımla…': 'Define missing unit…',
    'Sağ Y eksenine taşı / geri al': 'Move to right Y axis / back',
    'Dosya': 'File',
    'Aç…': 'Open…',
    'Layout aç…': 'Open layout…',
    'Layout kaydet…': 'Save layout…',
    'Rapor kaydet (PDF/PNG/SVG)…': 'Save report (PDF/PNG/SVG)…',
    'Toplu rapor…': 'Batch report…',
    'Dışa aktar (CSV/Excel/Parquet)…': 'Export (CSV/Excel/Parquet)…',
    'Grafik': 'Graph',
    'Yeni panel': 'New panel',
    'Etkin paneli kaldır': 'Remove active panel',
    'Grafiği temizle': 'Clear graph',
    'İmleçler A/B': 'Cursors A/B',
    'XY / histogram…': 'XY / histogram…',
    'Hesap': 'Calculate',
    'Python script…': 'Python script…',
    'İstatistik (görünen aralık)…': 'Statistics (visible range)…',
    'Layout kaydet': 'Save layout',
    'Layout aç': 'Open layout',
    'Önce bir ölçüm dosyası açın.': 'Open a measurement file first.',
    'Layout uygulanıyor': 'Applying layout',
    'Rapor kaydet': 'Save report',
    'rapor.pdf': 'report.pdf',
    'Rapor yazılıyor': 'Writing report',
    'Önce grafiğe kanal ekleyin; toplu rapor bu düzeni kullanır.': 'Add channels to the graph first; the batch report uses this arrangement.',
    'Ölçüm klasörü': 'Measurement folder',
    'Rapor klasörü': 'Report folder',
    'Toplu rapor': 'Batch report',
    'Hata': 'Error',
    'Ölçüm dosyası aç': 'Open measurement file',
    'Bu kanalın birimi dosyadan geliyor. Dönüştürmek için hesapta hedef birim verin.': "This channel's unit comes from the file. To convert it, set a target unit in a calculation.",
    'Standart ad (boş: kaldır)': 'Standard name (empty: remove)',
    'Birim (boş: kaldır)': 'Unit (empty: remove)',
    'Hesaplar yenileniyor': 'Recalculating',
    'Önce grafikteki bir kanalı seçin.': 'Select a plotted channel first.',
    'Önce grafiğe kanal ekleyin.': 'Add channels to the graph first.',
    'Grafik hazırlanıyor': 'Preparing graph',
    'Dışa aktar': 'Export',
    'veri.csv': 'data.csv',
    'Dışa aktarılıyor': 'Exporting',
    'Oturum geri yükleniyor': 'Restoring session',
    'Kurtarma': 'Recovery',
    'Uygulama düzgün kapanmamış. Önceki oturum geri yüklensin mi?': 'The application did not close cleanly. Restore the previous session?',
    'toplu rapor için layout dosyası': 'layout file for batch report',
    'ölçüm klasörü (arayüzsüz çalışır)': 'measurement folder (runs without UI)',
    'rapor klasörü': 'report folder',
    '--batch için --layout ve --out gerekir': '--batch requires --layout and --out',
    'Ölçüm Analiz {v}': 'Measurement Analysis {v}',
    'Kanal': 'Channel',
    'Rapor kaydedildi: {path}': 'Report saved: {path}',
    'Layout eksik uygulandı. Eksik kanala sağ tıklayıp standart ad verebilirsiniz:': 'Layout applied partially. Right-click a channel to give it the missing standard name:',
    '{count} rapor üretildi. Günlük: {log}': '{count} reports created. Log: {log}',
    'Eklendi: {name}': 'Added: {name}',
    'Ölçüm dosyaları (*.mf4 *.mdf *.dat *.csv *.txt *.xlsx *.parquet);;Tüm dosyalar (*)': 'Measurement files (*.mf4 *.mdf *.dat *.csv *.txt *.xlsx *.parquet);;All files (*)',
    'Okunuyor: {name}': 'Reading: {name}',
    'Dosyadaki ad: {name}': 'Name in file: {name}',
    'Hesaplanıyor: {name}': 'Calculating: {name}',
    'Kaydedildi: {path}': 'Saved: {path}',
    'Otomatik kayıt yapılamadı: {e}': 'Autosave failed: {e}',
    'Oturum eksik geri yüklendi:': 'Session restored partially:',
    'Oturum okunamadı: {e}': 'Could not read session: {e}',
    'HATA: {e}': 'ERROR: {e}',
    'Noktalı virgül ;': 'Semicolon ;',
    'Virgül ,': 'Comma ,',
    'Sekme': 'Tab',
    'Nokta .': 'Point .',
    'Türkçe Windows (1254)': 'Turkish Windows (1254)',
    'Başlığın altında birim satırı var': 'Unit row below header',
    'Sayfa': 'Sheet',
    'Ayraç': 'Delimiter',
    'Ondalık işareti': 'Decimal mark',
    'Karakter kodlaması': 'Encoding',
    'Başlık satırı': 'Header row',
    'X ekseni': 'X axis',
    'Satır numarası': 'Row number',
    'Boş': 'Empty',
    'Örnek: 2*pi*[Devir]*[Tork]': 'Example: 2*pi*[Devir]*[Tork]',
    'Boşsa sonuç birimi aynen kalır': 'Empty keeps the result unit',
    'Şablon': 'Template',
    'Ad': 'Name',
    'Formül': 'Formula',
    'Hedef birim': 'Target unit',
    'Ad boş olamaz.': 'Name must not be empty.',
    'Çalıştır (Ctrl+Enter)': 'Run (Ctrl+Enter)',
    'Kaydet…': 'Save…',
    'Kapat': 'Close',
    'Script çalışıyor': 'Running script',
    'Script aç': 'Open script',
    'Script kaydet': 'Save script',
    'Tür': 'Type',
    'X (histogramda değer)': 'X (value for histogram)',
    'Histogram için sayısal değer yok.': 'No numeric values for a histogram.',
    'Adet': 'Count',
    'İçe aktar: {name}': 'Import: {name}',
    'Yeni hesap: {name}': 'New calculation: {name}',
    'Kanallar\n(çift tıkla ekle)': 'Channels\n(double-click to add)',
    'Yeni XY / histogram: {name}': 'New XY / histogram: {name}',
    'Saçılım (scatter)': 'Scatter',
    'XY çizgi': 'XY line',
    'Histogram': 'Histogram',
    '{title} (her {step}. nokta)': '{title} (every point {step})',
    'İstatistik: görünen aralık {span}': 'Statistics: visible range {span}',
    'min': 'min',
    'maks': 'max',
    'ortalama': 'mean',
    'std': 'std',
    'P5': 'P5',
    'P50': 'P50',
    'P95': 'P95',
    'adet': 'count',
    'bulunamadı': 'not found',
    'birden çok kez var': 'exists more than once',
    "'{name}' kanalı {problem}: {file}": "Channel '{name}' {problem}: {file}",
    "Yeni kanal için kullanılmayan bir ad verin: '{name}'": "Use a name that is not taken for the new channel: '{name}'",
    'Uzantı .csv, .xlsx veya .parquet olmalı.': 'Extension must be .csv, .xlsx or .parquet.',
    'Kaynak dosyanın üzerine yazılamaz.': 'The source file cannot be overwritten.',
    'Dışa aktarılacak kanal yok.': 'No channels to export.',
    'Excel en çok 1 048 574 satır alır; CSV veya Parquet seçin.': 'Excel holds at most 1,048,574 rows; choose CSV or Parquet.',
    'Dosyada {n} başlık satırı yok.': 'The file does not have {n} header rows.',
    'Satır {n}: başlıktan fazla sütun var.': 'Row {n}: more columns than the header.',
    "Satır {n}, '{name}': beklenmeyen değer türü.": "Row {n}, '{name}': unexpected value type.",
    "'{name}' sayısal bir kanal değil.": "'{name}' is not a numeric channel.",
    'Efektif güç': 'Brake power',
    'BSFC': 'BSFC',
    'Efektif verim': 'Brake efficiency',
    'BMEP (4 zamanlı, 2 litre)': 'BMEP (4-stroke, 2 litres)',
    "Birim tanınmadı: '{unit}'": "Unknown unit: '{unit}'",
    "'{name}' ekseni artan değil, hizalanamaz.": "Axis of '{name}' is not increasing; cannot align.",
    'Kesim frekansı 0 ile {limit} Hz arasında ve artan sırada olmalı.': 'Cut-off must be between 0 and {limit} Hz, in increasing order.',
    'Pencere 1 ile {n} arasında tam sayı olmalı.': 'Window must be a whole number between 1 and {n}.',
    'Filtre için eşit aralıklı, artan eksen ve en az 28 örnek gerekir.': 'Filtering needs an evenly spaced, increasing axis and at least 28 samples.',
    'Filtre eksik değer (NaN) içeren kanala uygulanamaz.': 'A channel with missing values (NaN) cannot be filtered.',
    'Formül çok uzun.': 'Formula is too long.',
    'Sözdizimi hatası: parantez ve işleçleri kontrol edin.': 'Syntax error: check brackets and operators.',
    'Formülde en az bir [kanal] olmalı.': 'The formula needs at least one [channel].',
    'q() kullanımı: q(42.6, "MJ/kg")': 'Usage of q(): q(42.6, "MJ/kg")',
    'Formülde izin verilmeyen bir ifade var.': 'The formula contains an expression that is not allowed.',
    'Birimli değer düz sayıyla karşılaştırılamaz; örnek: [t] < q(2, "s")': 'A value with a unit cannot be compared with a plain number; example: [t] < q(2, "s")',
    'Sonuç bir kanal değil.': 'The result is not a channel.',
    '{name}() {n} değer alır.': '{name}() takes {n} values.',
    '{name}() ilk değer olarak kanal alır.': '{name}() takes a channel as first value.',
    '{name}() ayarları sabit sayı olmalı.': '{name}() settings must be constant numbers.',
    'Birim uyuşmuyor: {a} ile {b}': 'Units do not match: {a} and {b}',
    'Hesaplanamadı: {e}': 'Could not calculate: {e}',
    'Raporda çizilecek kanal yok.': 'No channels to draw in the report.',
    'Klasörde ölçüm dosyası yok.': 'No measurement files in the folder.',
    'tamam': 'ok',
    'eksikli rapor': 'incomplete report',
    'Kaynak: {path}': 'Source: {path}',
    'Oluşturma: {time}': 'Created: {time}',
    'Layout daha yeni bir sürümle kaydedilmiş.': 'The layout was saved by a newer version.',
    'Geçerli bir layout dosyası değil: {name}': 'Not a valid layout file: {name}',
    'X ekseni kanalı yok: {name}': 'X axis channel missing: {name}',
    'add(): y tek boyutlu ve x ile aynı uzunlukta olmalı.': 'add(): y must be one-dimensional and as long as x.',
    '# Kullanılabilenler: np, files (dosya adları)\n# x, y = channel("Devir")            kanal verisi (file=1: ikinci dosya)\n# add("Yeni", y * 2, unit="1/min")   yeni kanal ekler (x verilmezse ilk kanalınki)\n# print(y.mean())\n': '# Available: np, files (file names)\n# x, y = channel("Devir")            channel data (file=1: second file)\n# add("New", y * 2, unit="1/min")    adds a channel (x defaults to the first channel\'s)\n# print(y.mean())\n',
    'Düzen': 'Edit',
    'Geri al': 'Undo',
    'Yinele': 'Redo',
    'Panel {n}': 'Panel {n}',
    'Geri alınıyor': 'Restoring view',
    'Dil': 'Language',
    'Dil değişikliği uygulamayı yeniden açınca geçerli olur.': 'The language changes after you restart the application.',
}
