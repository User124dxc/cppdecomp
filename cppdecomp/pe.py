"""Минимальный разбор PE/COFF: секции, таблица функций (.pdata), экспорт, импорт, PDB.

Нужен для того, чтобы на Windows можно было резать дизассемблер на функции без
символов: x64-бинарники MSVC всегда содержат .pdata с точными границами функций.
"""

from __future__ import annotations

import mmap
import struct
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

MACHINES = {
    0x014C: "x86",
    0x8664: "x64",
    0x01C0: "arm",
    0x01C4: "armv7",
    0xAA64: "arm64",
    0x0200: "ia64",
    0x5032: "riscv32",
    0x5064: "riscv64",
}


@dataclass
class Section:
    name: str
    va: int
    vsize: int
    raw_ptr: int
    raw_size: int
    characteristics: int

    @property
    def end_va(self) -> int:
        return self.va + max(self.vsize, self.raw_size)


@dataclass
class PEInfo:
    path: str
    machine: int = 0
    arch: str = ""
    is_64: bool = True
    is_dll: bool = False
    image_base: int = 0
    entry_rva: int = 0
    sections: List[Section] = field(default_factory=list)
    functions: List[Tuple[int, int]] = field(default_factory=list)
    exports: List[Tuple[str, int]] = field(default_factory=list)
    imports: Dict[str, List[str]] = field(default_factory=dict)
    pdb_path: str = ""
    timestamp: int = 0

    def rva_to_off(self, rva: int) -> int:
        for s in self.sections:
            if s.va <= rva < s.end_va:
                return s.raw_ptr + (rva - s.va)
            if s.va > rva:
                break
        return rva  # заголовки / файл без секций

    def section_of(self, va: int) -> str:
        rva = va - self.image_base
        for s in self.sections:
            if s.va <= rva < s.end_va:
                return s.name
        return ""


def parse_pe(path: Path | str, max_size: int = 512 * 1024 * 1024) -> Optional[PEInfo]:
    path = Path(path)
    try:
        size = path.stat().st_size
    except OSError:
        return None
    if size < 64 or size > max_size:
        return None

    with open(path, "rb") as f:
        try:
            mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except (OSError, ValueError):
            return None
        try:
            return _parse(mm, str(path))
        except (struct.error, ValueError, IndexError):
            return None
        finally:
            mm.close()


