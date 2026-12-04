"""Базовый интерфейс бэкенда-декомпилятора."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from ..binaries import FoundFile
from ..config import Settings
from ..detect import ToolSet
from ..models import FunctionUnit


class Backend:
    name = "base"
    display = "base"
    text_mode = False           # True, если бэкенд работает с текстовыми дампами

    def __init__(self, settings: Settings, tools: Optional[ToolSet] = None) -> None:
        self.settings = settings
        self.tools = tools or ToolSet()

    def available(self) -> Tuple[bool, str]:
        return True, ""

    def prepare(self, files: Sequence[FoundFile], workdir: Path) -> None:
        """Необязательная пакетная подготовка (например, один запуск Ghidra на всё)."""

    def decompile(self, found: FoundFile, workdir: Path) -> List[FunctionUnit]:
        raise NotImplementedError

    def cleanup(self) -> None:
        """Освобождение ресурсов после прогона."""

    def describe(self) -> str:
        return self.display
