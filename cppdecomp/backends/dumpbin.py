"""Бэкенд `dumpbin`: дизассемблер из состава MSVC.

Для .obj/.lib сохраняются имена и деманглированные подписи.
Для .exe/.dll границы функций берутся из таблицы .pdata (x64/arm64) либо
восстанавливаются эвристикой по вызовам и выравниванию.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from .. import detect, pe, util
from ..binaries import FoundFile
from ..models import FunctionUnit
from ..split import split_dumpbin_addresses, split_dumpbin_labelled, split_asm_units
from .base import Backend

TIMEOUT = 1800.0

_INSN = re.compile(r"^\s*([0-9A-Fa-f]{4,16}):\s+(.+)$", re.M)
_CALL = re.compile(r"\b(?:call|jmp)\w*\s+([0-9A-Fa-f]{4,16})\b")
_COFF_EXTS = {".obj", ".o", ".lib", ".a"}


class DumpbinBackend(Backend):
    name = "dumpbin"
    display = "dumpbin (дизассемблер MSVC)"

    def __init__(self, settings, tools=None):
        super().__init__(settings, tools)
        self._exe: Optional[str] = self.tools.dumpbin or detect.find_dumpbin()
        self._cache: Dict[str, List[FunctionUnit]] = {}

    def available(self):
        if not self._exe:
            return False, ("dumpbin не найден. Установите Visual Studio Build Tools "
                           "(компонент MSVC) или добавьте dumpbin.exe в PATH.")
        return True, self._exe

    def _disasm(self, path: Path) -> str:
        res = util.run([self._exe, "/nologo", "/disasm:nobytes", str(path)], timeout=TIMEOUT)
        if res.ok and res.out.strip():
            return res.out
        detail = (res.text or "").strip()
        if "LNK" in detail or "unrecognized" in detail.lower():
            raise RuntimeError("dumpbin не смог прочитать файл: %s" % detail[:300])
        if res.out.strip():
            return res.out
        raise RuntimeError("dumpbin не дал вывода: %s" % (detail[:300] or "нет данных"))

    def decompile(self, found: FoundFile, workdir: Path) -> List[FunctionUnit]:
        if not self._exe:
            raise RuntimeError("dumpbin недоступен")
        key = str(found.path)
        if key in self._cache:
            return self._cache[key]

        path = found.path
        suffix = path.suffix.lower()
        text = self._disasm(path)

        units: List[FunctionUnit] = []
        symbols: Dict[int, str] = {}

        if suffix in _COFF_EXTS:
            units = split_dumpbin_labelled(text, origin=key)
            if not units:
                units = split_asm_units(text, origin=key)

        if not units:
            info = pe.parse_pe(path)
            if info:
                symbols = {addr: name for name, addr in info.exports}
                if info.functions:
                    units = split_dumpbin_addresses(text, info.functions, origin=key,
                                                    symbols=symbols)
            if not units:
                ranges = heuristic_ranges(text)
                if ranges:
                    units = split_dumpbin_addresses(text, ranges, origin=key, symbols=symbols)

        if not units:
            raise RuntimeError("не удалось разобрать дизассемблер dumpbin")

        for u in units:
            if u.name.startswith("sub_"):
                u.meta.setdefault("nameless", True)
        units = [u for u in units if _insn_count(u.body) >= 2]
        self._cache[key] = units
        return units


def _insn_count(body: str) -> int:
    return len(_INSN.findall(body or ""))


def heuristic_ranges(text: str) -> List[Tuple[int, int]]:
    """Границы функций без .pdata: цели вызовов + адреса после выравнивающих int3."""
    insns: List[Tuple[int, str]] = []
    for m in _INSN.finditer(text):
        insns.append((int(m.group(1), 16), m.group(2).strip()))
    if len(insns) < 4:
        return []

    addresses = {a for a, _ in insns}
    starts = {insns[0][0]}
    prev_int3 = False
    for addr, insn in insns:
        if prev_int3 and addr % 16 == 0:
            starts.add(addr)
        prev_int3 = insn.startswith("int 3") or insn == "int3"
        if re.match(r"^(?:call|jmp)\w*\s+[0-9A-Fa-f]{4,16}$", insn):
            m = _CALL.search(insn)
            if m:
                target = int(m.group(1), 16)
                if target in addresses and target > addr:
                    starts.add(target)

    ordered = sorted(a for a in starts if a in addresses)
    if len(ordered) < 2:
        return []
    ranges: List[Tuple[int, int]] = []
    for i, start in enumerate(ordered):
        end = ordered[i + 1] if i + 1 < len(ordered) else insns[-1][0] + 16
        if end > start:
            ranges.append((start, end))
    return ranges
