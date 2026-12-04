# Kıyaslama ve sprint planı

Tarih: 30 Kasım 2026. Bu belge üç soruya cevap verir: dünyada benzerleri ne yapıyor, bu araç içeride çalışan bir şeye dönüşür mü, ve iş hangi sırayla yapılır. Aracın ne olduğu için `BILGILER.md` dosyasına bak.

Fiyat ve özellik bilgileri arama sonuçlarından alındı; çoğu satıcının ya da uygulama mağazasının kendi anlatımıdır, bağımsız doğrulama değildir. Kaynaklar belgenin sonunda. Sprint süreleri tahmindir.

## 1. Kısaca

- **İçeride çalışan bir araç olur.** En güçlü olduğu yer ses: meditasyon, uyku hikâyesi, podcast, nefes ve ses manzarası.
- **Hazır bir ürün bu işin tamamını yapmıyor.** Parçalar satın alınır (ses, avatar, stok görüntü). İki dilli metin, koç sesi, kural denetimi, saniyesi saniyesine duraklama ve uygulamaya aktarma bir arada hiçbir üründe yok.
- **Ayrı backend, ayrı web, ayrı mobil yazılmaz.** Blue Therapy uygulamasında bunların hepsi var. Üretici o uygulamanın admin paneline bağlanır.
- **Video en sona kalır.** Yapay zekâ videosu insan bedenini hâlâ yanlış çizebiliyor; yoga ve pilates duruşu için güvenilir değil.
- **MVP beş sprint:** motoru gerçek servislerle kanıtla, backend, üretici işçisi, admin sayfası, mobil ve web etiketi. İlk içerik türü meditasyon.

## 2. Dünya örnekleri

| Kim | Ne yapıyor | Bize benzerliği | Çıkan ders |
|---|---|---|---|
| **Calm** | İçeriği insanlar yazıyor, ünlü seslendirmenler okuyor. Yapay zekâyı yazım sürecinde yardımcı olarak kullandığını söylüyor. 2023'te bir kez, ailesinin izniyle, hayatta olmayan bir oyuncunun sesini kopyaladı ve eleştiri aldı. | Düşük | Büyük marka kütüphaneyi yapay zekâya bırakmıyor. Ses kopyalama itibar riski taşıyor. |
| **Headspace (Ebb)** | Yapay zekâ sohbet arkadaşı. Yeni içerik üretmiyor; kullanıcıyı dinleyip hazır kütüphaneden öneriyor. | Düşük | Yapay zekânın güvenli kullanımı öneri ve eşlik; üretim değil. |
| **Insight Timer** | Eğitmen içeriklerinde yapay zekâ anlatımını yasaklıyor: ana ses gerçek insan olmalı. Yapay zekâ müziği yalnız arka planda serbest. | Ters yönde | Pazarda yapay zekâ sesine karşı duranlar var. İçeriği açıkça etiketlemek şart. |
| **Meditopia** | "Soul" adlı yapay zekâ koçu var (sohbet). Kütüphanenin yapay zekâyla üretildiğine dair bir bilgi bulunamadı. | Düşük | En yakın yerli rakip de yapay zekâyı sohbette kullanıyor. |
| **Yapay zekâ meditasyon uygulamaları** (wellKnell, Dojo, Guided ve benzerleri) | Her kullanıcı için o anda kısa bir seans üretiyor: metin ve yapay ses, çoğu yalnız ses. | Yüksek (ses hattımıza) | Aynı teknoloji, ama onlar denetimsiz ve anlık üretiyor. Bizim farkımız: önceden üretim, kural denetimi ve insan onayı. |
| **Balance** | Üretmiyor; binlerce kayıtlı ses parçasından kişiye özel seans birleştiriyor. | Orta | Kişiselleştirme, üretmeden de yapılabiliyor. İleride üretilen parçalar böyle birleştirilebilir. |
| **Endel** | Sanatçıların verdiği kısa ses parçalarından, cihazda anlık ses manzarası kuruyor. | Orta (ses manzarasına) | Ses manzarası için döngü ve katman yaklaşımı doğru yol. |
| **HeyGen, Synthesia** | Konuşan sunucu videosu: bir yüz ve bir metin ya da ses dosyasından dudak hareketli video. Sahne ve tam beden hareketi üretmiyor. | Orta (koç tanıtımına) | Koçun konuştuğu kısa videolar için hazır araç var. Duruş gösterimi için yok. |
| **Video modelleri** (Veo, Sora, Kling, Wan) | Metinden video. 2026 ölçümleri (HumanScore, HuM-Eval) hâlâ fazladan uzuv, kemik boyu kayması ve eklem hatası buluyor. | Yüksek (video hattımıza) | Yoga ve pilates duruşu yapay zekâ videosuna bırakılamaz. Yalnız kısa ara görüntü ve ambiyans. |
| **Açık kaynak hatlar** (MoneyPrinterTurbo, ShortGPT) | Konu → metin → ses → stok görüntü → kurgulanmış kısa video. Görüntü üretilmiyor, stoktan alınıyor. Web arayüzü ve API'si var. | Yüksek (mimariye) | Bizim hattımızla aynı zincir. Web arayüzü, toplu üretim ve stok görüntü bu işin standart parçaları. |
| **Duolingo** | Kendi iç içerik sistemiyle bir yılda 148 yeni kurs çıkardı: tek temel içerik, dillere uyarlama, yapay zekâyla üretim ve denetim. Kalite konusunda tepki de aldı. | Yüksek (iç araç fikrine) | İç içerik fabrikası işliyor. Kalite kapısı ve insan onayı olmazsa itibar kaybı geliyor. |
| **Arcads, Creatify** | Reklam için yapay zekâ oyunculu kısa videolar. Aylık yaklaşık 39–220 dolar. | Düşük | Yalnız reklam içindir; kütüphane içeriği üretmez. |

