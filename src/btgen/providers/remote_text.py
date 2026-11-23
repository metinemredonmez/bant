from collections.abc import Callable
from typing import Any

import httpx

from btgen.config import BTError, Workspace
from btgen.providers.llm import LLMProvider, ServiceResponseError
from btgen.providers.mock_text import MockLLMProvider


class RemoteLLM:
    name: str

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str,
        client: httpx.Client | None = None,
        timeout: float = 180,
        input_price: float | None = None,
        output_price: float | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.client = client
        self.timeout = timeout
        self.input_price = input_price
        self.output_price = output_price
        self.last_cost: float | None = None

    def post(self, endpoint: str, headers: dict[str, str], body: dict[str, Any]) -> dict:
        self.last_cost = None
        request = self.client.post if self.client else httpx.post
        try:
            response = request(
                f"{self.base_url}/{endpoint}", headers=headers, json=body, timeout=self.timeout
            )
        except httpx.HTTPError as exc:
            raise BTError(f"{self.name} bağlantı hatası ({type(exc).__name__}).") from exc
        if response.is_error:
            raise ServiceResponseError(
                f"{self.name} isteği başarısız (HTTP {response.status_code}).",
                self.sanitized(response.text),
            )
        try:
            data = response.json()
        except ValueError as exc:
            raise ServiceResponseError(
                f"{self.name} JSON yanıtı vermedi.", self.sanitized(response.text)
            ) from exc
        if not isinstance(data, dict):
            raise self.invalid(data)
        return data

    def sanitized(self, value: str) -> str:
        return (value.replace(self.api_key, "[gizli]") if self.api_key else value)[:16_000]

    def invalid(self, data: object) -> ServiceResponseError:
        return ServiceResponseError(
            f"{self.name} yanıtında kullanılabilir metin yok.", self.sanitized(str(data))
        )

    def record_usage(self, input_tokens: int | None, output_tokens: int | None) -> None:
        if (
            self.input_price is not None
            and self.output_price is not None
            and isinstance(input_tokens, int)
            and isinstance(output_tokens, int)
        ):
            self.last_cost = (
                input_tokens * self.input_price + output_tokens * self.output_price
            ) / 1_000_000


class GeminiProvider(RemoteLLM):
    name = "Gemini"

    def __init__(self, *, revision: str, **kwargs: Any):
        super().__init__(**kwargs)
        self.revision = revision

    def generate(self, task: str, system: str, prompt: str, schema: dict, payload: dict) -> str:
        data = self.post(
            "interactions",
            {"x-goog-api-key": self.api_key, "Api-Revision": self.revision},
            {
                "model": self.model,
                "input": prompt,
                "system_instruction": system,
                "store": False,
                "response_format": {
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": _gemini_schema(schema),
                },
            },
        )
        try:
            usage = data.get("usage") or {}
            output = usage.get("total_output_tokens")
            thoughts = usage.get("total_thought_tokens", 0)
            self.record_usage(
                usage.get("total_input_tokens"),
                output + thoughts if isinstance(output, int) else None,
            )
            text = "".join(
                part["text"]
                for step in data.get("steps", [])
                if step["type"] == "model_output"
                for part in step["content"]
                if part["type"] == "text"
            )
        except (AttributeError, KeyError, TypeError) as exc:
            raise self.invalid(data) from exc
        if data.get("status") != "completed" or not text:
            raise self.invalid(data)
        return text


def _gemini_schema(value: Any) -> Any:
    if isinstance(value, list):
        return [_gemini_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    # Pydantic defaults are enforced locally. Gemini only accepts its documented subset.
    return {key: _gemini_schema(item) for key, item in value.items() if key != "default"}


class KaptanProvider(RemoteLLM):
    name = "Kaptan"

    def __init__(self, *, json_mode: str, **kwargs: Any):
        super().__init__(**kwargs)
        if json_mode not in {"json_schema", "json_object"}:
            raise BTError("Kaptan json_mode değeri json_schema veya json_object olmalı.")
        self.json_mode = json_mode

    def generate(self, task: str, system: str, prompt: str, schema: dict, payload: dict) -> str:
        response_format: dict[str, Any] = {"type": self.json_mode}
        if self.json_mode == "json_schema":
            response_format["json_schema"] = {"name": task, "schema": schema}
        else:
            import json

            prompt += "\n\nYanıtın JSON şeması:\n" + json.dumps(schema, ensure_ascii=False)
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        data = self.post(
            "chat/completions",
            headers,
            {
                "model": self.model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
                "response_format": response_format,
            },
        )
        try:
            usage = data.get("usage") or {}
            self.record_usage(usage.get("prompt_tokens"), usage.get("completion_tokens"))
            choice = data["choices"][0]
            text = choice["message"]["content"]
        except (AttributeError, KeyError, IndexError, TypeError) as exc:
            raise self.invalid(data) from exc
        if not isinstance(text, str) or not text.strip() or choice.get("finish_reason") != "stop":
            raise self.invalid(data)
        return text


def text_selector(
    workspace: Workspace, *, real: bool, override: str | None = None
) -> Callable[[str], LLMProvider]:
    providers: dict[str, LLMProvider] = {"mock": MockLLMProvider()}

    def select(task: str) -> LLMProvider:
        name = (override or workspace.settings.routes.get(task, "gemini")) if real else "mock"
        if name not in providers:
            providers[name] = _remote(workspace, name)
        return providers[name]

    return select


def _remote(workspace: Workspace, name: str) -> LLMProvider:
    if name not in {"gemini", "kaptan"}:
        raise BTError(f"Metin sağlayıcısı geçersiz: {name}.")
    config = workspace.settings.providers.get(name, {})
    base_url = config.get("base_url")
    model = config.get("model")
    if not isinstance(base_url, str) or not base_url or not isinstance(model, str) or not model:
        raise BTError(f"config.yaml içinde {name} için base_url ve model değerlerini doldur.")
    secret_name = {"gemini": "GEMINI_API_KEY", "kaptan": "KAPTAN_API_KEY"}[name]
    api_key = workspace.secret(secret_name)
    if name == "gemini" and not api_key:
        raise BTError(f".env içinde {secret_name} değerini doldur.")
    options = {
        "base_url": base_url,
        "model": model,
        "api_key": api_key,
        "timeout": float(config.get("timeout") or 180),
        "input_price": config.get("usd_per_million_input"),
        "output_price": config.get("usd_per_million_output"),
    }
    if name == "gemini":
        return GeminiProvider(revision=str(config["revision"]), **options)
    return KaptanProvider(json_mode=str(config.get("json_mode", "json_schema")), **options)
