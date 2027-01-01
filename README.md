# olcum-analiz

Test ve ölçüm verisini açıp görselleştiren Windows masaüstü uygulaması.

## Şu an yapabildikleri

- MDF 3/4 (`.mf4`, `.mdf`, `.dat`), CSV/TXT, Excel (`.xlsx`) ve Parquet açma
- CSV için ayraç, ondalık işareti, başlık/birim satırı, kodlama ve X ekseni seçimi
- Birden çok dosya, kanal arama, çizgi grafik, zoom ve kaydırma
- Formülle yeni kanal (`Hesap → Yeni hesap`, Ctrl+H), birim kontrolü, motor hesabı şablonları
- Kanala standart ad ve eksik birim tanımlama (kanala sağ tık)
- Eğri stili (renk, çizgi, kalınlık) ve panel ayarları: başlık, Y ekseni adı ve sınırları, limit çizgileri, açıklamalar
- XY, saçılım, histogram, çubuk grafik, tablo, tekil değer göstergesi
- Farklı zaman tabanlarında kanal başına interpolasyon: doğrusal, önceki değer, en yakın
- MDF kanal grupları; ad, birim, grup ve açıklamada arama
- Sürükle-bırak paneller (ortak X ekseni): başlığından taşıyın, kenarından boyutlandırın, üst üste bırakınca sekme olur; kanal listesinden panele kanal sürükleyin
- Geri al / yinele (Ctrl+Z, Ctrl+Y): panel ve grafik değişiklikleri (formül ve eşleme geri alınmaz)
- Layout (panel yerleşimi dahil) kaydetme ve başka ölçüme uygulama
- Türkçe ve İngilizce arayüz (`Dil / Language` menüsü, yeniden başlatınca geçerli olur)
- PDF/PNG/SVG rapor; bir klasördeki tüm ölçümlere toplu rapor ve işlem günlüğü
- Python script penceresi (`np`, `channel()`, `add()`). Script tam yetkiyle çalışır: yalnız güvendiğiniz kodu çalıştırın.

## Analiz

- Dışa aktarma: grafikteki kanallar CSV, Excel veya Parquet olarak (`Dosya → Dışa aktar`)
- İmleçler A/B (Ctrl+I), görünen aralığın istatistiği, XY / saçılım / histogram, sağ Y ekseni
- Uygulama düzgün kapanmazsa sonraki açılışta oturum geri yüklenebilir

## Formül işlevleri

| İşlev | Örnek |
| --- | --- |
| Filtre (4. derece Butterworth, sıfır faz) | `lowpass([p], 50)`, `highpass([p], 5)`, `bandpass([p], 10, 200)` |
| Hareketli ortalama / sapma (örnek sayısı) | `movavg([n], 100)`, `movstd([n], 100)` |
| Koşulla ayıklama | `keep([n], movstd([n], 100) < q(10, "rpm"))` |
| Diğer | `abs sqrt exp log log10 sin cos tan min max where cumsum ddt integral q pi nan` |

Birimi olan bir kanalı sayıyla karşılaştırırken birim verin: `[t] < q(2, "s")`.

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