### Bizim durumumuz

| Konu | btgen | Dünyadaki örnekler |
|---|---|---|
| Kurallı, iki dilli metin üretimi | Var | Benzer |
| Kural denetimi (nefes süresi, tıbbi iddia, tempo) | Var | Görünmüyor; bizde daha iyi |
| Saniyesi saniyesine duraklama ve ölçüm | Var | Bizde daha iyi |
| İnsan onayı adımı | Yalnız video için var | Duolingo'da var |
| Web arayüzü | Yok | Açık kaynak hatlarda bile var |
| Toplu üretim ve iş kuyruğu | Yok (yalnız seri) | Var |
| Uygulamaya aktarma | Yok | İç araçlarda var |
| Gerçek servislerle kanıt | Yok | Hepsi canlıda |
| Duruş videosu | Yapay zekâ ile deniyor | Kimse güvenilir yapamıyor |

## 3. Uygulamada zaten olanlar

Blue Therapy uygulamasının deposu 30 Kasım'da okundu (yalnız okuma). Üreticinin yeniden yazması gerekmeyen parçalar:

- Admin paneli, admin yetkisi, işlem kaydı ve ücretli işlemler için hız sınırı.
- Yapay zekâ çağrıları için maliyet defteri ve günlük bütçe kapısı.
- ElevenLabs ile seslendirme ve admin panelinden başlatılan arka plan üretimi.
- Kapak görseli üretimi ve TR/EN dışındaki dillere çeviri.
- İçerik tabloları: meditasyon, uyku hikâyesi, nefes, ses manzarası, podcast, ders. Hepsinde taslak ve yayın durumu var.
- Dosya yükleme, tür denetimi ve premium dosyalar için süreli bağlantı.
- Mobil ve web oynatıcıları.

Eksik olanlar:

- Üretim işi kaydı (istek, durum, çıktı, maliyet, onaylayan).
- İstek formu ve iş takibi için admin sayfası.
- "Yapay zekâ ile hazırlandı" işareti.
- Altyazı alanı ve oynatıcıda altyazı desteği.
- Video üretimi ve büyük video barındırma.
- Uyku hikâyesi, nefes ve ses manzarasında ayrı İngilizce ses alanı. Yalnız meditasyonda var; bu yüzden ilk içerik türü meditasyon.

Dikkat: uygulamanın kendi seslendirme hattı var. İki ayrı ses ayarı oluşmasın diye koçların ses kimlikleri ve ses ayarları tek yerden, uygulamadan gelir; üretici bunları iş isteğiyle alır, kendi dosyasında tutmaz.

