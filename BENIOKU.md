# Blue Therapy içerik üretici

Bölüm YAML dosyasından Türkçe ve İngilizce anlatım, ses, çekim planı ve yayın paketi üretir. `--video` seçildiğinde klipleri üretir ve inceleme tamamlandığında kurgular.

## Kurulum

Python 3.12, `uv`, `ffmpeg` ve `ffprobe` kullanılır. Metin akışı için Python ve `uv` yeterli.

```sh
uv sync
uv run btgen run girdiler/ornek.yaml --dry-run
uv run btgen lint runs/ornek
uv run btgen status runs/ornek
uv run btgen koc list
```

Komutlar varsayılan olarak yerel sahte sağlayıcılarla çalışır. `--dry-run` bu modu açıkça seçer. `--text-only` eklenirse ses ve çekim planı atlanır. İlk örnek, `runs/ornek/` altında aşağıdaki dosyaları oluşturur.

| Dosya | İçerik |
| --- | --- |
| `paket.md`, `youtube.json` | On bölümlü yayın paketi ve YouTube bilgileri |
| `ses-tr.wav`, `ses-en.wav` ve MP3 karşılıkları | 48 kHz mono anlatım |
| `muzikli-tr.wav`, `muzikli-en.wav` ve MP3 karşılıkları | Müzik karışımı |
| `zamanlar.json` | Ölçülmüş konuşma, duraklama ve nefes evreleri |
| `cekimler.json` | Süreleri ses çizelgesinden alınan çekim listesi |
| `durum.json` ve `gunluk-*.jsonl` | Adım kayıtları ve komut günlüğü |

`girdiler/ornek.yaml` şablonuyla yeni girdiler hazırlanabilir. Boş alanlara sistem promptundaki seçenekler uygulanır ve paketin ilk satırında gösterilir. Seri girdisi önce `seri.md` üretir, ardından her bölümü kendi alt klasöründe işler. Ses manzarası anlatım adımlarını atlar. Uyku hikâyesinde müzik anlatımdan sonra sönerek devam eder. Podcast sürümünde ayrı anlatım ve bölüm notları yer alır.

## Çekimleri inceleme ve kurgu

```sh
uv run btgen run girdiler/ornek.yaml --dry-run --video --max-cekim 2
uv run btgen review runs/ornek
uv run btgen review runs/ornek --cekim 1 --karar onay
uv run btgen run girdiler/ornek.yaml --dry-run --video
```

Üretimden önce çekim sayısı, bu çalıştırmadaki seçim ve tahmini ücret yazılır. `--max-cekim` bir komuttaki çekim sınırıdır ve seri boyunca paylaşılır. Yerel klipler dosya yolundan incelenebilir. Her **ELLE KONTROL** çekimine bir karar verilir. `--karar yeniden` seçilen çekimi sonraki çalıştırmada yeniler. `--karar b-roll --b-roll /dosya/yolu.mp4` yerel bir kliple değiştirir. Tekrar `--video` ile çalıştırıldığında önceden üretilen klipler kullanılır ve inceleme tamamlandıysa `kurgu.mp4`, `altyazi-tr.srt` ve `altyazi-en.srt` yazılır. Ana MP4 Türkçe ses ve iki seçilebilir altyazı içerir.

Her adımdaki girdi özeti ile çıktı dosyalarının özeti kayıt altına alınır. `--from denetim` bu adımdan itibaren yeniler. `--from seri` seriyi yeniden planlar. `--force` bütün adımları yeniler. Ses kliplerinin metin ve ses ayarlarına bağlı disk önbelleği korunur.

## Gerçek servisler

`.env.example` dosyasını `.env` olarak kopyala ve kullanacağın servislerin anahtarlarını yaz. Kaptan için `config.yaml` dosyasında OpenAI uyumlu `base_url` ve sunucuda kayıtlı model kimliği gerekir. Kaptan dağıtımı şemalı JSON destekliyorsa `json_mode: json_schema`, JSON nesne modunu destekliyorsa `json_mode: json_object` kullanılır. Seslendirme için koçun ElevenLabs ses kimliğini, kişili video çekimleri için avatar yolunu doldur. `koclar/deniz.yaml` yer tutucudur. Sağlayıcı rotaları, modeller, müzik ve video fiyat tahmini `config.yaml` dosyasındadır.

```sh
uv run btgen run girdiler/ornek.yaml --real --text-only
uv run btgen compare girdiler/ornek.yaml --a gemini --b kaptan --real
uv run btgen run girdiler/ornek.yaml --real
uv run btgen run girdiler/ornek.yaml --real --video --max-cekim 2
```

Gerçek sonuçlar `runs/ornek-gercek/` altında saklanır. Karşılaştırma rastgele sıralanmış A ve B paketlerini gösterir. `compare --dry-run` aynı sahte sağlayıcıyla karşılaştırma biçimini sınar. Yerel müzik için `config.yaml` içinde `music: local_music` seç ve dosyayı `providers.local_music.filename` alanında belirt. Video tahmini seçilen kliplerin yuvarlanmış üretim saniyeleriyle hesaplanır. Girdi token maliyeti bu tahminin dışındadır.

## İşçi

`btgen worker`, uygulama backend'inden iş alır, hattı çalıştırır, sesleri yükler ve sonucu bildirir. Arayüz [ISCI_SOZLESMESI.md](ISCI_SOZLESMESI.md) dosyasındadır. Backend tarafı henüz yazılmadığı için işçi şimdilik sahte backend ile test edilir.

```sh
uv run btgen worker --once
uv run btgen worker --real
```

`config.yaml` içinde `worker.backend_url`, `.env` içinde `BTGEN_WORKER_TOKEN` gerekir. `--once` tek iş dener ve çıkar; seçilmezse işçi `poll_seconds` aralığıyla sırayı dinler. `--real` olmadan sağlayıcılar sahtedir ve yalnız yerel backend adresi kabul edilir. `--real` için `worker.job_usd_limit`, `worker.daily_usd_limit` ve `worker.estimate_usd_per_minute` zorunludur. Her iş `runs/is-<kimlik>/` klasöründe üretilir; kesilen iş yeniden alındığında kaldığı adımdan sürer. Harcama `runs/.isci-harcama.json` defterinde tutulur.

## Test

```sh
uv run ruff check
uv run pytest
```

Varsayılan testler ağ çağrısı yapmaz. Canlı sağlayıcı testi gerektiğinde, maliyet oluşturabileceğini göz önüne alarak ilgili test dosyasını `uv run pytest -m live` ile açıkça seç. Canlı testler yerel yapılandırmadaki anahtarları, gerçek ses kimliğini ve avatarı kullanır.
