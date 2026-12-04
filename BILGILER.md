# Bilgiler: btgen nedir, nasıl kullanılır

Bu belge aracın ne olduğunu, ne ürettiğini ve Blue Therapy uygulamasıyla ilişkisini sade bir dille anlatır. Kurulum ve komut ayrıntıları için `BENIOKU.md`, alınan teknik kararlar için `KARARLAR.md` dosyasına bak.

## Kısaca

`btgen`, Blue Therapy uygulaması için içerik üreten bir komut satırı aracıdır. Birkaç satırlık bir bölüm tarifinden, yayına hazır bir video ve yanındaki her şeyi üretir. Calm ya da Meditopia'daki rehberli seansları otomatik üreten bir atölye gibi düşünülebilir.

Araç uygulamanın içinde değil, dışında çalışır. Kullanıcılar aracı görmez; yalnızca ürettiği videoları ve sesleri görür.

## Ne alıyor, ne veriyor

**Girdi:** bir YAML dosyası (`girdiler/ornek.yaml`). Örnek:

- Kategori: Nefes, alt kategori: Sakinleş
- Seviye: Başlangıç, süre: 3 dakika
- Konu: "yoğun günün ortasında kısa mola"
- Koç: Deniz (kadın, sakin)

**Çıktı:** o bölümün tamamı.

1. **Metin:** koçun okuyacağı anlatım, Türkçe ve İngilizce, duraklamaları saniyesiyle planlı.
2. **Ses:** metnin koçun sesiyle okunmuş hâli, müzikli ve müziksiz, iki dilde.
3. **Video:** tek tek klipler ve bunlardan kurgulanmış tek bir MP4; Türkçe sesli, Türkçe ve İngilizce altyazılı.
4. **Yayın bilgileri:** YouTube başlığı, açıklaması ve etiketleri.
5. **Denetim:** metin ve süreler kurallara göre otomatik kontrol edilir (tıbbi iddia yok, nefes tutma en fazla dört saniye gibi).

Desteklenen kategoriler: Yoga, Pilates, Meditasyon, Nefes, Uyku hikâyesi, Ses manzarası, Podcast. Tek bölüm yerine seri de üretilebilir.

Elle hazırlanmış tam bir örnek çıktı `ornek-bolum/nefes-sakinles-3dk.md` dosyasındadır.

## Çıktılar nereye kaydediliyor

Her şey proje klasöründeki `runs/` altına yazılır; her girdi dosyası kendi adıyla bir alt klasör alır.

| Komut | Çıktı klasörü |
|---|---|
| `btgen run girdiler/ornek.yaml --dry-run` | `runs/ornek/` |
| `btgen run girdiler/deneme.yaml --dry-run` | `runs/deneme/` |
| `btgen run girdiler/ornek.yaml --real` | `runs/ornek-gercek/` |

Buluta, veritabanına ya da YouTube'a hiçbir şey gönderilmez. `runs/` klasörü git'e de eklenmez.

### Asıl dosyalar

| Dosya | İçerik |
|---|---|
| `kurgu.mp4` | Bitmiş video: 1920×1080, Türkçe ses, gömülü Türkçe ve İngilizce altyazı |
| `ses-tr.mp3`, `ses-en.mp3` | Yalnızca anlatım sesi (`.wav` sürümleri de var) |
| `muzikli-tr.mp3`, `muzikli-en.mp3` | Anlatım ve arka plan müziği karışmış hâli |
| `altyazi-tr.srt`, `altyazi-en.srt` | Ayrı altyazı dosyaları |
| `paket.md` | Okunabilir özet: başlık, açıklama, iki dilde metin, video planı, YouTube bilgileri |
| `youtube.json` | YouTube'a yüklerken kullanılacak başlık, açıklama ve etiketler |
| `cekimler/01.mp4`, `02.mp4`, … | Kurgudan önceki tek tek klipler |

Klasördeki diğer `.json` ve `gunluk-*.jsonl` dosyaları aracın ara verileridir (adım durumları, ses zamanları, denetim sonucu); normalde bakmak gerekmez.

## Localde deneme

Gerekenler: `uv`, `ffmpeg`, `ffprobe`. Proje klasöründe:

```sh
uv run btgen run girdiler/ornek.yaml --dry-run
uv run btgen status runs/ornek
open runs/ornek
```

Kendi bölümünü denemek için örnek girdiyi kopyala, kategori, süre ve konuyu değiştir:

```sh
cp girdiler/ornek.yaml girdiler/deneme.yaml
uv run btgen run girdiler/deneme.yaml --dry-run
```

`--dry-run` sahte servislerle çalışır: ücret doğmaz, internet gerekmez. Bu modda metin yapay zekâdan değil koddaki hazır şablondan gelir; ses ve video yer tutucudur. Gerçek koç sesi ve gerçek görüntü yalnızca `--real` ile üretilir.

## Uygulamayla ilişkisi

Araç Blue Therapy uygulamasına bağlı değildir ve uygulamanın içine konmaz.