## 4. Karar ve mimari

**Yapılır:** ses içerikleri, iki dilli, insan onayıyla, etiketli.

**Şimdilik yapılmaz:**

- Yoga ve pilates duruşunun yapay zekâ videosu.
- Premium video (uygulamada barındırma altyapısı yok).
- Kullanıcıya anlık, denetimsiz üretim.
- Gerçek bir kişinin sesinin ya da yüzünün kopyalanması.

**Mimari: işçi çeker, üretir, yükler.**

```
Admin paneli ──istek──▶ Backend (iş kaydı) ◀──sıradaki işi çeker── btgen işçisi
                              │                                        │
                              │◀──────── metin, ses, rapor yükler ─────┘
                              ▼
                    Admin: dinle, onayla ──▶ taslak içerik ──▶ mobil ve web
```

Neden böyle:

- Sunucuya Python ve `ffmpeg` kurmak gerekmez. İşçi önce Mac'te çalışır, sonra istenirse ayrı bir makineye taşınır.
- Dışarıya açık yeni bir kapı açılmaz; işçi yalnızca backend'e gider.
- İşçi durursa iş kaybolmaz; kira süresi dolan iş yeniden sıraya girer.

## 5. Sprint planı

Her sprint yaklaşık bir haftalık iş olarak düşünüldü. Sprint 0–4 MVP'dir.

| Sprint | Katman | Hedef | Depo |
|---|---|---|---|
| 0 | AI motoru | Gerçek servislerle bir meditasyon üret | bu depo |
| 1 | Backend | İş kaydı, admin uçları, işçi uçları | uygulama |
| 2 | AI servis | `btgen worker`: çek, üret, yükle | bu depo |
| 3 | Admin | "İçerik üret" sayfası | uygulama |
| 4 | Mobil ve web | Etiket, oynatma doğrulaması | uygulama |
| 5 | Hepsi | Diğer ses türleri ve seri | ikisi |
| 6 | Hepsi | Video (yalnız ücretsiz tanıtım) | ikisi |

### Sprint 0: Motoru kanıtla

Şu an motor yalnızca sahte servislerle çalıştı. Üstüne bir şey kurmadan önce gerçek çıktı görülmeli.

1. `.env` dosyasına Gemini ve ElevenLabs anahtarları.
2. Bir koçun ses kimliği (uygulamadaki koç kaydından).
3. Kaptan adresi yoksa YouTube bilgileri adımını Gemini'ye yönlendir.
4. Beş dakikalık bir meditasyon için `--real --text-only`; metni oku, denetim sonucuna bak.
5. Aynı bölüm için `--real` (ses dahil, video yok); dinle.
6. Çıkan hataları düzelt; bölüm başına gerçek maliyeti yaz.

**Bitti sayılır:** bir meditasyonun Türkçe ve İngilizce sesi gerçek servislerle üretildi, denetimden geçti, dinlendi, maliyeti biliniyor.

### Sprint 1: Backend

1. Yeni tablo: üretim işi (istek, içerik türü, durum, kira bilgisi, maliyet, hata, isteyen, onaylayan, çıktı dosyaları).
2. Meditasyon tablosuna "yapay zekâ ile hazırlandı" alanı.
3. Admin uçları: iş oluştur, listele, ayrıntı, iptal, onayla, reddet. Onay, taslak bir meditasyon kaydı oluşturur; yayını mevcut düzenleme formu yapar.
4. İşçi uçları: sıradaki işi kirala, ilerleme bildir, dosya yükle, bitir ya da hata bildir.
5. İş başlamadan önce bütçe denetimi; işçinin bildirdiği maliyet mevcut deftere yazılır.
6. Olumlu ve olumsuz entegrasyon testleri.

**Bitti sayılır:** sahte bir işçi betiğiyle bir iş sıradan onaya kadar gidiyor ve taslak meditasyon oluşuyor; yetkisiz istekler reddediliyor.

### Sprint 2: AI servis (btgen işçisi)

