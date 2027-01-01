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

## İkinci sürüm (P2)

| İş | Nerede |
| --- | --- |
| MATLAB `.mat` (v4–v7.3) açma | `Dosya → Aç` |
| FFT, spektrogram, order analizi | `Hesap` menüsü (eksen birimsizse saniye sayılır) |
| Eğri uydurma (1–6. derece) ve hata raporu | `Hesap → Eğri uydurma` |
| Contour / 3D harita, yüzey uydurma, tam yük eğrisi | `Grafik → Harita` |
| Kalite kontrol: aralık, donmuş sinyal, eksik değer | `Hesap → Kalite kontrol`, satır: `kanal; min; max; donma süresi` |
| Yanma: IMEP, PMEP, Pmax, dp/dθ, MFB10/50/90, COV, vuruntu | `Hesap → Yanma analizi` |
| Emisyon: kuru/yaş, kütle debisi, birim, gaz gecikmesi | `Yeni hesap` şablonları, `delay([k], q(1.5,"s"))` |
| Bağlı seçim (tıklanan an diğer grafiklerde) | `Ctrl+L` |
| Rapor: PowerPoint, Word, Excel; logo ve başlık bloğu | Rapor kaydet; `Dosya → Rapor şablonu` |
| Ölçüm kataloğu | `Ctrl+K`; ek meta veri `<dosya>.meta.json` |
| Klasör izleme (yeni dosyayı otomatik alır) | `Dosya → Klasör izle` |
| Ortak, sürümlü kütüphane | `Ctrl+B` |
| Script hata ayıklama | Script penceresinde durma satırları |
| Açık/koyu tema, renk körlüğüne uygun palet | `Grafik` menüsü |

Yanma analizinde basınç birimsizse bar sayılır; açı 0° = ateşleme ÜÖN. Isı salımı tek bölgelidir (γ = 1,32).
NOx şablonlarındaki 0,001586 katsayısı dizel ham egzoz içindir; başka yakıt veya gaz için değiştirin.

Rapor şablonu (`*.template.json`):

```json
{"company": "Kurum", "title": "Motor testi", "logo": "logo.png", "fields": {"Motor": "K9", "Test no": "42"}}
```

Okuyucu eklentisi (`%APPDATA%\olcum-analiz\plugins\ad.py`). Eklenti tam yetkiyle çalışır: yalnız güvendiğiniz kodu koyun.

```python
SUFFIXES = (".xyz",)

def read(path):
    return [("Devir", "rpm", x, y)]  # (ad, birim, x, y)
```

ASAM ATF/ODS henüz okunmuyor.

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
`--jobs 4` paralel iş sayısı, `--format pdf|png|svg|pptx|docx|xlsx` rapor biçimi.

Arayüzsüz script (eklenen kanallar parquet, çıktı `script_gunlugu.txt`):

```
olcum-analiz.exe --script hesap.py --input a.mf4 b.csv --out C:\sonuc
```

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
