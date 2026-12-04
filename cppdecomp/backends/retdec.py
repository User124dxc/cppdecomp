"""Бэкенд `retdec`: полноценный декомпилятор RetDec (bin -> C)."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from .. import detect, util
from ..binaries import FoundFile
from ..models import FunctionUnit
from ..split import split_c_functions
from .base import Backend

TIMEOUT = 3600.0


class RetdecBackend(Backend):
    name = "retdec"
    display = "RetDec (декомпилятор)"

    def __init__(self, settings, tools=None):
        super().__init__(settings, tools)
        self._exe: Optional[str] = self.tools.retdec or detect.find_retdec()

    def available(self):
        if not self._exe:
            return False, ("RetDec не найден. Скачайте сборку с "
                           "https://github.com/avast/retdec/releases и добавьте "
                           "retdec-decompiler в PATH.")
        return True, self._exe

    def decompile(self, found: FoundFile, workdir: Path) -> List[FunctionUnit]:
        if not self._exe:
            raise RuntimeError("RetDec недоступен")

        out_dir = util.ensure_dir(workdir / "retdec" / util.safe_name(found.path.stem))
        out_c = out_dir / (util.safe_name(found.path.stem) + ".c")

        args = [self._exe, "--output", str(out_c), "--mode", "bin", str(found.path)]
        res = util.run(args, timeout=TIMEOUT, cwd=out_dir)

        if not out_c.is_file():
            # некоторые версии сами добавляют расширение
            candidates = list(out_dir.glob("*.c"))
            if candidates:
                out_c = candidates[0]

        if not out_c.is_file():
            raise RuntimeError("RetDec не создал файл: %s" % (res.text or "")[:400])

        text = util.read_text(out_c)
        units = split_c_functions(text, origin=str(found.path))
        if not units:
            raise RuntimeError("RetDec вернул пустой результат")
        return units