1. `btgen worker` komutu: işi çek, hattı çalıştır, dosyaları yükle, durumu bildir.
2. İstek backend'den gelir; koçun ses kimliği ve ayarları da istekle gelir.
3. Çıktı eşlemesi: başlık, açıklama, etiketler, süre, Türkçe ve İngilizce ses, metin, bölüm zamanları.
4. Kesilen iş kaldığı adımdan sürer (mevcut adım önbelleği).
5. İş başına ve gün başına harcama sınırı; sınır aşılırsa iş başlamaz.
6. Sahte backend ile testler.

**Bitti sayılır:** API'den oluşturulan iş, Mac'te çalışan işçi tarafından üretiliyor ve uygulamada taslak olarak görünüyor.

**Durum (5 Aralık 2026):** işçi yazıldı ve sahte backend ile test edildi (altı maddenin hepsi). Arayüz [ISCI_SOZLESMESI.md](ISCI_SOZLESMESI.md) dosyasında. Gerçek backend ile deneme Sprint 1'i, ücretli üretim Sprint 0'ı bekliyor.

### Sprint 3: Admin sayfası

1. "İçerik üret" sayfası: kategori, alt kategori, seviye, süre, konu, koç.
2. Göndermeden önce tahmini maliyet.
3. İş listesi: durum, süre, maliyet.
4. İş ayrıntısı: Türkçe ve İngilizce metin, ses oynatıcı, denetim sonucu.
5. Düğmeler: onayla, reddet, yeniden üret.
6. Onaydan sonra mevcut meditasyon formuna bağlantı.

**Bitti sayılır:** panelden bir meditasyon isteniyor, dinleniyor, onaylanıyor ve mevcut formdan yayınlanıyor.

### Sprint 4: Mobil ve web

1. Mobil içerik sayfasında ve web sitesinde "Yapay zekâ ile hazırlandı" etiketi; dil dosyaları.
2. Üretilen sesin iki dilde, kilit ekranında ve premium kilitle çaldığının doğrulanması.
3. Yeni ekran yok; üretilen içerik normal içerik gibi görünür.

**Bitti sayılır:** üretilen meditasyon telefonda iki dilde, etiketiyle çalıyor. Etiket için mağaza sürümü gerekir.

### Sprint 5: Diğer ses türleri ve seri

1. Uyku hikâyesi ve podcast bölümü (podcastte bölüm zamanları ve metin alanı hazır).
2. Uyku hikâyesi, nefes ve ses manzarası için İngilizce ses alanı kararı.
3. Seri: tek istekten birden çok iş; seri için toplam bütçe.
4. Müzik kaynağı kararı (hazır dosya ya da üretim).

### Sprint 6: Video (yalnız ücretsiz tanıtım)

1. Koçun konuştuğu kısa tanıtım: metinden video yerine avatar aracı (ses dosyasından dudak hareketi).
2. Ambiyans: stok görüntü ve kısa döngüler.
3. Admin'de çekim onay ekranı.
4. Çıktı elle YouTube'a "Liste dışı" yüklenir; uygulamaya bağlantısı girilir.
5. Premium video ve duruş videosu kapsam dışı kalır.

## 6. Güvenlik temeli

Kontroller red-team kataloğundandır. Hepsinin durumu şu an "Doğrulanacak"; her sprintte ilgili olanlar için en az bir olumlu ve bir olumsuz test yazılır.

| Kontrol | Bu işte anlamı | Sprint |
|---|---|---|
| KEY-01, KEY-02 | Anahtarlar yalnız `.env` içinde; depo herkese açık olduğu için hiçbir anahtar, ses kimliği ya da iç adres dosyalara yazılmaz. Yer tutucu anahtarla servis başlamaz. | 0 |
| AI-03, RES-01 | Her ücretli çağrı deftere yazılır; iş ve gün başına bütçe çağrıdan önce denetlenir. Fiyatı bilinmeyen modelle iş başlamaz. | 0, 1, 2 |
| LOG-01, LOG-02 | İş oluşturma, onay, ret ve işçi girişleri kayda geçer; kayıtlarda anahtar ve kişisel veri olmaz. | 0, 1 |
| AZ-01, AZ-05 | Üretim başlatma ve onay yalnız yetkili admin rolünde; ücretli işlem en üst rolde. | 1 |
| ARC-04 | İşçinin kendi kimliği vardır; yalnız iş uçlarına erişir, admin uçlarına erişemez. Admin oturumu da işçi uçlarını kullanamaz. | 1 |
| API-01, API-02 | Yeni uçların listesi tutulur; işçi yalnız kendi kiraladığı işin alanlarını yazabilir. | 1 |
| FIL-01 | Yüklenen dosya önce işin karantina klasörüne düşer; tür, içerik imzası ve boyut denetlenir; onaydan önce yayınlanamaz. | 1 |
| FIL-04 | Onaylanan premium dosya yalnız süreli bağlantıyla açılır. | 4 |
| EXT-01 | İşçi yalnız ayarlanmış backend adresine gider; istekten gelen hiçbir adres indirilmez. | 2 |
| AI-01 | İstek metni güvenilmez girdi sayılır; model çıktısı kendi başına yayın ya da silme yapamaz, yayın insan onayıyla olur. | 2, 3 |
| EXC-01 | Bütçe ya da defter okunamazsa iş başlamaz; hata durumunda dosya yayınlanmaz. | 1, 2 |

