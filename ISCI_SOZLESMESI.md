# İşçi sözleşmesi (sürüm 1)

`btgen worker` ile uygulama backend'i arasındaki arayüz. İşçi tarafı yazıldı (`src/btgen/worker.py`, testleri `tests/test_worker.py`). Backend tarafı henüz yok; Sprint 1'de bu belgeye göre yazılacak.

## Akış

1. İşçi sıradaki işi ister. İş yoksa bekleyip yeniden sorar.
2. İşi üretir. Her adımda ve kira süresinin üçte birinde bir ilerleme bildirir; bu bildirim kirayı uzatır.
3. Dört ses dosyasını yükler.
4. Sonucu ya da hatayı bildirir.

İşçi kesilirse kira dolar, iş yeniden alınır ve aynı klasörde (`runs/is-<kimlik>/`) kaldığı adımdan sürer. Biten adımlar yeniden üretilmez.

## Ortak kurallar

- Kök adres: `config.yaml` içinde `worker.backend_url`. Bütün uçlar `POST`.
- Kimlik: `Authorization: Bearer <işçi anahtarı>`. İşe bağlı uçlarda ayrıca `X-Lease-Token: <kira anahtarı>`.
- JSON alan adları camelCase. Tanımsız alan kabul edilmez.
- İşçi yönlendirme izlemez ve 64 KB'tan büyük yanıtı reddeder.

| Yanıt | İşçinin yaptığı |
|---|---|
| 2xx | Devam eder. |
| 204 (yalnız `claim`) | İş yok; `poll_seconds` kadar bekler. |
| 401, 403 | Durur. |
| 404, 409, 410 (işe bağlı uçlarda) | Kira geçersiz; işi bırakır, bildirim yapmaz. |
| 429, 5xx, bağlantı hatası | Katlanan beklemeyle yeniden dener (en çok 5 dakika). |
| Diğerleri | Durur. |

## Uçlar

### `jobs/claim`

İstek:

```json
{"worker": "btgen", "mode": "mock", "contract": 1}
```

`mode` ücretli üretimde `real`, sahte sağlayıcılarla denemede `mock` olur. Yanıt 200:

```json
{
  "id": "is-123",
  "leaseToken": "…",
  "leaseSeconds": 600,
  "brief": {
    "category": "Meditasyon",
    "subcategory": null,
    "level": null,
    "minutes": 5,
    "topic": "yoğun günün ortasında kısa mola"
  },
  "coach": {
    "name": "Deniz",
    "voiceId": "…",
    "voiceSettings": {"stability": 0.5, "similarityBoost": 0.75}
  }
}
```

| Alan | Kural |
|---|---|
| `id` | Harf, rakam, `-`, `_`; en çok 64 karakter. Klasör adına girer. |
| `leaseToken` | 16–512 görünür ASCII karakter. |
| `leaseSeconds` | 30–3600. |
| `brief.category` | Zorunlu. Sistem promptundaki kategorilerden biri. Bu sürüm yalnız anlatımlı ses üretir; ses manzarası ve podcast reddedilir. |
| `brief.subcategory`, `brief.level` | İsteğe bağlı; boşsa üretici seçer. |
| `brief.minutes` | İsteğe bağlı, 1–60. |
| `brief.topic` | İsteğe bağlı, en çok 200 karakter, denetim karakteri yok. |
| `coach.name` | `koclar/` altında kaydı olan bir koç. |
| `coach.voiceId` | Harf ve rakam, en çok 64. Ücretli üretimde zorunlu. |
| `coach.voiceSettings` | `stability`, `similarityBoost`, `style` (0–1), `speed` (0,7–1,2), `useSpeakerBoost`. Verilmeyen ayar koç dosyasından gelir. |

### `jobs/{id}/progress`

```json
{"stage": "ses", "costUsd": 0.02}
```

`stage` hattın adımıdır (`girdi`, `plan`, `anlatim_tr`, `denetim`, `anlatim_en`, `metadata`, `ses`, `muzik`, `paket`). `costUsd` o ana kadar ölçülen harcamadır. Backend kirayı uzatır.

### `jobs/{id}/artifacts`

`multipart/form-data`: `kind`, `sha256` ve `file` (`audio/mpeg`). Bir iş için dört yükleme yapılır:

| `kind` | Dosya |
|---|---|
| `audio_tr`, `audio_en` | Müzikli ses. Uygulamada çalınacak olan. |
| `voice_tr`, `voice_en` | Müziksiz anlatım. |

Aynı iş ve tür yeniden yüklenirse öncekinin yerine geçer.

### `jobs/{id}/complete`

