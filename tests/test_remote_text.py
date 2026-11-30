import json
from pathlib import Path

import httpx
import pytest

from btgen.config import Workspace
from btgen.models import NarrationSection
from btgen.providers.llm import ServiceResponseError
from btgen.providers.remote_text import GeminiProvider, KaptanProvider, text_selector

ROOT = Path(__file__).resolve().parents[1]


def test_gemini_interactions_contract() -> None:
    expected = '{"key":"giris","text":"Birlikte nefes al."}'

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1beta/interactions"
        assert request.headers["api-revision"] == "2026-05-20"
        assert request.headers["x-goog-api-key"] == "mock-key"
        body = json.loads(request.content)
        assert body["system_instruction"] == "kurallar"
        assert body["store"] is False
        assert body["response_format"]["schema"]["required"] == ["key", "text"]
        return httpx.Response(
            200,
            json={
                "status": "completed",
                "steps": [
                    {"type": "model_output", "content": [{"type": "text", "text": expected}]}
                ],
                "usage": {
                    "total_input_tokens": 100,
                    "total_output_tokens": 20,
                    "total_thought_tokens": 10,
                },
            },
        )

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        provider = GeminiProvider(
            revision="2026-05-20",
            base_url="https://example.test/v1beta",
            model="example",
            api_key="mock-key",
            client=client,
            input_price=1,
            output_price=2,
        )
        assert (
            provider.generate("plan", "kurallar", "istem", NarrationSection.model_json_schema(), {})
            == expected
        )
        assert provider.last_cost == pytest.approx(0.00016)


def test_kaptan_compatible_payload_and_secret_redaction() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer mock-key"
        body = json.loads(request.content)
        assert body["messages"][0]["content"] == "kurallar"
        assert body["response_format"]["type"] == "json_schema"
        return httpx.Response(502, text="mock-key hatalı yanıt")

    with httpx.Client(transport=httpx.MockTransport(handle)) as client:
        provider = KaptanProvider(
            json_mode="json_schema",
            base_url="https://example.test/v1",
            model="example",
            api_key="mock-key",
            client=client,
        )
        with pytest.raises(ServiceResponseError, match="HTTP 502") as failure:
            provider.generate("plan", "kurallar", "istem", NarrationSection.model_json_schema(), {})
        assert "mock-key" not in failure.value.response


@pytest.mark.live
@pytest.mark.parametrize("provider", ["gemini", "kaptan"])
def test_real_text_provider(provider: str) -> None:
    from btgen.pipeline import RunOptions, run

    sample = ROOT / "girdiler/ornek.yaml"
    workspace = Workspace.find(sample)
    config = workspace.settings.providers[provider]
    if not config.get("base_url") or not config.get("model"):
        pytest.skip(f"{provider} için bağlantı ayarları eksik.")
    if provider == "gemini" and not workspace.secret("GEMINI_API_KEY"):
        pytest.skip("GEMINI_API_KEY .env dosyasında eksik.")
    select = text_selector(workspace, real=True, override=provider)
    directories = run(
        sample,
        workspace,
        RunOptions(real=True, text_only=True),
        lambda message: None,
        select=select,
        destination=workspace.root / "runs" / f"canli-{provider}",
    )
    assert (directories[0] / "paket.md").is_file()
