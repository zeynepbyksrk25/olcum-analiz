# olcum-analiz

Test ve ölçüm verisini açıp görselleştiren Windows masaüstü uygulaması.

## Şu an yapabildikleri

- MDF 3/4 (`.mf4`, `.mdf`, `.dat`) ve CSV/TXT açma
- CSV için ayraç, ondalık işareti, başlık/birim satırı, kodlama ve X ekseni seçimi
- Birden çok dosya, kanal arama, çizgi grafik, zoom ve kaydırma
- Formülle yeni kanal (`Hesap → Yeni hesap`, Ctrl+H), birim kontrolü, motor hesabı şablonları
- Kanala standart ad ve eksik birim tanımlama (kanala sağ tık)
- Alt alta paneller (ortak X ekseni), layout kaydetme ve başka ölçüme uygulama
- PDF/PNG/SVG rapor; bir klasördeki tüm ölçümlere toplu rapor ve işlem günlüğü
- Python script penceresi (`np`, `channel()`, `add()`). Script tam yetkiyle çalışır: yalnız güvendiğiniz kodu çalıştırın.

## Komut satırından toplu rapor

```
olcum-analiz.exe --layout duzen.layout.json --batch C:\olcumler --out C:\raporlar
```

Çıkış kodu: 0 başarılı, 1 bazı dosyalar hatalı veya eksik, 2 işlem başlamadı.

## Kurulum (Windows)

GitHub'da **Actions → build → son başarılı çalışma → olcum-analiz-setup** dosyasını indirin.
İndirilen zip içindeki `olcum-analiz-setup.exe` çalıştırılır.

## Geliştirme

```bash
pip install -r requirements.txt pytest
python run.py
python -m pytest
```

## Mimari

- `olcum/core.py`: veri okuma, Qt'ye bağımlı değil
- `olcum/app.py`: PySide6 arayüz, pyqtgraph grafik
- CSV parça parça Parquet önbelleğine çevrilir (`%LOCALAPPDATA%\olcum-analiz\cache`)
- MDF'ten yalnız seçilen kanal okunur
