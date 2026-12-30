# İddaa Oran Arşivi ve Benzer Oran Skor Sorgulama

Türkiye yasal iddaa bültenindeki **futbol** ve **basketbol** maçlarının **maç öncesi son (kapanış)
oranlarını** doğrudan **iddaa.com**'dan arşivler, maç bitince **İY / MS skorlarını** yine iddaa.com
sonuç servisinden eşleştirir. Bahis oynarken "bu orandaki maçlar geçmişte nasıl bitti?" sorusunu
web paneli veya komut satırından yanıtlar.

## Veri dürüstlüğü — önce bunu okuyun

* **Tüm oranlar ve skorlar gerçek iddaa.com verisidir.** Sistem, iddaa.com web sitesinin kendi
  kullandığı herkese açık JSON servislerini okur (robots.txt tüm botlara `Allow: /` veriyor):
  * Bülten: `sportsbookv2.iddaa.com/sportsbook/events?st=1|2`
  * Sonuçlar: `statisticsv2.iddaa.com/live-results?sportId=1|2&date=YYYYMMDD`
* Arşive kaydedilen oran, sitede gösterilen oranla aynı alandır (`odd`). 30.12.2026'da
  Coventry–Brentford için ekran ile kayıt karşılaştırıldı: 3.89 / 3.64 / 1.57, İY 4.22 / 2.26 / 2.03,
  2.5 Alt/Üst 2.10 / 1.43 — birebir aynı.
* **Arşiv boş başlar ve gün gün dolar.** iddaa'nın sonuç servisi yalnızca son ~3 günü veriyor,
  geçmiş oranları hiç vermiyor. Bu yüzden geçmişe dönük doldurma yapılamaz ve yapılmaz; hiçbir
  tahmini/uydurma veri üretilmez. Anlamlı istatistik için birkaç hafta–ay birikim gerekir.
  Panel örneklem azsa bunu açıkça uyarı olarak gösterir.
* Bu resmi bir API değildir; iddaa servis adreslerini veya yapısını değiştirebilir. Sistem bunu
  algılar (`SchemaError`), o çalıştırmada hiçbir şey yazmaz ve mevcut arşivi korur.
  Çözüm için: `python scripts/capture_fixtures.py` + `python -m pytest` ile neyin değiştiğini görün.
* Geçmiş istatistik gelecekteki sonucu garanti etmez.

## Kurulum (Windows, ilk çalıştırma)

```powershell
python -m pip install -r requirements.txt
```
```powershell
python -m pytest -q
```
```powershell
python -m iddaa_arsiv collect
```
```powershell
python -m iddaa_arsiv serve
```
Tarayıcıda: http://127.0.0.1:8000

`collect` bir kez çalıştırıldığında o anki bülteni (≈ 200-250 maç) kaydeder. Bilgisayar kapalıyken
de düzenli çalışması için **[DEPLOY.md](DEPLOY.md)** → GitHub Actions (ücretsiz) kurulumunu yapın.

## Ana sayfa: yan yana oran tablosu

Futbol: `Tarih | Maç | MS 1 | X | MS 2 | 2.5 Alt | 2.5 Üst | İY | İY 1 | İY X | İY 2 | MS`
(basketbol: MS 1 | MS 2 | Çizgi | Alt | Üst …). Başlığın hemen altındaki satır arama satırıdır:
istediğiniz kutuya oran (ör. MS 1 = 1.85), İY/MS kutusuna skor (ör. 1-0) veya takım/lig yazıp
Enter'a basın; boş kutu filtre değildir. Tolerans ±0.02 – ±0.20 seçilir. Önce bültende bu oranlara
benzeyen maçlar, sonra arşivdeki bitmiş benzer maçlar (gerçekleşen sonucun oranı yeşil) ve
üstte yüzdelik özet gelir.

## Telefondan bakmak (web sitesi)

**https://mehmetsrs.github.io/iddaa-oran-arsivi/** — ücretsiz GitHub Pages. Bilgisayar gerekmez;
takip döngüsü her ~10 dakikada `docs/data/*.json` dosyalarını güncelleyip gönderir, site kendiliğinden
yenilenir. Aynı yan yana tablo ve arama satırı; bir bülten maçına dokununca oranlar kutulara gelir ve
tüm Alt/Üst çizgileri ile skor oranları açılır. Telefonda tarayıcı menüsünden "Ana ekrana ekle" ile
uygulama gibi kullanılabilir. Arşiv seçimi "son 2 yıl" (hızlı) veya "tüm yıllar".

