"""Бэкенд `import`: работает с уже готовыми дампами псевдокода или исходниками.

Полезен, когда декомпилятор запускали отдельно (Ghidra GUI, IDA, RetDec) и нужно
прогнать результаты через локальную LLM: рефакторинг, переименование, документация.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import List

from .. import util
from ..binaries import FoundFile
from ..models import FunctionUnit
from ..split import split_asm_units, split_c_functions
from .base import Backend

_ASM_LINE = re.compile(r"^\s*(?:[0-9a-fA-F]{4,16}:|\s*[0-9a-fA-F]{4,16}\s+<)", re.M)


def looks_like_asm(text: str) -> bool:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 6:
        return False
    hits = len(_ASM_LINE.findall(text))
    return hits / len(lines) > 0.5


class ImportBackend(Backend):
    name = "import"
    display = "import (готовый псевдокод / исходники)"
    text_mode = True

    def decompile(self, found: FoundFile, workdir: Path) -> List[FunctionUnit]:
        text = util.read_text(found.path, limit=64 * 1024 * 1024)
        if looks_like_asm(text):
            units = split_asm_units(text, origin=str(found.path))
            if units:
                for unit in units:
                    unit.meta.setdefault("decompiler", "import/asm")
                return units
        units = split_c_functions(text, origin=str(found.path))
        for unit in units:
            unit.meta.setdefault("decompiler", "import")
        return units