- **Backend, frontend, admin paneli yok.** Yalnızca terminal komutları var; sunucu, veritabanı, giriş ekranı ya da web arayüzü içermez.
- **Otomatik yükleme henüz çalışmıyor.** Aracın uygulamadan iş alıp sesleri geri yükleyen bir işçisi var (`btgen worker`), ama uygulama tarafındaki karşılığı henüz yazılmadı. O yazılana kadar yayın elle yapılır. YouTube'a dosya gönderen kod yoktur.
- **Yayın elle yapılır.** Akış şöyle:
  1. Bölüm tarifi yazılır.
  2. Araç dosyaları üretir.
  3. Çekimler gözden geçirilip onaylanır (`btgen review`).
  4. Bitmiş dosyalar elle YouTube'a ve uygulamanın içerik kısmına yüklenir.

Üretilen bölümün uygulamaya kendiliğinden düşmesi için kalan iş uygulama tarafındadır: işçinin konuşacağı backend uçları ve admin panelindeki "İçerik üret" sayfası. Sıra [SPRINT_PLANI.md](SPRINT_PLANI.md) dosyasında.

### Neden uygulamaya dahil edilmez

- İçerik üretimi yayından önce yapılan bir iştir; uygulamanın çalışırken buna ihtiyacı yoktur.
- Python, `ffmpeg` ve ücretli API anahtarları gerektirir. Anahtarlar uygulamaya gömülürse çalınabilir.
- Her uygulamaya bir kopya koymak, her düzeltmenin hepsinde ayrı ayrı yapılması demektir.

## Sadece Blue Therapy için mi

Şu anki hâliyle evet. Motor geneldir, içerik kuralları Blue Therapy'ye özeldir.

**Blue Therapy'ye bağlı kısımlar:**

- `prompts/sistem_prompt.md`: markanın tonu, hedef kitlesi ve görsel dili (açık mavi, beyaz, kum rengi).
- Yedi kategori ve bunlara özel davranışlar koda gömülüdür (uyku hikâyesinde müziğin sönerek devam etmesi, yogada duruş kuralları gibi).
- `src/btgen/lint/policy.json`: alana özel denetim kuralları.
- `src/btgen/render/package.py`: her YouTube açıklamasının sonuna "Daha fazlası Blue Therapy uygulamasında." cümlesi eklenir.

**Genel kısımlar:** metin yaz, seslendir, video üret, kurgula, paketle zinciri; sağlayıcı bağlantıları; ses ve video işleme; önbellek; inceleme adımı.

## Birden fazla uygulama için

Doğru yol tek araç ve uygulama başına bir ayar profilidir; aracı her uygulamaya kopyalamak değil. Böyle bir marka seçeneği şu an yoktur, eklenmesi ayrı bir geliştirme işidir:

- **Benzer bir sağlıklı yaşam uygulaması:** küçük iş; çoğunlukla prompt ve birkaç sabit metin.
- **Farklı türde bir uygulama:** kategorilerin, denetim kurallarının ve koddaki kategoriye özel dalların yeniden yazılması gerekir.

## Durum (5 Aralık 2026)

- **Adlar:** klasör ve GitHub deposu `marketing-gen-app`, Python paketi ve komut `btgen`. Depo önceden `bant` adını taşıyordu.
- **GitHub:** `metinemredonmez/marketing-gen-app`, herkese açık. `main` ve `gelistirme` dalları yerelde ve GitHub'da eşit; ses ve video hattı `main` dalına birleştirildi.
- **Testler:** lint temiz, 123 test geçiyor, 4 canlı servis testi bilerek atlanıyor.
- **İşçi:** `btgen worker` yazıldı ve sahte backend ile test edildi. Uygulamanın backend'inde karşılığı yok; plan [SPRINT_PLANI.md](SPRINT_PLANI.md), arayüz [ISCI_SOZLESMESI.md](ISCI_SOZLESMESI.md) dosyasında.
- **Gerçek deneme yapılmadı.** `runs/` altında yalnızca sahte servislerle üretilmiş `ornek` klasörü var. Gerçek servislere tek bir çağrı gitmedi.
- **Klasör adı değişirse:** sanal ortam eski yola bağlı kalır ve `uv run pytest` hata verir. Çözüm: `uv venv --clear && uv sync`.

## Gerçek üretim için eksikler

1. **API anahtarları:** `.env.example` dosyası `.env` olarak kopyalanıp Gemini ve ElevenLabs anahtarları yazılmalı.
2. **Koç bilgileri:** `koclar/deniz.yaml` yer tutucudur; koçun ElevenLabs ses kimliği ve avatar görseli girilmeli.
3. **Kaptan:** `config.yaml` içinde Kaptan'ın adresi ve model adı boş. Yalnızca YouTube bilgileri adımı Kaptan'a yönlendirilmiş; bu adım Gemini'ye de çevrilebilir.

İlk gerçek deneme için en ucuz yol yalnızca metin üretmektir; ses ve video ücreti doğmaz:

```sh
uv run btgen run girdiler/ornek.yaml --real --text-only
```

Video en pahalı adımdır ve varsayılan olarak kapalıdır. `--video` ile açılır, çalışmadan önce çekim sayısını ve tahmini ücreti yazar, `--max-cekim` ile sınırlanır.
