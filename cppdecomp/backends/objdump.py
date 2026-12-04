"""Бэкенд `objdump`: дизассемблирование GNU/LLVM objdump (ELF, PE, Mach-O, архивы)."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from .. import detect, util
from ..binaries import FoundFile
from ..models import FunctionUnit
from ..split import split_asm_units
from .base import Backend

TIMEOUT = 1800.0


class ObjdumpBackend(Backend):
    name = "objdump"
    display = "objdump (дизассемблер)"

    def __init__(self, settings, tools=None):
        super().__init__(settings, tools)
        self._exe: Optional[str] = self.tools.objdump or detect.find_objdump()

    def available(self):
        if not self._exe:
            return False, ("objdump не найден. Установите binutils / LLVM "
                           "(winget install LLVM.LLVM) или укажите путь в PATH.")
        return True, self._exe

    def _args(self, path: Path, demangle: bool, raw: bool = False) -> List[str]:
        exe = self._exe or "objdump"
        low = Path(exe).name.lower()
        args = [exe, "-d"]
        if raw:
            args += ["-w"]
        if "llvm-objdump" not in low:
            args.append("--no-show-raw-insn")
            if demangle:
                args.append("-C")
        return args + [str(path)]

    def decompile(self, found: FoundFile, workdir: Path) -> List[FunctionUnit]:
        if not self._exe:
            raise RuntimeError("objdump недоступен")

        attempts = [
            self._args(found.path, demangle=True),
            self._args(found.path, demangle=False),
            self._args(found.path, demangle=True, raw=True),
        ]
        last: Optional[util.RunResult] = None
        text = ""
        for args in attempts:
            res = util.run(args, timeout=TIMEOUT)
            last = res
            if res.ok and res.out.strip():
                text = res.out
                break
            if res.ok and not res.out.strip():
                raise RuntimeError("objdump не вернул дизассемблер (файл без кода?)")
        if not text:
            msg = (last.text if last else "")[:400]
            raise RuntimeError("objdump завершился с ошибкой: %s" % (msg or "нет вывода"))

        units = split_asm_units(text, origin=str(found.path))
        if not units:
            raise RuntimeError("не удалось выделить функции из вывода objdump")
        return units
