from dataclasses import dataclass
from pathlib import Path
from shutil import which

from btgen.config import BTError, Workspace
from btgen.lint import Violation, lint_audio_duration, lint_shot_direction, lint_shots
from btgen.lint.media import lint_audio_breaths
from btgen.lint.policy import policy
from btgen.models import Episode, Metadata, Narration, Plan
from btgen.providers.audio import (
    ElevenLabsMusicProvider,
    ElevenLabsProvider,
    LocalFileMusicProvider,
    MockMusicProvider,
    MockTTSProvider,
    MusicProvider,
    TTSProvider,
)
from btgen.providers.llm import TextEngine
from btgen.providers.video import GeminiVideoProvider, MockVideoProvider, VideoProvider
from btgen.stages.audio import AudioResult, AudioTiming, MusicResult, render_audio, render_music
from btgen.stages.video import (
    ShotDirection,
    ShotPlan,
    VideoEdit,
    VideoResult,
    generate_videos,
    plan_shots,
    preview_video,
    render_video,
    review_rows,
)
from btgen.state import Checkpoints, digest, file_digest, write_json


@dataclass(frozen=True)
class MediaOptions:
    real: bool = False
    enabled: bool = True
    video: bool = False
    max_shots: int | None = None
    force_video: bool = False


@dataclass(frozen=True)
class MediaResult:
    audio: AudioResult | None = None
    music: MusicResult | None = None
    shots: ShotPlan | None = None
    edit: VideoEdit | None = None
    selected_shots: int = 0

    @property
    def files(self) -> list[str]:
        outputs = self.audio.files.copy() if self.audio else []
        if self.music:
            outputs.extend(self.music.files)
        if self.edit:
            outputs.extend([self.edit.mp4, self.edit.srt_tr, self.edit.srt_en])
        return outputs

    def starts(self, language: str) -> dict[str, float]:
        output: dict[str, float] = {}
        if self.audio:
            for item in self.audio.timing.languages[language].segments:
                output.setdefault(item.section, item.start)
        return output


def _provider_config(workspace: Workspace, provider: str) -> dict:
    return workspace.settings.providers.get(provider, {})


def _secret(workspace: Workspace, name: str) -> str:
    secret = workspace.secret(name)
    if not secret:
        raise BTError(f".env içinde {name} değerini doldur.")
    return secret


def _elevenlabs(workspace: Workspace, provider: str) -> dict[str, str]:
    config = _provider_config(workspace, provider)
    if not config.get("model"):
        raise BTError(f"config.yaml içinde {provider} modelini doldur.")
    return {
        "api_key": _secret(workspace, "ELEVENLABS_API_KEY"),
        "base_url": str(config["base_url"]),
        "model": str(config["model"]),
        "output_format": str(config["output_format"]),
    }


def _avatar(workspace: Workspace, episode: Episode) -> Path | None:
    value = episode.coach.avatar
    if not value:
        return None
    path = Path(value).expanduser()
    if not path.is_absolute() and (workspace.root / "koclar" / path).is_file():
        return (workspace.root / "koclar" / path).resolve()
    return (workspace.root / path).resolve()


def _tts_provider(workspace: Workspace, episode: Episode, real: bool) -> TTSProvider:
    choice = workspace.settings.routes.get("ses", "elevenlabs") if real else "mock"
    if choice == "mock":
        return MockTTSProvider()
    if choice != "elevenlabs":
        raise BTError(f"Ses sağlayıcısı geçersiz: {choice}.")
    if not episode.coach.voice_id:
        raise BTError(f"{episode.coach.name} için ElevenLabs ses kimliği eksik.")
    return ElevenLabsProvider(**_elevenlabs(workspace, "elevenlabs"))


def _music_provider(workspace: Workspace, real: bool) -> tuple[MusicProvider, object]:
    choice = workspace.settings.music if real else "mock"
    if choice == "mock":
        return MockMusicProvider(), "mock"
    config = _provider_config(workspace, choice)
    if choice == "local_music":
        folder = workspace.root / "assets/music"
        name = str(config.get("filename") or "")
        path = (folder / name).resolve()
        if not name or not path.is_relative_to(folder.resolve()) or not path.is_file():
            raise BTError("config.yaml içinde assets/music altındaki yerel müzik dosyasını seç.")
        return LocalFileMusicProvider(folder, name), [choice, name, file_digest(path)]
    if choice == "elevenlabs_music":
        return ElevenLabsMusicProvider(**_elevenlabs(workspace, choice)), [choice, config]
    raise BTError(f"Müzik sağlayıcısı geçersiz: {choice}.")