```json
{
  "titleTr": "…", "titleEn": "…",
  "descriptionTr": "…", "descriptionEn": "…",
  "tags": ["…"],
  "durationSeconds": {"tr": 300.0, "en": 300.0},
  "sections": [
    {"key": "giris", "titleTr": "Giriş", "titleEn": "Intro",
     "startTr": 0.0, "startEn": 0.0, "textTr": "…", "textEn": "…"}
  ],
  "artifacts": [
    {"kind": "audio_tr", "name": "muzikli-tr.mp3", "sha256": "…", "size": 4800000}
  ],
  "costUsd": 2.5,
  "costEstimated": true,
  "mock": false,
  "aiGenerated": true
}
```

`sections[].text*` duraklama işaretleri çıkarılmış anlatımdır. `costEstimated` doğruysa bazı adımların ücreti ölçülememiş, `costUsd` tahminle doldurulmuştur. `mock` doğruysa ses yer tutucudur.

### `jobs/{id}/fail`

```json
{"code": "pipeline", "message": "…", "retryable": false}
```

| `code` | Anlamı | `retryable` |
|---|---|---|
| `invalid_brief` | İş tarifi kurallara uymuyor. | hayır |
| `job_budget` | Tahmini ya da ölçülen maliyet iş sınırını aşıyor. | hayır |
| `daily_budget` | Günlük sınır bu işe yetmiyor. İş sıraya dönmeli. | evet |
| `pipeline` | Üretim ya da denetim başarısız. | hayır |
| `artifact` | Çıktı dosyası eksik ya da geçersiz. | hayır |

`message` en çok 500 karakterdir; anahtarlar çıkarılmış olarak gelir.

## Harcama sınırı

Ücretli kipte (`--real`) `config.yaml` içinde üç değer zorunludur: `worker.job_usd_limit`, `worker.daily_usd_limit`, `worker.estimate_usd_per_minute`. Biri eksikse işçi iş almaz.

- İş alınmadan önce günün harcaması denetlenir; sınır dolduysa işçi durur.
- İş alınınca `dakika × estimate_usd_per_minute` tahmini iş sınırıyla ve günün kalanıyla karşılaştırılır, sığıyorsa `runs/.isci-harcama.json` defterine ayrılır.
- Üretim sürerken ölçülen harcama iş sınırını geçerse üretim adım arasında durur.
- Ücreti ölçülemeyen adım sıfır sayılmaz; iş için tahmin ile ölçülenin büyüğü yazılır.
- Defter okunamıyorsa işçi iş almaz. Gün UTC'ye göre hesaplanır.

## Güvenlik

Kontrol kimlikleri red-team kataloğundandır.

### İşçi tarafı

Aşağıdakiler sahte backend ile test edildi. Gerçek backend ile durum: Doğrulanacak.

| Kontrol | İşçinin yaptığı |
|---|---|
| KEY-01, KEY-02 | Anahtar yalnız `.env` içindeki `BTGEN_WORKER_TOKEN`. Boş, kısa ya da tekdüze anahtarla işçi başlamaz. |
| EXT-01 | Yalnız ayardaki adrese bağlanır; yerel adres dışında `https` zorunlu, yönlendirme izlenmez, yanıt boyutu sınırlı. İşten gelen hiçbir adrese gidilmez. Sahte kip yalnız yerel backend ile çalışır. |
| AI-01, API-02 | İş tarifi güvenilmez girdidir: şema dışı alan, denetim karakteri, sınır dışı değer işi üretilmeden kapatır. |
| AI-03, RES-01 | İş ve gün başına sınır üretimden önce ve üretim sırasında denetlenir. Üst üste üç başarısız işte işçi durur. |
| EXC-01 | Defter ya da sınır okunamıyorsa işçi iş almaz. |
| FIL-01, FIL-04 | Yalnız iş klasöründeki düz MP3 dosyaları yüklenir; sembolik bağ, klasör dışı yol, yanlış içerik ve sınır dışı boyut reddedilir. |
| LOG-02 | Anahtar ve kira çıktıya, günlüğe ve hata mesajına yazılmaz. Beklenmeyen hatada yalnız hata türü bildirilir. |

### Backend tarafı (Sprint 1)

Durum: Doğrulanacak.

| Kontrol | Backend'in yapması gereken |
|---|---|
| ARC-04, AZ-01 | İşçi anahtarı ayrı bir kimliktir; yalnız bu uçlara erişir. Admin oturumu bu uçları kullanamaz. |
| API-02 | Kira anahtarı işe bağlıdır; işçi yalnız kiraladığı işi günceller. Durum geçişleri sunucuda denetlenir. |
| AI-03 | `mock` kipindeki işçiye yayın amaçlı iş verilmez. İşçinin bildirdiği maliyet deftere yazılır. |
| FIL-01 | Yüklenen dosya karantinaya düşer; tür, içerik imzası, boyut ve `sha256` denetlenir. |
| AI-01 | Sonuç her zaman taslak olur; yayın insan onayıyla yapılır. `aiGenerated` içerikle birlikte saklanır. |
| LOG-01 | İş alma, yükleme, bitirme ve hata kayda geçer. |
