"""Mock-сервер локального ИИ.

Позволяет проверить весь конвейер без установки модели: отвечает по протоколу
Ollama (`/api/tags`, `/api/chat`) и OpenAI (`/v1/models`, `/v1/chat/completions`),
а «интеллект» берёт из эвристического рефайнера.

    python -m cppdecomp mock-ai --port 11434
    python -m cppdecomp run demo\\hello.exe        # найдёт mock автоматически
"""

from __future__ import annotations

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional, Tuple

from .. import util
from ..models import FunctionUnit
from .heuristic import heuristic_answer

_FENCE = re.compile(r"```(cpp|c\+\+|c|asm)?[ \t]*\r?\n(.*?)```", re.S)


def _extract_prompt(user_text: str) -> Tuple[str, str, str, str]:
    """Возвращает (body, language, name, signature) из промпта cppdecomp."""
    blocks = _FENCE.findall(user_text or "")
    body, language = "", "c"
    if blocks:
        lang, code = max(blocks, key=lambda b: len(b[1]))
        body = code
        language = "asm" if (lang or "").strip().lower() == "asm" else "c"
    if not body:
        body = user_text or ""

    name = ""
    m = re.search(r"Функция:\s*([^\s(]+)", user_text or "")
    if m:
        name = m.group(1)
    sig = ""
    m = re.search(r"Оригинальная сигнатура:\s*(.+)", user_text or "")
    if m:
        sig = m.group(1).strip()
    return body, language, name or "FUN_mock", sig


_SYNTH_MARKERS = ("OVERVIEW", "HEADER")


def _synthesis_reply(user_text: str, model: str) -> str:
    """Ответ на запрос сводки по модулю: обзор + заголовочный файл."""
    entries = []
    for line in user_text.splitlines():
        line = line.strip()
        if not line.startswith("- "):
            continue
        item = line[2:]
        sig, _, summary = item.partition(" :: ")
        sig = sig.strip()
        if not sig or " " not in sig:
            continue
        entries.append((sig, summary.strip()))

    decls = ["#pragma once", "#include <cstdint>", "", "// Восстановленные функции модуля", ""]
    names = []
    for sig, summary in entries[:200]:
        if summary:
            decls.append("// %s" % summary[:140])
        decls.append(sig.rstrip(";") + ";")
        decls.append("")
        base = sig.split("(", 1)[0].split()
        if base:
            names.append(base[-1])

    overview = ("Модуль восстановлен из машинного кода. Содержит %d функций: %s. "
                "Функции работают с конфигурацией, файлами и строками; детальный контракт "
                "каждой функции описан в комментариях рядом с объявлением.")
    overview = overview % (len(entries), ", ".join(names[:12]) or "—")

    return ("OVERVIEW:\n%s\n\nHEADER:\n```cpp\n%s\n```\n"
            % (overview, "\n".join(decls).rstrip()))


def build_reply(user_text: str, model: str = "mock-coder") -> str:
    text = user_text or ""
    synth = ("HEADER:" in text or "OVERVIEW:" in text or "Составь описание модуля" in text
             or "заголовочный файл" in text)
    if synth and "Функция:" not in text:
        return _synthesis_reply(text, model)

    body, language, name, signature = _extract_prompt(text)
    unit = FunctionUnit(name=name, signature=signature, body=body, language=language, index=0)
    answer = heuristic_answer(unit, "ru")
    return (
        "NAME: %s\n"
        "SIGNATURE: %s\n"
        "SUMMARY: %s\n"
        "CONFIDENCE: 0.45\n"
        "TAGS: mock, restored\n"
        "CODE:\n```cpp\n%s\n```\n"
    ) % (answer.name, answer.signature or name, answer.summary, answer.code)


