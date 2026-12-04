"""Поиск входных файлов: бинарников или текстовых дампов псевдокода."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

from . import util
from .config import Settings

BINARY_EXTS = {
    ".exe", ".dll", ".sys", ".ocx", ".cpl", ".scr", ".efi", ".pyd", ".node",
    ".so", ".dylib", ".bundle", ".o", ".obj", ".a", ".lib", ".ko", ".elf",
    ".out", ".bin", ".rom", ".axf", ".wasm",
}

TEXT_EXTS = {
    ".c", ".cc", ".cpp", ".cxx", ".c++", ".h", ".hh", ".hpp", ".hxx", ".inl",
    ".ipp", ".i", ".ii", ".txt", ".pseudo", ".dec", ".decompiled", ".dump",
    ".asm", ".s", ".lst", ".json",
}

DEFAULT_EXCLUDES = [
    ".git/**", ".hg/**", ".svn/**", "node_modules/**", "__pycache__/**",
    ".venv/**", "venv/**", ".vs/**", ".idea/**", "*.pdb", "*.ilk", "*.obj.tmp",
]


@dataclass
class FoundFile:
    path: Path
    kind: str          # pe|elf|macho|ar|text|?
    size: int

    @property
    def name(self) -> str:
        return self.path.name


def sniff(path: Path) -> Optional[str]:
    """Определяет формат по «магии», не доверяя расширению."""
    try:
        with open(path, "rb") as f:
            head = f.read(4096)
    except OSError:
        return None
    if len(head) < 16:
        return None
    if head[:4] == b"\x7fELF":
        return "elf"
    if head[:2] == b"MZ":
        if len(head) >= 0x40:
            off = int.from_bytes(head[0x3C:0x40], "little")
            if 0 <= off < len(head) - 4 and head[off:off + 4] == b"PE\0\0":
                return "pe"
            if off > 0:
                return "mz"
        return "mz"
    if head[:4] in (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf",
                    b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe"):
        return "macho"
    if head[:4] in (b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
        return "macho-fat"
    if head[:8] == b"!<arch>\n":
        return "ar"
    if head[:4] == b"\x00asm":
        return "wasm"
    if head[:2] == b"#!" or head[:5] == b"<?xml":
        return None
    return None


def _looks_like_text(path: Path, probe: int = 8192) -> bool:
    try:
        with open(path, "rb") as f:
            data = f.read(probe)
    except OSError:
        return False
    if not data:
        return False
    if b"\x00" in data:
        return False
    printable = sum(1 for b in data if 9 <= b <= 13 or 32 <= b <= 126 or b >= 0x80)
    return printable / len(data) > 0.92


def _skip_dir(rel: str, settings: Settings, out_resolved: Path) -> bool:
    name = rel.rsplit("/", 1)[-1]
    if name in (".git", ".hg", ".svn", "node_modules", "__pycache__", ".vs", ".idea"):
        return True
    if name.startswith(".cppdecomp"):
        return True
    return False


def iter_inputs(root: Path, settings: Settings, text_mode: bool = False) -> List[FoundFile]:
    """Рекурсивно собирает подходящие файлы, применяя include/exclude из настроек."""
    root = Path(root).expanduser()
    if not root.exists():
        raise FileNotFoundError("путь не найден: %s" % root)

    includes = list(settings.include or [])
    excludes = list(DEFAULT_EXCLUDES) + list(settings.exclude or [])
    out_resolved = settings.out_path().resolve()
    max_bytes = int(max(0.0, settings.max_file_mb) * 1024 * 1024)

    files: List[FoundFile] = []

    def consider(p: Path) -> None:
        try:
            st = p.stat()
        except OSError:
            return
        if st.st_size <= 0:
            return
        if max_bytes and st.st_size > max_bytes:
            util.detail("пропуск (слишком большой): %s (%s)", p, util.human_size(st.st_size))
            return
        kind = sniff(p)
        if text_mode:
            if kind in ("pe", "elf", "macho", "macho-fat", "ar", "wasm"):
                return
            if p.suffix.lower() not in TEXT_EXTS and not _looks_like_text(p):
                return
            kind = "text"
        else:
            if kind not in ("pe", "elf", "macho", "macho-fat", "ar", "wasm"):
                return
            if p.suffix.lower() == ".exe" and st.st_size < 512:
                return
        files.append(FoundFile(path=p, kind=kind, size=st.st_size))

    if root.is_file():
        consider(root)
        return files

    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        if _skip_dir(str(current), settings, out_resolved):
            dirnames[:] = []
            continue
        # не заходим в каталог результатов
        pruned = []
        for d in dirnames:
            try:
                if (current / d).resolve() == out_resolved:
                    continue
            except OSError:
                pass
            pruned.append(d)
        dirnames[:] = sorted(pruned)

        for fn in sorted(filenames):
            p = current / fn
            try:
                rel = str(p.relative_to(root)).replace("\\", "/")
            except ValueError:
                rel = p.name
            if includes and not util.matches_any(rel, includes):
                continue
            if excludes and util.matches_any(rel, excludes):
                continue
            if any(ch in fn for ch in "<>\"|?*"):
                continue
            consider(p)

    return files


def summarize(files: Sequence[FoundFile]) -> str:
    total = sum(f.size for f in files)
    return "%d файл(ов), %s" % (len(files), util.human_size(total))