## Canlı maçlar

Telefon sitesinin en üstünde şu an oynanan maçlar listelenir (🔴): dakika (basketbolda periyot), canlı
skor (MS sütununda kırmızı), maç başı oranları ve maç devre arasına girince devre arası oranları.
Maç içinde sürekli değişen canlı oranlar gösterilmez; yalnızca maç başı ve devre arası. Sayfa açıkken
her dakika yenilenir; canlı maç varken veri 5 dk'da bir, devre arasında 3 dk'da bir gönderilir.

## Devre arası oranları (2. yarı)

İlk yarı bitince iddaa canlı oranları devre skoruna göre yeniler. Sistem maçları canlı sonuç
servisinden izler (iddaa'nın kendi durum kodları: futbolda 4/49 = "D.A", basketbolda 25/49 = "ARA") ve
**devre arası boyunca her turda (90 sn)** o maçın canlı oranlarını çeker; 2. yarı başlayınca son devre
arası değerinde kalır. Pazar adları iddaa'nın resmi listesinden (`sportsbook/get_market_config`):

* Futbol: **D.A. Maç Sonucu 1/X/2** (4_4), **2. Yarı Sonucu 1/X/2** (4_321) ve devre skoruna göre
  yenilenen **Alt/Üst** çizgileri (4_14). iddaa'da ayrı bir "2. Yarı Alt/Üst" pazarı yoktur; 2. yarıda
  gereken gol = çizgi − devre golleri (tabloda "2Y" olarak yazılır, ör. İY 1-0'da 2.5 → 2Y 1.5).
* Basketbol: D.A. Maç Sonucu 1/2 ve canlı Toplam Sayı Alt/Üst (iddaa basketbolda 2. yarı sonucu açmaz).
* **Parantez içi = aynı pazarın maç öncesi (kapanış) oranı**: Maç Sonucu, 2. Yarı Sonucu (iddaa 2_36)
  ve aynı Alt/Üst çizgisi.

Tabloda kahverengi başlıklı sütunlar bunlardır; arama satırına yazılarak süzülebilir. Bitmiş maçlarda
gerçekleşen sonuç yeşil yanar. Telefon sitesinin en üstünde son 6 saatte devre arasına giren maçlar
ayrıca listelenir; devre arasında site 3 dk'da bir güncellenir. 30.12.2026 Benfica B – Sporting B
devre arasında iddaa ekranıyla birebir karşılaştırıldı. Bu özellikten önceki maçlarda sütunlar boştur.

## Sürekli takip (ne kadar yakın çekiliyor?)

`python -m iddaa_arsiv watch` maça yaklaştıkça sıklaşan bir döngüdür: 20 dk içinde başlayacak maç
varsa 90 sn'de bir, 75 dk içinde veya oynanmakta olan maç varsa 3 dk'da bir, aksi halde 10 dk'da bir
çeker. Kapanış oranı başlama anından önceki son başarılı çekimdir; devre arası skoru ve maç sonu
birkaç dakika içinde gelir. GitHub Actions'ta: **public repo** = sürekli takip (ücretsiz, sınırsız
dakika), **private repo** = 30 dakikada bir tek tur (ücretsiz 2000 dk/ay sınırı).

## Günlük kullanım (en kolay yol)

Masaüstündeki **İddaa Sorgula** kısayoluna (veya klasördeki `Sorgula.bat`'a) çift tıklayın.
Arşiv GitHub'dan güncellenir ve panel tarayıcıda kendiliğinden açılır.

1. **Bültendeki maça dokunun.** Ana sayfada yaklaşan maçlar saatiyle listelenir; üstteki kutuya
   takım veya lig adı yazarak süzebilirsiniz. Maça dokununca o maçın oranlarına benzer (±0.10)
   bitmiş maçların sonucu düz Türkçe özetlenir: ev sahibi / beraberlik / deplasman yüzdeleri,
   Alt/Üst yüzdesi, en sık skor, en sık İY/MS ve oranların ima ettiği olasılıkla karşılaştırma.
2. **Bültende olmayan maç için** oranları tek kutuya boşlukla yazın: futbol `1.85 3.40 4.20`,
   basketbol `1.45 2.70` (virgül de olur).
3. Maç sayfasının üstünde o maçın **iddaa maç öncesi son oranları** durur: Maç Sonucu,
   İlk Yarı Sonucu, tüm **Alt/Üst** çizgileri (futbolda 0.5–4.5), tüm **İlk Yarı Alt/Üst**
   çizgileri, **Maç Skoru** ve **İlk Yarı Skoru** oranları (basketbolda tüm toplam sayı çizgileri).
   Altında benzer maçların her gol çizgisine göre Alt/Üst yüzdeleri ve en sık skorlar, yanlarında
   o skorun bu maçtaki iddaa oranıyla birlikte gösterilir.
4. Sonuç sayfasındaki düğmelerle aramayı genişletin (±0.20), daraltın (±0.05), Alt/Üst
   oranını veya **İlk Yarı 1-X-2 oranlarını** da eşleştirin. Ayrıntılı skor tabloları ve benzer maç listesi "Ayrıntılı tablolar"
   altındadır.

İşiniz bitince açılan siyah pencereyi kapatın.

**Komut satırı (isteğe bağlı)**
```powershell
python -m iddaa_arsiv query --sport football --ms1 1.85 --ms2 4.10 --tol 0.10 --line 2.5
```
Diğer seçenekler: `--msx`, `--under`, `--over`, `--ou-tol`, `--league "Süper Lig"`,
`--max-minutes 60`, `--json`. Örneklem uyarıları: `< 20` maç **ÇOK AZ ÖRNEK**, `< 50` **az örnek**.

## Kapanış oranı ve skor eşleştirme mantığı

1. Her çalıştırmada bülten çekilir; **yalnızca henüz başlamamış** maçlar işlenir (canlı oran
   kapanış sayılmaz). Oran değiştiyse `odds_snapshots`'a yeni satır eklenir ve `matches` içindeki
   kapanış alanları güncellenir; `closing_captured_at` ve `closing_minutes_before` kaydedilir.
2. Maç saati geldiğinde (`kickoff - LOCK_MINUTES_BEFORE`) `locked=1` olur. Kilitli maçın kapanış
   oranları **bir daha asla değişmez**. Ertelenen (skoru olmayan, tarihi ileri alınmış) maçın kilidi açılır.
3. Sonuç servisi bugün + önceki 2 gün için taranır. `phase=2` (bitti) maçlar `FINISHED` olur,
   İY ve MS skorları yazılır; ilk yarısı bitmiş canlı maçlar `HT` olur. Eşleşme iddaa maç
   kimliğiyle (`iddaa:<eventId>`), yoksa spor + TR günü + normalize takım adıyla yapılır.
   Sonuç beslemesi arşivde olmayan maç açmaz.
4. Skor kuralları (gerçek veriyle doğrulandı): futbolda MS = normal süre skoru (iddaa MS 90 dk);
   basketbolda MS = **uzatmalar dahil** (iddaa "Uzt. Dahil"); basketbolda İY yoksa 1.+2. çeyrek
   toplamı. Uzatma skoru henüz işlenmemiş (berabere görünen) basketbol maçı yazılmaz, sonraki
   çalıştırmada tekrar denenir.
5. Durum geri gitmez (FINISHED → SCHEDULED olmaz).

**Ek kapanış pazarları** (`matches` satırında `ou_lines`, `ht_ou_lines`, `score_odds`, `ht_score_odds`): Maç Skoru, İY Skoru ve tüm Alt/Üst / İY
Alt/Üst çizgileri iddaa'da yalnızca maç detayında (`sportsbook/event/<id>`) bulunur. Maç başına bir
istek gerektirdiği için yalnızca başlamasına `DETAIL_WINDOW_MINUTES` (vars. 150) dk kalan maçlar
için çekilir; kapanış için önemli olan da bu son saatlerdir. Bu oranlar da maç başlayınca kilitlenir.
Bülten listesinden gelen çizgiler ise her çalıştırmada kaydedilir.

Pazarlar: Futbol `Maç Sonucu`, `Alt/Üst` (ana çizgi 2.5), `1. Yarı Sonucu`, `1. Yarı Alt/Üst`
(1.5, yoksa en dengeli çizgi). Basketbol `Maç Sonucu (Uzt. Dahil)` (X = boş), `Toplam Sayı Alt/Üst`,
`1. Yarı Sonucu`, `1. Yarı Toplam Sayı Alt/Üst`.

## Hata toleransı

* HTTP: zaman aşımı, 408/429/5xx için üstel geri çekilme + jitter, `Retry-After` desteği, aynı
  sunucuya istekler arası en az `HTTP_MIN_INTERVAL` sn. Bir çalıştırma ≈ 9 istek yapar.
* Her uç nokta ayrı denenir: biri çökse diğerleri işlenir, hata `collector_runs` tablosuna ve loga yazılır.
* Bir beslemedeki kayıtların %50'den fazlası şemaya uymazsa o besleme hiç yazılmaz.
* Her besleme ayrı SAVEPOINT içinde yazılır; hata olursa yalnızca o besleme geri alınır.
* Çalıştırma öncesi `data/backups/last_good.sqlite` alınır; sonrasında bütünlük kontrolü başarısızsa
  geri yüklenir. Hiçbir kaynaktan veri alınamazsa `collect` çıkış kodu 3 döner (Actions commit etmez).
* Arşiv: maç gününe göre günlük CSV — `data/exports/YYYY/MM/YYYY-MM-DD_matches.csv` ve
  `_snapshots.csv`. Eski günlerin dosyası değişmez; 5+ yıl birikse de dosya başına birkaç yüz KB
  kalır (toplam 5 yılda tahminen 0,5–1 GB). Arşivden silme yoktur.
  SQLite kaybolursa: `python -m iddaa_arsiv restore-csv`.

## Klasör yapısı

```
iddaa_arsiv/
  config.py          ayarlar (.env)
  models.py          normalize kayıt + doğrulama
  db.py              SQLite şema, sağlık kontrolü, yedek/geri yükleme
  http.py            retry/backoff/rate-limit HTTP istemcisi
  providers/
    base.py          Provider arayüzü (yeni kaynak eklemek için)
    iddaa.py         iddaa.com bülten + sonuç provider'ı, parser'lar, FileReplayProvider
  collector.py       kilit, snapshot, sonuç eşleştirme
  query.py           benzer oran istatistikleri
  export.py          CSV/JSON yedek ve geri kurma
  cli.py             komut satırı
  web.py             FastAPI paneli
fixtures/            iddaa.com'dan yakalanmış GERÇEK, kırpılmış örnek yanıtlar (yalnızca test)
scripts/
  capture_fixtures.py  fixtures'ı iddaa.com'dan yeniden yakalar
  test.ps1 / test.sh   testleri çalıştırır
tests/test_system.py
.github/workflows/archive.yml
Dockerfile, DEPLOY.md, .env.example, requirements.txt
```

## Testler

```powershell
powershell -File scripts\test.ps1
```
Parser testleri `fixtures/` içindeki gerçek iddaa yanıtlarıyla çalışır. Kilit ve istatistik
testleri geçici bir veritabanına açıkça test amaçlı değerler yazar; bunlar gerçek arşive karışmaz.
Fixture'lar test içindir, arşiv veritabanına yazılmaz.

## Tablolar

`matches`: match_id, match_key, source, sport, league, kickoff_utc, home, away, status
(SCHEDULED/HT/FINISHED), locked, ms_1, ms_x, ms_2, ou_line, ou_under, ou_over, ht_1, ht_x, ht_2,
ht_ou_line, ht_under, ht_over, closing_captured_at, closing_minutes_before, ht_home, ht_away,
ft_home, ft_away, created_at, updated_at.
`matches.ou_lines` vb.: tüm çizgiler `"0.5=11.2/1.01|2.5=2.1/1.43"` (çizgi=Alt/Üst), skorlar
`"1-0=7.14|1-1=5.61|diğer=17.3"` biçiminde sıkıştırılmış.
`odds_snapshots`: her oran değişikliği (fetched_at, minutes_to_kickoff, tüm oran alanları).
`collector_runs`: her çalıştırmanın özeti ve hataları.
Saatler UTC saklanır, panelde Türkiye saatiyle (UTC+3) gösterilir.

## Sorumlu oyun
Bu araç yalnızca geçmiş veriyi gösterir; kazanç garantisi vermez. 18 yaş altı bahis oynayamaz.
Yardım için: Yeşilay Danışmanlık Merkezi (YEDAM) 115.
