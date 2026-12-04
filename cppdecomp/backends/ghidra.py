"""Бэкенд `ghidra`: Ghidra headless + собственный Java-скрипт декомпиляции.

Один запуск JVM обрабатывает пачку файлов (это в разы быстрее, чем по файлу),
результат каждого файла — отдельный JSON в workdir/ghidra_out.
"""

from __future__ import annotations

import json
import os
import shutil
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from .. import detect, util
from ..binaries import FoundFile
from ..models import FunctionUnit
from .base import Backend

SCRIPT_NAME = "DecompileAll.java"
SCRIPT_DIR = Path(__file__).resolve().parent.parent / "ghidra_scripts"
BATCH_SIZE = 6


def _norm(path: str) -> str:
    try:
        return os.path.normcase(os.path.abspath(path))
    except (OSError, ValueError):
        return path


class GhidraBackend(Backend):
    name = "ghidra"
    display = "Ghidra (headless, Java-скрипт)"

    def __init__(self, settings, tools=None):
        super().__init__(settings, tools)
        self._headless: Optional[Path] = self.tools.ghidra_headless or detect.ghidra_headless()
        self._root = self.tools.ghidra or detect.find_ghidra()
        self._by_path: Dict[str, dict] = {}
        self._by_basename: Dict[str, dict] = {}
        self._errors: Dict[str, str] = {}
        self._prepared = False
        self._temp_proj: Optional[Path] = None

    def cleanup(self) -> None:
        if self._temp_proj is not None:
            shutil.rmtree(self._temp_proj, ignore_errors=True)
            self._temp_proj = None

    # ------------------------------------------------------------------ #
    def available(self):
        if not self._headless:
            return False, ("Ghidra не найдена. Скачайте https://ghidra-sre.org, "
                           "распакуйте и задайте GHIDRA_HOME (или положите в C:\\ghidra).")
        if not (SCRIPT_DIR / SCRIPT_NAME).is_file():
            return False, "не найден скрипт %s" % (SCRIPT_DIR / SCRIPT_NAME)
        ver = detect.ghidra_version(self._root)
        return True, "%s%s" % (self._headless, (" (версия %s)" % ver) if ver else "")

    # ------------------------------------------------------------------ #
    def prepare(self, files: Sequence[FoundFile], workdir: Path) -> None:
        if self._prepared or not self._headless:
            return
        self._prepared = True
        # Ghidra меняет рабочий каталог при запуске, поэтому все пути — абсолютные
        workdir = Path(workdir).resolve()
        outdir = util.ensure_dir(workdir / "ghidra_out")
        proj_root = workdir
        # Ghidra запрещает элементы пути, начинающиеся с точки, — при таком
        # раскладе уводим проект во временный каталог
        if any(part.startswith(".") for part in workdir.parts):
            proj_root = Path(tempfile.mkdtemp(prefix="cppdecomp-ghidra-"))
            self._temp_proj = proj_root
            util.detail("ghidra: проект вынесен в %s", proj_root)
        projdir = util.ensure_dir(proj_root / "ghidra_proj")

        pending = list(files)
        for start in range(0, len(pending), BATCH_SIZE):
            batch = pending[start:start + BATCH_SIZE]
            self._run(batch, outdir, projdir, timeout=max(900.0, 300.0 * len(batch)))

        # то, что не получилось пачкой, пробуем по одному
        rest = [f for f in pending if _norm(str(f.path)) not in self._by_path]
        for f in rest:
            self._run([f], outdir, projdir, timeout=900.0)

        missing = [f for f in pending if _norm(str(f.path)) not in self._by_path]
        for f in missing:
            util.warn("Ghidra не вернула данные для %s: %s", f.name,
                      self._errors.get(_norm(str(f.path)), "нет JSON-файла"))

    # ------------------------------------------------------------------ #
    def _run(self, batch: Sequence[FoundFile], outdir: Path, projdir: Path,
             timeout: float) -> None:
        if not self._headless:
            return
        project_name = "cppdecomp_%d" % (abs(hash(tuple(str(f.path) for f in batch))) % 100000)

        cmd: List[str] = [
            str(self._headless),
            str(projdir),
            project_name,
            "-import",
        ] + [str(Path(f.path).resolve()) for f in batch] + [
            "-scriptPath", str(SCRIPT_DIR.resolve()),
            "-postScript", SCRIPT_NAME, str(outdir), "90",
            str(self.settings.max_functions or 0),
            "-analysisTimeoutPerFile", "1800",
            "-deleteProject",
        ]

        util.detail("ghidra: %s", " ".join(cmd[:6]) + " ...")
        res = util.run(cmd, timeout=timeout)
        self._collect(outdir)

        if not res.ok:
            lines = [ln for ln in res.text.strip().splitlines() if ln.strip()]
            errors = [ln for ln in lines if "ERROR" in ln or "error" in ln.lower()]
            tail = "\n".join((errors or lines)[-8:])[:800]
            # полный лог — рядом с результатами, чтобы можно было разобраться
            try:
                log_name = "headless_error_%s.log" % Path(batch[0].path).stem
                (outdir / log_name).write_text(res.text[:200000], encoding="utf-8",
                                               errors="replace")
            except OSError:
                pass
            for f in batch:
                key = _norm(str(f.path))
                if key not in self._by_path:
                    self._errors.setdefault(key, "ghidra завершилась с ошибкой (код %s): %s"
                                            % (res.code, tail or res.error))
        util.detail("ghidra: пачка из %d файл(ов) за %.1f с", len(batch), res.seconds)

    def _collect(self, outdir: Path) -> None:
        for jf in sorted(outdir.glob("*.json")):
            data = util.read_json(jf)
            if not isinstance(data, dict) or "functions" not in data:
                continue
            exec_path = data.get("executablePath") or ""
            if exec_path:
                self._by_path[_norm(exec_path)] = data
            base = Path(exec_path).name if exec_path else data.get("program", "")
            if base:
                self._by_basename[base] = data

    # ------------------------------------------------------------------ #
    def decompile(self, found: FoundFile, workdir: Path) -> List[FunctionUnit]:
        if not self._headless:
            raise RuntimeError("Ghidra недоступна")
        key = _norm(str(found.path))
        data = self._by_path.get(key) or self._by_basename.get(found.path.name)
        if data is None:
            raise RuntimeError(self._errors.get(key, "Ghidra не вернула результат"))

        units: List[FunctionUnit] = []
        skipped = 0
        for fn in data.get("functions", []):
            body = fn.get("decompiled")
            if not body or not str(body).strip():
                skipped += 1
                continue
            units.append(FunctionUnit(
                name=str(fn.get("name") or "FUN_unknown"),
                signature=str(fn.get("signature") or ""),
                body=str(body),
                language="c",
                entry=str(fn.get("entry") or ""),
                origin=str(found.path),
                index=len(units),
                meta={
                    "calls": fn.get("calls") or [],
                    "isThunk": bool(fn.get("isThunk")),
                    "bodySize": fn.get("bodySize"),
                    "callingConvention": fn.get("callingConvention") or "",
                    "decompiler": "ghidra",
                },
            ))

        if not units:
            raise RuntimeError("Ghidra декомпилировала 0 функций (пропущено %d)" % skipped)
        return units