def _u16(buf, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def _u32(buf, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def _u64(buf, off: int) -> int:
    return struct.unpack_from("<Q", buf, off)[0]


def _cstr(buf, off: int, limit: int = 512) -> str:
    end = off
    while end < len(buf) and end - off < limit and buf[end] != 0:
        end += 1
    return bytes(buf[off:end]).decode("utf-8", "replace")


def _parse(buf, path: str) -> Optional[PEInfo]:
    if bytes(buf[0:2]) != b"MZ":
        return None
    lfanew = _u32(buf, 0x3C)
    if lfanew + 24 > len(buf) or bytes(buf[lfanew:lfanew + 4]) != b"PE\0\0":
        return None

    coff = lfanew + 4
    machine = _u16(buf, coff)
    nsections = _u16(buf, coff + 2)
    timestamp = _u32(buf, coff + 4)
    opt_size = _u16(buf, coff + 16)
    characteristics = _u16(buf, coff + 18)
    opt = coff + 20

    info = PEInfo(path=path, machine=machine, arch=MACHINES.get(machine, "unknown"),
                  timestamp=timestamp, is_dll=bool(characteristics & 0x2000))

    magic = _u16(buf, opt)
    if magic == 0x20B:
        info.is_64 = True
        info.image_base = _u64(buf, opt + 24)
        dd_off = opt + 112
        dd_count = _u32(buf, opt + 108) if opt + 112 <= len(buf) else 0
    elif magic == 0x10B:
        info.is_64 = False
        info.image_base = _u32(buf, opt + 28)
        dd_off = opt + 96
        dd_count = _u32(buf, opt + 92) if opt + 96 <= len(buf) else 0
    else:
        return info

    info.entry_rva = _u32(buf, opt + 16)

    sec_off = opt + opt_size
    for i in range(nsections):
        base = sec_off + i * 40
        if base + 40 > len(buf):
            break
        raw_name = bytes(buf[base:base + 8]).rstrip(b"\x00")
        name = raw_name.decode("ascii", "replace")
        info.sections.append(Section(
            name=name,
            vsize=_u32(buf, base + 8),
            va=_u32(buf, base + 12),
            raw_size=_u32(buf, base + 16),
            raw_ptr=_u32(buf, base + 20),
            characteristics=_u32(buf, base + 36),
        ))

    dirs: List[Tuple[int, int]] = []
    for i in range(min(max(dd_count, 0), 16)):
        base = dd_off + i * 8
        if base + 8 > len(buf):
            dirs.append((0, 0))
            continue
        dirs.append((_u32(buf, base), _u32(buf, base + 4)))

    def dir_at(idx: int) -> Tuple[int, int]:
        return dirs[idx] if idx < len(dirs) else (0, 0)

    # --- таблица функций (x64/arm64 .pdata) ---
    rva, sz = dir_at(3)
    if rva and sz and sz % 12 == 0:
        off = info.rva_to_off(rva)
        count = min(sz // 12, 200000)
        for i in range(count):
            base = off + i * 12
            if base + 12 > len(buf):
                break
            begin = _u32(buf, base)
            end = _u32(buf, base + 4)
            if begin == 0 or end <= begin:
                continue
            info.functions.append((begin + info.image_base, end + info.image_base))
        info.functions.sort()

    # --- экспорт ---
    rva, sz = dir_at(0)
    if rva and sz >= 40:
        off = info.rva_to_off(rva)
        try:
            n_funcs = _u32(buf, off + 20)
            n_names = _u32(buf, off + 24)
            addr_funcs = _u32(buf, off + 28)
            addr_names = _u32(buf, off + 32)
            addr_ords = _u32(buf, off + 36)
            if 0 < n_names < 100000:
                noff = info.rva_to_off(addr_names)
                ooff = info.rva_to_off(addr_ords)
                foff = info.rva_to_off(addr_funcs)
                for i in range(min(n_names, 5000)):
                    name_rva = _u32(buf, noff + i * 4)
                    ordinal = _u16(buf, ooff + i * 2)
                    if ordinal >= n_funcs:
                        continue
                    func_rva = _u32(buf, foff + ordinal * 4)
                    name = _cstr(buf, info.rva_to_off(name_rva))
                    if name:
                        info.exports.append((name, func_rva + info.image_base))
        except (struct.error, IndexError):
            pass

    # --- импорт ---
    rva, sz = dir_at(1)
    if rva and sz:
        try:
            off = info.rva_to_off(rva)
            for i in range(4096):
                base = off + i * 20
                if base + 20 > len(buf):
                    break
                orig_thunk = _u32(buf, base)
                name_rva = _u32(buf, base + 12)
                first_thunk = _u32(buf, base + 16)
                if not (orig_thunk or name_rva or first_thunk):
                    break
                dll = _cstr(buf, info.rva_to_off(name_rva))
                thunk_rva = orig_thunk or first_thunk
                names: List[str] = []
                if thunk_rva:
                    toff = info.rva_to_off(thunk_rva)
                    step = 8 if info.is_64 else 4
                    for j in range(4096):
                        pos = toff + j * step
                        if pos + step > len(buf):
                            break
                        val = _u64(buf, pos) if info.is_64 else _u32(buf, pos)
                        if val == 0:
                            break
                        if val & (1 << (63 if info.is_64 else 31)):
                            names.append("ord_%d" % (val & 0xFFFF))
                        else:
                            hint_name = info.rva_to_off(val & 0x7FFFFFFF)
                            nm = _cstr(buf, hint_name + 2)
                            if nm:
                                names.append(nm)
                if dll or names:
                    info.imports.setdefault(dll or "?", []).extend(names)
        except (struct.error, IndexError):
            pass

    # --- PDB ---
    rva, sz = dir_at(6)
    if rva and sz:
        try:
            off = info.rva_to_off(rva)
            d_type = _u32(buf, off + 12)
            d_size = _u32(buf, off + 16)
            d_addr = _u32(buf, off + 20)
            d_ptr = _u32(buf, off + 24)
            if d_type == 2 and 0 < d_size < 4096:
                base = d_ptr if d_ptr else info.rva_to_off(d_addr)
                if bytes(buf[base:base + 4]) == b"RSDS":
                    info.pdb_path = _cstr(buf, base + 24, limit=1024)
        except (struct.error, IndexError):
            pass

    return info


def format_imports(info: PEInfo, limit: int = 400) -> List[Dict[str, object]]:
    out: List[Dict[str, object]] = []
    for dll, names in list(info.imports.items())[:60]:
        out.append({"dll": dll, "functions": names[:limit]})
    return out


def format_exports(info: PEInfo) -> List[Dict[str, object]]:
    return [{"name": n, "address": "0x%X" % a} for n, a in info.exports[:500]]
