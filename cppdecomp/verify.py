"""Необязательная проверка синтаксиса восстановленных исходников компилятором.

Полная сборка заведомо невозможна (нет реальных типов и внешних функций),
но синтаксические ошибки и забытые точки с запятой ловятся хорошо.
"""

from __future__ import annotations

from pathlib import Path
from typing import Sequence, Tuple

from . import detect, util

MAX_LOG = 3000
MAX_FILES = 24


def _compile_one(exe: str, name: str, cpp: Path, include_dir: Path,
                 env, timeout: float) -> util.RunResult:
    if name == "cl":
        args = [exe, "/nologo", "/Zs", "/std:c++17", "/EHsc", "/utf-8",
                "/I", str(include_dir), str(cpp)]
    else:
        args = [exe, "-fsyntax-only", "-std=c++17", "-I", str(include_dir), str(cpp)]
    return util.run(args, timeout=timeout, env=env)


def check_syntax(cpp_paths: Sequence[Path], include_dir: Path,
                 timeout: float = 180.0) -> Tuple[str, str]:
    """Возвращает (статус, лог). Статус: ok | ошибки | нет компилятора."""
    files = [Path(p) for p in cpp_paths if Path(p).is_file()][:MAX_FILES]
    if not files:
        return "нет файлов", ""

    compiler = detect.find_compiler()
    if not compiler:
        return "нет компилятора", ""
    name, exe, env = compiler

    logs = []
    failed = 0
    for cpp in files:
        res = _compile_one(exe, name, cpp, include_dir, env, timeout)
        if res.ok:
            continue
        failed += 1
        text = res.text
        errors = [ln.strip() for ln in text.splitlines()
                  if " error" in ln.lower() or ln.lower().startswith("error")]
        logs.append("=== %s ===\n%s" % (cpp.name, "\n".join(errors[:8]) if errors else text))

    if not failed:
        return "ok", ""
    return "ошибки", ("файлов с ошибками: %d из %d\n\n" % (failed, len(files))
                      + "\n\n".join(logs))[:MAX_LOG]
