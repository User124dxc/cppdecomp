"""Реестр бэкендов-декомпиляторов и выбор подходящего."""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from .. import detect
from ..config import Settings
from ..detect import ToolSet
from .base import Backend
from .dumpbin import DumpbinBackend
from .ghidra import GhidraBackend
from .import_ import ImportBackend
from .objdump import ObjdumpBackend
from .retdec import RetdecBackend


class BackendUnavailable(RuntimeError):
    pass


class HybridBackend(Backend):
    """Автовыбор на уровне файла: PE отдаём dumpbin, остальное — objdump."""

    name = "auto"
    display = "auto (dumpbin для PE, objdump для остального)"

    def __init__(self, settings: Settings, tools: ToolSet,
                 pe_backend: Optional[Backend] = None,
                 other_backend: Optional[Backend] = None) -> None:
        super().__init__(settings, tools)
        self.pe_backend = pe_backend
        self.other_backend = other_backend

    def available(self):
        return True, ""

    def _pick(self, found) -> Backend:
        if found.kind in ("pe", "mz") and self.pe_backend is not None:
            return self.pe_backend
        if self.other_backend is not None:
            return self.other_backend
        if self.pe_backend is not None:
            return self.pe_backend
        raise BackendUnavailable("нет доступного дизассемблера для %s" % found.name)

    def prepare(self, files, workdir) -> None:
        groups = {}
        for f in files:
            backend = self._pick(f)
            groups.setdefault(id(backend), (backend, []))[1].append(f)
        for backend, group in groups.values():
            backend.prepare(group, workdir)

    def decompile(self, found, workdir):
        return self._pick(found).decompile(found, workdir)

    def cleanup(self) -> None:
        for backend in (self.pe_backend, self.other_backend):
            if backend is not None:
                backend.cleanup()


REGISTRY: Dict[str, type] = {
    "import": ImportBackend,
    "ghidra": GhidraBackend,
    "retdec": RetdecBackend,
    "objdump": ObjdumpBackend,
    "dumpbin": DumpbinBackend,
}

ALIASES = {
    "auto": "auto",
    "dumps": "import",
    "dump": "import",
    "source": "import",
    "src": "import",
    "code": "import",
    "text": "import",
    "msvc": "dumpbin",
    "disasm": "objdump",
    "llvm": "objdump",
    "ghidra-headless": "ghidra",
}

ORDER = ["ghidra", "retdec", "objdump", "dumpbin"]
TEXT_BACKENDS = {"import"}


def resolve(name: str, settings: Settings, tools: Optional[ToolSet] = None,
            text_mode: bool = False) -> Backend:
    tools = tools or detect.detect_tools()
    key = (name or "auto").strip().lower()
    key = ALIASES.get(key, key)

    if key == "auto":
        if text_mode:
            key = "import"
        elif tools.ghidra_headless:
            key = "ghidra"
        elif tools.retdec:
            key = "retdec"
        elif tools.objdump and tools.dumpbin:
            return HybridBackend(settings, tools,
                                 pe_backend=DumpbinBackend(settings, tools),
                                 other_backend=ObjdumpBackend(settings, tools))
        elif tools.objdump:
            key = "objdump"
        elif tools.dumpbin:
            key = "dumpbin"
        else:
            raise BackendUnavailable(
                "не найден ни один декомпилятор/дизассемблер.\n"
                "  Варианты:\n"
                "   * Ghidra (лучший псевдокод C): https://ghidra-sre.org, задать GHIDRA_HOME\n"
                "   * RetDec: https://github.com/avast/retdec/releases\n"
                "   * binutils/LLVM objdump: winget install LLVM.LLVM\n"
                "   * Visual Studio Build Tools (dumpbin) — уже есть, если вы это читаете,\n"
                "     но dumpbin ищется по PATH или в стандартных каталогах MSVC.\n"
                "  Либо работайте с готовыми дампами: --backend import")

    if key not in REGISTRY:
        raise BackendUnavailable(
            "неизвестный бэкенд %r. Доступны: %s" %
            (name, ", ".join(sorted(list(REGISTRY) + ["auto"]))))

    backend = REGISTRY[key](settings, tools)
    ok, reason = backend.available()
    if not ok:
        raise BackendUnavailable("%s недоступен: %s" % (key, reason))
    return backend


def status_table(tools: Optional[ToolSet] = None) -> List[Tuple[str, str, str]]:
    """[(имя, доступен/нет, пояснение)] — для команды doctor."""
    tools = tools or detect.detect_tools()
    rows: List[Tuple[str, str, str]] = []
    for key in ORDER:
        cls = REGISTRY[key]
        backend = cls(Settings(), tools)
        ok, reason = backend.available()
        rows.append((key, "да" if ok else "нет", reason))
    rows.append(("import", "да", "работает всегда (текстовые дампы кода)"))
    return rows
