"""Модели данных, которыми обмениваются бэкенды, AI-слой и сборщик отчёта."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class FunctionUnit:
    """Одна функция (или её фрагмент), которую надо «оживить» с помощью ИИ."""

    name: str
    signature: str = ""
    body: str = ""                      # псевдокод или ассемблер
    language: str = "c"                 # "c" | "asm"
    entry: str = ""                     # адрес/смещение
    index: int = 0
    origin: str = ""                    # путь к бинарнику/дампу
    meta: Dict[str, Any] = field(default_factory=dict)

    # результаты восстановления
    new_name: str = ""
    new_signature: str = ""
    summary: str = ""
    tags: List[str] = field(default_factory=list)
    confidence: float = 0.0
    refined_body: str = ""
    status: str = "pending"             # pending|ai|cache|heuristic|fallback|error|skipped
    error: str = ""
    seconds: float = 0.0

    @property
    def display_name(self) -> str:
        return self.new_name or self.name

    @property
    def effective_body(self) -> str:
        return self.refined_body or self.body

    @property
    def effective_signature(self) -> str:
        return self.new_signature or self.signature

    def to_dict(self) -> Dict[str, Any]:
        d = {
            "index": self.index,
            "name": self.name,
            "signature": self.signature,
            "entry": self.entry,
            "language": self.language,
            "origin": self.origin,
            "new_name": self.new_name,
            "new_signature": self.new_signature,
            "summary": self.summary,
            "tags": list(self.tags),
            "confidence": round(float(self.confidence), 3),
            "status": self.status,
            "error": self.error,
            "seconds": round(float(self.seconds), 2),
            "body_chars": len(self.body or ""),
            "meta": dict(self.meta),
        }
        return d


@dataclass
class BinaryResult:
    """Результат обработки одного входного файла (бинарника или дампа)."""

    path: str
    kind: str = ""                      # pe|elf|macho|ar|text|?
    backend: str = ""
    units: List[FunctionUnit] = field(default_factory=list)
    overview: str = ""                  # связный текст от ИИ про модуль
    symbols: List[Dict[str, Any]] = field(default_factory=list)
    imports: List[Dict[str, Any]] = field(default_factory=list)
    exports: List[Dict[str, Any]] = field(default_factory=list)
    header: str = ""
    syntax: str = ""                    # ok | ошибки | нет компилятора
    syntax_log: str = ""
    errors: List[str] = field(default_factory=list)
    seconds: float = 0.0
    status: str = "ok"                  # ok|partial|error|skipped

    @property
    def ai_done(self) -> int:
        return sum(1 for u in self.units if u.status in ("ai", "cache"))

    @property
    def fallback_done(self) -> int:
        return sum(1 for u in self.units if u.status in ("heuristic", "fallback"))

    @property
    def failed(self) -> int:
        return sum(1 for u in self.units if u.status == "error")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": self.path,
            "kind": self.kind,
            "backend": self.backend,
            "overview": self.overview,
            "status": self.status,
            "errors": list(self.errors),
            "syntax": self.syntax,
            "syntax_log": self.syntax_log,
            "seconds": round(float(self.seconds), 2),
            "stats": {
                "units": len(self.units),
                "ai": self.ai_done,
                "fallback": self.fallback_done,
                "failed": self.failed,
            },
            "imports": list(self.imports),
            "exports": list(self.exports),
            "units": [u.to_dict() for u in self.units],
        }


@dataclass
class RunReport:
    """Итог всего запуска — идёт в manifest.json и report.md."""

    started_at: str = ""
    finished_at: str = ""
    seconds: float = 0.0
    target: str = ""
    backend: str = ""
    ai_mode: str = ""                   # "ai" | "heuristic"
    ai_api: str = ""
    ai_model: str = ""
    ai_url: str = ""
    comment_lang: str = "ru"
    binaries: List[BinaryResult] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    version: str = ""

    @property
    def total_units(self) -> int:
        return sum(len(b.units) for b in self.binaries)

    @property
    def total_ai(self) -> int:
        return sum(b.ai_done for b in self.binaries)

    @property
    def total_fallback(self) -> int:
        return sum(b.fallback_done for b in self.binaries)

    @property
    def total_failed(self) -> int:
        return sum(b.failed for b in self.binaries)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "seconds": round(float(self.seconds), 2),
            "target": self.target,
            "backend": self.backend,
            "ai_mode": self.ai_mode,
            "ai_api": self.ai_api,
            "ai_model": self.ai_model,
            "ai_url": self.ai_url,
            "comment_lang": self.comment_lang,
            "stats": {
                "files": len(self.binaries),
                "units": self.total_units,
                "ai": self.total_ai,
                "fallback": self.total_fallback,
                "failed": self.total_failed,
            },
            "warnings": list(self.warnings),
            "binaries": [b.to_dict() for b in self.binaries],
        }
