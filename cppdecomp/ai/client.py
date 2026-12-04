"""Клиент локального ИИ: Ollama и любой OpenAI-совместимый сервер.

Поддерживается автопоиск запущенного сервера на типовых портах, поэтому
пользователю обычно достаточно написать `cppdecomp run target.exe` без настройки.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .. import util

DEFAULT_URLS = [
    "http://127.0.0.1:11434",   # Ollama
    "http://localhost:11434",
    "http://127.0.0.1:1234",    # LM Studio
    "http://127.0.0.1:8080",    # llama.cpp server
    "http://127.0.0.1:8000",    # vLLM / LocalAI
    "http://127.0.0.1:5000",    # text-generation-webui
]

PROBE_TIMEOUT = 2.5
_OPENERS: Dict[bool, urllib.request.OpenerDirector] = {}


class AIError(RuntimeError):
    """Общая ошибка слоя ИИ."""


class AIConnectionError(AIError):
    """Сервер недоступен."""


class AIHTTPError(AIError):
    def __init__(self, status: int, url: str, body: str) -> None:
        self.status = status
        self.url = url
        self.body = body
        super().__init__("HTTP %d от %s: %s" % (status, url, body[:200]))


def _opener(no_proxy: bool) -> urllib.request.OpenerDirector:
    key = bool(no_proxy)
    if key not in _OPENERS:
        handlers: List[Any] = []
        if no_proxy:
            handlers.append(urllib.request.ProxyHandler({}))
        _OPENERS[key] = urllib.request.build_opener(*handlers)
    return _OPENERS[key]


def normalize_base(url: str) -> str:
    url = (url or "").strip().rstrip("/")
    if not url:
        return ""
    if "://" not in url:
        url = "http://" + url
    for suffix in ("/api", "/v1"):
        if url.endswith(suffix):
            url = url[: -len(suffix)]
    return url.rstrip("/")


def _request_json(method: str, url: str, payload: Optional[dict] = None,
                  timeout: float = 30.0) -> Any:
    data = None
    headers = {"Accept": "application/json", "User-Agent": "cppdecomp/1.0"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _opener(True).open(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:  # pragma: no cover - редкий случай
            body = ""
        raise AIHTTPError(exc.code, url, body)
    except urllib.error.URLError as exc:
        raise AIConnectionError("нет соединения с %s (%s)" % (url, getattr(exc, "reason", exc)))
    except (TimeoutError, OSError) as exc:
        raise AIConnectionError("ошибка соединения с %s (%s)" % (url, exc))
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise AIError("ответ не является JSON: %r" % raw[:200])


@dataclass
class AIInfo:
    api: str = ""              # ollama | openai
    base_url: str = ""
    model: str = ""
    models: List[str] = field(default_factory=list)

    def describe(self) -> str:
        return "%s / %s (%s)" % (self.model or "?", self.api or "?", self.base_url or "?")


class LocalAIClient:
    def __init__(self, base_url: str = "", api: str = "auto", model: str = "",
                 timeout: float = 240.0, retries: int = 2, temperature: float = 0.2,
                 max_tokens: int = 1600, num_ctx: int = 8192) -> None:
        self.base_url = normalize_base(base_url)
        self.api = (api or "auto").lower()
        self.model = model or ""
        self.timeout = float(timeout)
        self.retries = max(0, int(retries))
        self.temperature = float(temperature)
        self.max_tokens = int(max_tokens)
        self.num_ctx = int(num_ctx)
        self.models: List[str] = []
        self.calls = 0
        self.prompt_tokens = 0

    # ------------------------------------------------------------------ #
    #  Обнаружение
    # ------------------------------------------------------------------ #
    def probe(self) -> bool:
        """Проверяет, что сервер отвечает, и уточняет api/model."""
        if not self.base_url:
            return False
        apis = [self.api] if self.api in ("ollama", "openai") else ["ollama", "openai"]
        for api in apis:
            models = self._list_models(api)
            if models is not None:
                self.api = api
                self.models = models
                self.model = self.pick_model(models, self.model)
                return True
        return False

    def _list_models(self, api: str) -> Optional[List[str]]:
        try:
            if api == "ollama":
                data = _request_json("GET", self.base_url + "/api/tags", timeout=PROBE_TIMEOUT)
                items = data.get("models") or []
                return [str(m.get("name") or m.get("model") or "") for m in items if m]
            data = _request_json("GET", self.base_url + "/v1/models", timeout=PROBE_TIMEOUT)
            items = data.get("data") or []
            return [str(m.get("id") or "") for m in items if m]
        except (AIError, AttributeError, TypeError):
            return None

    @staticmethod
    def pick_model(models: List[str], preferred: str = "") -> str:
        if preferred:
            if models and preferred not in models:
                base = preferred.split(":")[0]
                same_family = [m for m in models if m.split(":")[0] == base]
                if same_family:
                    return same_family[0]
            return preferred
        if not models:
            return ""
        for marker in ("coder", "code", "deepseek", "qwen", "llama", "mistral", "gpt"):
            for m in models:
                if marker in m.lower():
                    return m
        return models[0]

    @classmethod
    def autodetect(cls, settings: Any) -> Optional["LocalAIClient"]:
        if settings.ai_url:
            client = cls(settings.ai_url, settings.ai_api, settings.ai_model,
                         settings.ai_timeout, settings.ai_retries,
                         settings.temperature, settings.max_tokens, settings.num_ctx)
            if client.probe():
                return client
            util.warn("указанный ИИ-сервер не отвечает: %s", settings.ai_url)
            return None

        seen: List[str] = []
        candidates = []
        for raw in [os.environ.get("OLLAMA_HOST"), os.environ.get("CPPDECOMP_AI_URL")] + DEFAULT_URLS:
            if not raw:
                continue
            url = normalize_base(raw)
            if url and url not in seen:
                seen.append(url)
                candidates.append(url)

        models = settings.ai_model
        for url in candidates:
            client = cls(url, settings.ai_api, models,
                         settings.ai_timeout, settings.ai_retries,
                         settings.temperature, settings.max_tokens, settings.num_ctx)
            if client.probe():
                util.detail("локальный ИИ найден: %s", client.describe())
                return client
        return None

    # ------------------------------------------------------------------ #
    #  Запросы
    # ------------------------------------------------------------------ #
    def chat(self, system: str, user: str, temperature: Optional[float] = None,
             max_tokens: Optional[int] = None) -> str:
        last_error: Optional[Exception] = None
        for attempt in range(self.retries + 1):
            try:
                text = self._chat_once(system, user, temperature, max_tokens)
                self.calls += 1
                self.prompt_tokens += (len(system) + len(user)) // 4
                return text
            except AIConnectionError as exc:
                last_error = exc
            except AIHTTPError as exc:
                last_error = exc
                if 400 <= exc.status < 500 and exc.status not in (408, 429):
                    raise
            if attempt < self.retries:
                delay = min(8.0, 1.5 * (attempt + 1))
                util.detail("повтор запроса к ИИ через %.1f с (%s)", delay, last_error)
                time.sleep(delay)
        raise AIError("не удалось получить ответ от модели: %s" % last_error)

    def _chat_once(self, system: str, user: str, temperature: Optional[float],
                   max_tokens: Optional[int]) -> str:
        if not self.base_url:
            raise AIConnectionError("адрес ИИ-сервера не задан")
        if self.api == "openai" or (self.api == "auto" and self.base_url.endswith(":1234")):
            return self._chat_openai(system, user, temperature, max_tokens)
        if self.api == "ollama":
            return self._chat_ollama(system, user, temperature, max_tokens)
        # api=auto и неизвестный сервер: пробуем ollama, затем openai
        try:
            return self._chat_ollama(system, user, temperature, max_tokens)
        except AIHTTPError as exc:
            if exc.status in (404, 405):
                return self._chat_openai(system, user, temperature, max_tokens)
            raise

    def _chat_ollama(self, system: str, user: str, temperature: Optional[float],
                     max_tokens: Optional[int]) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "stream": False,
            "options": {
                "temperature": self.temperature if temperature is None else float(temperature),
                "num_predict": self.max_tokens if max_tokens is None else int(max_tokens),
                "num_ctx": self.num_ctx,
            },
        }
        data = _request_json("POST", self.base_url + "/api/chat", payload, timeout=self.timeout)
        msg = data.get("message") or {}
        content = msg.get("content") or data.get("response") or ""
        if not str(content).strip():
            raise AIError("пустой ответ Ollama (модель загружена?)")
        return str(content)

    def _chat_openai(self, system: str, user: str, temperature: Optional[float],
                     max_tokens: Optional[int]) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature if temperature is None else float(temperature),
            "max_tokens": self.max_tokens if max_tokens is None else int(max_tokens),
            "stream": False,
        }
        data = _request_json("POST", self.base_url + "/v1/chat/completions", payload,
                             timeout=self.timeout)
        choices = data.get("choices") or []
        if not choices:
            raise AIError("ответ без choices: %r" % str(data)[:200])
        message = choices[0].get("message") or {}
        content = message.get("content") or choices[0].get("text") or ""
        if isinstance(content, list):
            # некоторые серверы отдают content как список частей
            content = "".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
        if not str(content).strip():
            raise AIError("пустой ответ модели")
        return str(content)

    # ------------------------------------------------------------------ #
    def info(self) -> AIInfo:
        return AIInfo(api=self.api, base_url=self.base_url, model=self.model, models=self.models)

    def describe(self) -> str:
        return "%s @ %s (%s)" % (self.model or "модель-по-умолчанию", self.base_url, self.api)


def describe_available(settings: Any, client: Optional[LocalAIClient]) -> str:
    if client is None:
        return "эвристический режим (ИИ не найден)"
    return "%s, %d запросов" % (client.describe(), client.calls) if client.calls else client.describe()