## 7. Senden gerekenler

1. Gemini ve ElevenLabs anahtarları. ElevenLabs kredisi uygulamayla ortak havuzdan harcanır; ayrı hesap mı, aynı hesap mı?
2. İlk koç ve ses kimliği.
3. Kaptan adresi ve model adı, ya da "Gemini kullan" kararı.
4. İşçi önce Mac'te çalışsın mı? Önerim: evet.
5. İlk içerik türü meditasyon olsun mu? Önerim: evet; iki dilli ses alanı yalnız onda hazır.

## 8. Kaynaklar

- Calm: [yapay zekâ kullanımı](https://www.calm.com/blog/how-we-use-ai), [ses kopyalama haberi](https://www.engadget.com/let-ai-jimmy-stewart-put-you-to-sleep-with-a-new-calm-bedtime-story-222745658.html)
- Headspace: [Ebb duyurusu](https://www.businesswire.com/news/home/20241010397470/en/Mental-Health-Company-Headspace-Launches-Empathetic-AI-Companion), [Ebb sayfası](https://www.headspace.com/ebb)
- Insight Timer: [eğitmenler için yapay zekâ kuralları](https://insight-timer.freshdesk.com/support/solutions/articles/67000723124-can-teachers-use-artificial-intelligence-ai-on-their-insight-timer-offerings-)
- Meditopia: [Soul incelemesi](https://blog.hubspot.com/marketing/ai-meditation-app), [kurumsal sayfa](https://meditopia.com/tr/forwork/self-guided-content)
- Yapay zekâ meditasyon uygulamaları: [wellKnell](https://apps.apple.com/app/wellknell/id6755167923), [Dojo](https://apps.apple.com/app/id6503365052), [Guided](https://apps.apple.com/us/app/guided-ai-meditation-sleep/id6451470163)
- Balance: [App Store sayfası](https://apps.apple.com/us/app/-/id1361356590)
- Endel: [teknoloji sayfası](https://endel.io/technology), [TechCrunch](https://techcrunch.com/2022/05/20/endel-sony-partnership/)
- HeyGen ve Synthesia: [G2 karşılaştırması](https://learn.g2.com/synthesia-vs-heygen)
- Video ölçümleri: [HumanScore](https://cs.stanford.edu/~xtiange/projects/humanscore/), [HuM-Eval](https://arxiv.org/pdf/2604.25361), [TAG-Bench](https://arxiv.org/html/2512.01803v1)
- Açık kaynak hatlar: [uzun video karşılaştırması](https://news.creeta.com/en/open-source-youtube-longform-pipeline-2026/), [hat incelemesi](https://pixo.video/blog/open-source-ai-video-pipelines)
- Duolingo: [TechCrunch](https://techcrunch.com/2025/04/30/duolingo-launches-148-courses-created-with-ai-after-sharing-plans-to-replace-contractors-with-ai), [The Batch](https://www.deeplearning.ai/the-batch/duolingo-turns-to-ai-translation-to-expand-its-most-popular-courses-to-all-28-user-languages)
- Arcads ve Creatify: [karşılaştırma](https://madgicx.com/compare/arcads-vs-creatify), [fiyat incelemesi](https://www.eesel.ai/en/blog/arcads-ai-pricing)