class _Handler(BaseHTTPRequestHandler):
    server_version = "cppdecomp-mock/1.0"
    protocol_version = "HTTP/1.1"

    # ---- утилиты ---- #
    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003
        if getattr(self.server, "verbose", False):
            util.detail("mock-ai: " + (fmt % args))

    def _send(self, code: int, payload: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _json(self, obj: Any, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json")

    def _read_json(self) -> Dict[str, Any]:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
            return data if isinstance(data, dict) else {}
        except ValueError:
            return {}

    # ---- GET ---- #
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        model = self.server.model  # type: ignore[attr-defined]
        if path in ("/api/tags", "/api/tags/"):
            self._json({"models": [{
                "name": model, "model": model, "size": 1_500_000_000,
                "digest": "mock", "modified_at": "2025-01-01T00:00:00Z",
                "details": {"family": "mock", "parameter_size": "1.5B"},
            }]})
        elif path.rstrip("/") in ("/v1/models", "/models"):
            self._json({"object": "list", "data": [{
                "id": model, "object": "model", "created": int(time.time()),
                "owned_by": "cppdecomp-mock",
            }]})
        elif path in ("/health", "/"):
            html = ("<html><body><h3>cppdecomp mock AI</h3>"
                    "<p>Ollama: <code>/api/tags</code>, <code>/api/chat</code></p>"
                    "<p>OpenAI: <code>/v1/models</code>, <code>/v1/chat/completions</code></p>"
                    "<p>model: <b>%s</b></p></body></html>") % model
            self._send(200, html.encode("utf-8"), "text/html; charset=utf-8")
        else:
            self._json({"error": "not found"}, 404)

    # ---- POST ---- #
    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        data = self._read_json()
        delay = getattr(self.server, "delay", 0.0)
        if delay:
            time.sleep(delay)

        if path in ("/api/chat", "/api/generate"):
            messages = data.get("messages") or []
            user_text = ""
            for msg in reversed(messages):
                if msg.get("role") == "user":
                    user_text = str(msg.get("content") or "")
                    break
            if not user_text:
                user_text = str(data.get("prompt") or "")
            content = build_reply(user_text, self.server.model)  # type: ignore[attr-defined]
            self._json({
                "model": self.server.model,  # type: ignore[attr-defined]
                "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "message": {"role": "assistant", "content": content},
                "done": True,
                "done_reason": "stop",
                "total_duration": 1,
                "eval_count": len(content) // 4,
            })
            return

        if path.rstrip("/") in ("/v1/chat/completions", "/chat/completions"):
            messages = data.get("messages") or []
            user_text = ""
            for msg in reversed(messages):
                if msg.get("role") == "user":
                    user_text = str(msg.get("content") or "")
                    break
            content = build_reply(user_text, self.server.model)  # type: ignore[attr-defined]
            self._json({
                "id": "chatcmpl-mock",
                "object": "chat.completion",
                "created": int(time.time()),
                "model": self.server.model,  # type: ignore[attr-defined]
                "choices": [{
                    "index": 0,
                    "message": {"role": "assistant", "content": content},
                    "finish_reason": "stop",
                }],
                "usage": {"prompt_tokens": len(user_text) // 4,
                          "completion_tokens": len(content) // 4,
                          "total_tokens": (len(user_text) + len(content)) // 4},
            })
            return

        self._json({"error": "not found"}, 404)


class MockServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, addr: Tuple[str, int], model: str = "mock-coder:1.5b",
                 delay: float = 0.0, verbose: bool = False) -> None:
        super().__init__(addr, _Handler)
        self.model = model
        self.delay = delay
        self.verbose = verbose


def run_mock_server(host: str = "127.0.0.1", port: int = 11434, model: str = "mock-coder:1.5b",
                    delay: float = 0.0, verbose: bool = False, stop_event: Optional[threading.Event] = None) -> None:
    server = MockServer((host, port), model=model, delay=delay, verbose=verbose)
    url = "http://%s:%d" % (host, server.server_address[1])
    util.ok("mock-ИИ запущен: %s (модель %s)", url, model)
    util.info("  Ollama API : %s/api/chat", url)
    util.info("  OpenAI API : %s/v1/chat/completions", url)
    util.info("  Остановка  : Ctrl+C")
    thread = threading.Thread(target=server.serve_forever, name="mock-ai", daemon=True)
    thread.start()
    try:
        if stop_event is not None:
            stop_event.wait()
        else:
            while thread.is_alive():
                thread.join(0.5)
    except KeyboardInterrupt:
        util.info("остановка mock-ИИ")
    finally:
        server.shutdown()
        server.server_close()
