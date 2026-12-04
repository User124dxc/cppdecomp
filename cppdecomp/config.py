"""Настройки запуска: значения по умолчанию, файл конфигурации, переменные среды."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Optional

from . import util

VERSION = "1.0.0"
PROMPT_VERSION = "p3"          # меняется при изменении промптов -> сбрасывает кэш

CONFIG_FILENAME = ".cppdecomp.json"

#: переменные окружения, которые перекрывают настройки
ENV_MAP = {
    "CPPDECOMP_AI_URL": "ai_url",
    "CPPDECOMP_AI_API": "ai_api",
    "CPPDECOMP_AI_MODEL": "ai_model",
    "CPPDECOMP_MODEL": "ai_model",
    "CPPDECOMP_BACKEND": "backend",
    "CPPDECOMP_COMMENT_LANG": "comment_lang",
    "CPPDECOMP_CONCURRENCY": "concurrency",
    "OLLAMA_HOST": "ollama_host",
}


@dataclass
class Settings:
    # --- что и куда ---
    target: str = "."
    out_dir: str = "decompiled"
    backend: str = "auto"
    include: List[str] = field(default_factory=list)
    exclude: List[str] = field(default_factory=list)
    max_file_mb: float = 200.0
    max_functions: int = 0            # 0 = без ограничения
    min_function_chars: int = 0

    # --- локальный ИИ ---
    ai_url: str = ""
    ai_api: str = "auto"              # auto | ollama | openai
    ai_model: str = ""
    ai_timeout: float = 240.0
    ai_retries: int = 2
    temperature: float = 0.2
    max_tokens: int = 1600
    num_ctx: int = 8192
    no_ai: bool = False

    # --- обработка ---
    concurrency: int = 2
    max_chars: int = 7000             # сколько символов функции отдавать модели за раз
    comment_lang: str = "ru"
    cache: bool = True
    synthesize: bool = True           # делать сводку по модулю/заголовок
    keep_original: bool = True
    verify: bool = False              # пробовать компилировать результат (если есть компилятор)
    verbose: int = 1
    config_path: str = ""
    dry_run: bool = False

    # ------------------------------------------------------------------ #
    #  Пути
    # ------------------------------------------------------------------ #
    def target_path(self) -> Path:
        return Path(self.target).expanduser()

    def out_path(self) -> Path:
        return Path(self.out_dir).expanduser()

    def cache_path(self) -> Path:
        return self.out_path() / ".cppdecomp-cache"

    def work_path(self) -> Path:
        # без ведущей точки: Ghidra отказывается работать с путями, где элемент
        # каталога начинается с '.' ("Path element starting with '.' is not permitted")
        return self.out_path() / "cppdecomp-work"

    # ------------------------------------------------------------------ #
    #  Сериализация
    # ------------------------------------------------------------------ #
    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Settings":
        known = {f.name for f in fields(cls)}
        clean = {k: v for k, v in (data or {}).items() if k in known}
        return cls(**clean)

    def apply_env(self) -> None:
        import os

        for env_name, attr in ENV_MAP.items():
            val = os.environ.get(env_name)
            if not val:
                continue
            if attr == "ollama_host":
                if not self.ai_url:
                    val = val.strip()
                    if "://" not in val:
                        val = "http://" + val
                    self.ai_url = val
                continue
            if attr in ("concurrency",):
                try:
                    setattr(self, attr, int(val))
                except ValueError:
                    pass
            else:
                setattr(self, attr, val)


def find_config_file(start: Path) -> Optional[Path]:
    """Ищем .cppdecomp.json вверх по дереву от указанного пути."""
    cur = start if start.is_dir() else start.parent
    cur = cur.resolve()
    for _ in range(6):
        candidate = cur / CONFIG_FILENAME
        if candidate.is_file():
            return candidate
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def load_settings(args: Any) -> Settings:
    """Собирает настройки: умолчания -> файл -> env -> аргументы командной строки."""
    target = getattr(args, "target", None) or "."
    if isinstance(target, (list, tuple)):
        target = target[0] if target else "."
    cfg_file = find_config_file(Path(str(target)).expanduser())
    settings = Settings()
    if cfg_file:
        data = util.read_json(cfg_file, default={}) or {}
        settings = Settings.from_dict(data)
        settings.config_path = str(cfg_file)
        util.detail("конфигурация: %s", cfg_file)

    settings.apply_env()

    for f in fields(Settings):
        if f.name == "target":
            continue
        val = getattr(args, f.name, None)
        if val is None:
            continue
        setattr(settings, f.name, val)

    settings.target = str(Path(str(target)).expanduser())
    if settings.verify and settings.dry_run:
        settings.dry_run = True
    util.set_verbosity(int(settings.verbose))
    return settings


def settings_snapshot(settings: Settings) -> Dict[str, Any]:
    """Безопасный для отчёта срез настроек (без путей к кэшу и пр.)."""
    d = settings.to_dict()
    for key in ("config_path",):
        d.pop(key, None)
    return d