def _video_provider(workspace: Workspace, real: bool) -> VideoProvider:
    choice = workspace.settings.routes.get("video", "gemini_video") if real else "mock"
    if choice == "mock":
        return MockVideoProvider()
    if choice != "gemini_video":
        raise BTError(f"Video sağlayıcısı geçersiz: {choice}.")
    config = _provider_config(workspace, choice)
    if not config.get("model"):
        raise BTError("config.yaml içinde gemini_video modelini doldur.")
    return GeminiVideoProvider(
        api_key=_secret(workspace, "GEMINI_API_KEY"),
        model=str(config["model"]),
        base_url=str(config["base_url"]),
        resolution=str(config["resolution"]),
        usd_per_second=float(config["usd_per_second"]),
        timeout=float(config.get("timeout") or 300),
    )


def preflight_media(workspace: Workspace, episode: Episode, options: MediaOptions) -> None:
    if not options.enabled:
        return
    if not which("ffmpeg") or not which("ffprobe"):
        raise BTError("Ses ve video için ffmpeg ve ffprobe kurulu olmalı.")
    if episode.has_narration:
        _tts_provider(workspace, episode, options.real)
    _music_provider(workspace, options.real)
    if options.video and episode.has_video:
        provider = _video_provider(workspace, options.real)
        if provider.requires_reference and episode.category not in {
            "Ses manzarası",
            "Uyku hikâyesi",
        }:
            avatar = _avatar(workspace, episode)
            if avatar is None or not avatar.is_file():
                raise BTError(f"{episode.coach.name} için koçun avatar görseli eksik.")


def audio_issues(episode: Episode, timing: AudioTiming) -> list[Violation]:
    return [
        violation
        for name, track in timing.languages.items()
        for violation in (
            *lint_audio_duration(episode, track.seconds, "en" if name.endswith("en") else "tr"),
            *lint_audio_breaths(track.breaths),
        )
    ]


def _render_speech(
    workspace: Workspace,
    state: Checkpoints,
    episode: Episode,
    plan: Plan,
    tr: Narration,
    en: Narration,
    provider: TTSProvider,
) -> AudioResult:
    result = render_audio(
        state.directory,
        workspace.root / "runs" / ".ses-onbellegi",
        episode,
        plan,
        {"tr": tr, "en": en},
        provider,
        state.logger,
    )
    if issues := audio_issues(episode, result.timing):
        raise BTError(
            "Ses denetimi başarısız. " + " ".join(issue.model_dump_json() for issue in issues)
        )
    return result


def media_stages(
    state: Checkpoints,
    engine: TextEngine,
    workspace: Workspace,
    episode: Episode,
    plan: Plan,
    tr: Narration,
    en: Narration,
    metadata: Metadata,
    options: MediaOptions,
    text_key: object,
) -> MediaResult:
    if not options.enabled:
        for name in ("ses", "muzik", "cekimler", "video", "onay", "kurgu"):
            state.skip(name, "Yalnız metin")
        return MediaResult()
    audio = None
    if episode.has_narration:
        provider = _tts_provider(workspace, episode, options.real)
        audio = state.step(
            "ses",
            digest(2, episode, plan, tr, en, provider.cache_key, policy()),
            AudioResult,
            lambda: _render_speech(workspace, state, episode, plan, tr, en, provider),
            files=lambda result: result.files,
            cost=lambda result: None if isinstance(provider, ElevenLabsProvider) else 0,
        )
    else:
        state.skip("ses", "Ses manzarası")
    music_provider, identity = _music_provider(workspace, options.real)
    music = state.step(
        "muzik",
        digest(
            2,
            episode,
            plan,
            audio,
            state.records["ses"].get("dosyalar"),
            identity,
            workspace.settings.music_gain_db,
            workspace.settings.sleep_tail_seconds,
        ),
        MusicResult,
        lambda: render_music(
            state.directory,
            episode,
            plan,
            audio,
            music_provider,
            state.logger,
            workspace.settings.music_gain_db,
            workspace.settings.sleep_tail_seconds,
        ),
        files=lambda result: result.files,
        cost=lambda result: None if isinstance(music_provider, ElevenLabsMusicProvider) else 0,
    )
    if not episode.has_video:
        for name in ("cekimler", "video", "onay", "kurgu"):
            state.skip(name, "Seçilen biçim video içermiyor")
        return MediaResult(audio, music)
    timeline = audio.timing.model_dump(mode="json") if audio else {}
    music_data = music.model_dump(mode="json")
    baseline = engine.estimated_cost, engine.unknown_costs

    def shot_plan() -> ShotPlan:
        def direction(context: dict) -> ShotDirection:
            return engine.generate(
                "cekimler",
                ShotDirection,
                context,
                lambda shot: list(
                    lint_shot_direction(shot.action, shot.camera, str(context["number"]))
                ),
            )

        result = plan_shots(episode, plan, timeline, music_data, direction)
        if issues := lint_shots(result.shots, result.character):
            raise BTError(
                "Çekim denetimi başarısız. " + " ".join(issue.model_dump_json() for issue in issues)
            )
        return result

    shots = state.step(
        "cekimler",
        digest(
            2,
            episode,
            plan,
            timeline,
            music,
            workspace.source,
            workspace.prompt("cekimler"),
            policy(),
            text_key,
        ),
        ShotPlan,
        shot_plan,
        cost=lambda result: engine.cost_since(*baseline),
    )
    if not options.video:
        for name in ("video", "onay", "kurgu"):
            if name not in state.records:
                state.skip(name, "Video için --video seçeneğini kullan")
        return MediaResult(audio, music, shots)
    edit, selected = _video_steps(
        state, workspace, episode, shots, timeline, music_data, metadata, options
    )
    return MediaResult(audio, music, shots, edit, selected)


def _video_steps(
    state: Checkpoints,
    workspace: Workspace,
    episode: Episode,
    shots: ShotPlan,
    timeline: dict,
    music: dict,
    metadata: Metadata,
    options: MediaOptions,
) -> tuple[VideoEdit | None, int]:
    directory = state.directory
    provider = _video_provider(workspace, options.real)
    avatar = _avatar(workspace, episode)
    preview = preview_video(
        directory, shots, provider, avatar, max_shots=options.max_shots, force=options.force_video
    )
    state.report(
        f"Video · toplam {preview.total} çekim · bekleyen {preview.pending} · "
        f"bu çalıştırmada {preview.selected} · tahmini maliyet ${preview.estimated_cost:.2f}"
    )
    video_key = digest(2, shots, provider.identity, file_digest(avatar) if avatar else None)
    previous = state.records.get("video", {})
    spent = previous.get("maliyet", 0) if previous.get("girdi_ozeti") == video_key else 0
    clips = state.step(
        "video",
        video_key,
        VideoResult,
        lambda: generate_videos(
            directory,
            shots,
            provider,
            avatar,
            state.logger,
            max_shots=options.max_shots,
            force=options.force_video,
        ),
        files=lambda result: [clip.path for clip in result.clips],
        cost=lambda result: spent + result.estimated_cost,
        cache=preview.pending == 0,
    )
    if not clips.complete:
        state.save(
            "video",
            "kısmi",
            **{key: value for key, value in state.records["video"].items() if key != "durum"},
        )
    rows = review_rows(directory, shots)
    valid = {item.number for item in clips.clips}
    onay = [
        {
            "cekim": row.shot.number,
            "durum": row.status
            if row.shot.number in valid or row.status == "b-roll"
            else "çekim bekliyor",
            "dosya": row.clip if row.shot.number in valid or row.status == "b-roll" else None,
        }
        for row in rows
    ]
    blocked = [item["cekim"] for item in onay if item["durum"] not in {"hazır", "onay", "b-roll"}]
    write_json(directory / "onay.json", onay)
    if blocked:
        remaining = ", ".join(map(str, blocked))
        state.save("onay", "bekliyor", notlar=f"Çekim veya onay bekleyenler: {remaining}")
        state.save("kurgu", "bekliyor", notlar="Çekim ve onay adımları tamamlandığında başlar.")
        state.report(f"Kurgu bekliyor · {remaining}. Klipleri incelemek için btgen review kullan.")
        return None, preview.selected
    state.save("onay", "tamam", sure=0, maliyet=0)
    edit_key = digest(
        2,
        shots,
        timeline,
        music,
        metadata.title_tr,
        onay,
        [file_digest(directory / row.clip) for row in rows if row.clip],
        state.records["muzik"].get("dosyalar"),
    )
    edit = state.step(
        "kurgu",
        edit_key,
        VideoEdit,
        lambda: render_video(directory, shots, timeline, music, metadata.title_tr, state.logger),
        files=lambda result: [result.mp4, result.srt_tr, result.srt_en],
    )
    return edit, preview.selected
