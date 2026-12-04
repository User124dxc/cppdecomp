"""Сборка исходников результата: дерево проекта (src/include), CMake, README, отчёт.

На выходе для каждого модуля получается настоящий каталог исходников:

    <out>/<модуль>/
        README.md
        CMakeLists.txt
        build.bat / build.sh
        include/recovered_types.h
        include/<модуль>.h
        include/unresolved.h
        src/<группа>.cpp
        src/main.cpp            (если точка входа восстановлена)
        original_pseudo.c
        symbols.csv
"""

from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Dict, Iterable, List, Sequence, Tuple

from . import util
from .config import VERSION, Settings
from .models import BinaryResult, FunctionUnit, RunReport
from .split import mask_code

INCLUDE_RE = re.compile(r"^\s*#\s*include\s*[<\"].*[>\"]\s*$")

STUB_TYPES = """#pragma once
// ---------------------------------------------------------------------------
// Заглушки типов, которыми пользуются декомпиляторы (Ghidra/RetDec/IDA).
// Нужны, чтобы восстановленный код разбирался компилятором.
// Файл сгенерирован cppdecomp — правьте под свой проект.
// ---------------------------------------------------------------------------
#include <cstdint>
#include <cstddef>

using undefined  = uint8_t;
using undefined1 = uint8_t;
using undefined2 = uint16_t;
using undefined3 = uint32_t;
using undefined4 = uint32_t;
using undefined5 = uint64_t;
using undefined6 = uint64_t;
using undefined7 = uint64_t;
using undefined8 = uint64_t;

using uint   = unsigned int;
using ushort = unsigned short;
using ulong  = unsigned long;
using byte   = uint8_t;
using word   = uint16_t;
using dword  = uint32_t;
using qword  = uint64_t;
using code   = void;
using longlong = long long;
using ulonglong = unsigned long long;
using uint4 = uint32_t;

#ifndef NULL
#define NULL 0
#endif
"""

#: имена, которые не надо объявлять как внешние
STD_NAMES = {
    "printf", "fprintf", "sprintf", "snprintf", "vprintf", "vsnprintf", "puts", "putchar",
    "fopen", "fclose", "fread", "fwrite", "fgets", "fputs", "fflush", "feof", "fseek", "ftell",
    "scanf", "sscanf", "malloc", "calloc", "realloc", "free", "memcpy", "memmove", "memset",
    "memcmp", "strlen", "strcmp", "strncmp", "strcpy", "strncpy", "strcat", "strchr", "strrchr",
    "strstr", "strtol", "strtoul", "atoi", "atol", "atof", "exit", "abort", "qsort", "abs",
    "labs", "rand", "srand", "time", "clock", "sin", "cos", "sqrt", "pow", "floor", "ceil",
    "fabs", "static_cast", "reinterpret_cast", "const_cast", "dynamic_cast", "sizeof",
    "alignof", "decltype", "new", "delete", "throw", "catch", "operator", "defined",
    "if", "for", "while", "switch", "return", "do", "else", "case", "default", "goto",
    "std", "string", "vector", "map", "pair", "make_pair", "move", "forward",
    "min", "max", "swap", "begin", "end", "size", "empty", "push_back", "insert", "erase",
    "assert", "main", "argc", "argv", "envp", "true", "false", "nullptr",
}

_GROUP_EXTRA = {"main": "main", "wmain": "main", "winmain": "main", "dllmain": "main",
                "entry": "main", "start": "main"}


def _ident(name: str) -> str:
    ident = re.sub(r"\W", "_", name or "module")
    if not ident or ident[0].isdigit():
        ident = "m_" + ident
    return ident


def _banner(lines: Sequence[str], width: int = 75) -> str:
    body = "\n".join(("// " + ln) if ln else "//" for ln in lines)
    return "// " + "=" * width + "\n" + body + "\n// " + "=" * width


def _module_dir_name(result: BinaryResult, used: Dict[str, int]) -> str:
    stem = util.safe_name(Path(result.path).stem or "module")
    key = stem.lower()
    if key in used:
        used[key] += 1
        stem = "%s_%d" % (stem, used[key])
    else:
        used[key] = 1
    return stem


# --------------------------------------------------------------------------- #
#  Группировка функций по файлам
# --------------------------------------------------------------------------- #
def group_units(units: Sequence[FunctionUnit], limit: int = 10) -> Dict[str, List[FunctionUnit]]:
    """Раскладывает функции по файлам: main отдельно, остальные по префиксу имени."""
    groups: Dict[str, List[FunctionUnit]] = {}
    for unit in units:
        name = unit.display_name
        low = name.lower()
        if low in _GROUP_EXTRA:
            key = "main"
        elif "_" in name:
            prefix = name.split("_", 1)[0]
            key = prefix if len(prefix) >= 3 and prefix.isidentifier() else "recovered"
        else:
            key = "recovered"
        groups.setdefault(key, []).append(unit)

    if len(groups) > limit:
        ordered = sorted(groups.items(), key=lambda kv: -len(kv[1]))
        head = dict(ordered[: limit - 1])
        misc: List[FunctionUnit] = []
        for _, items in ordered[limit - 1:]:
            misc.extend(items)
        misc.extend(head.pop("recovered", []))
        head["misc"] = misc
        groups = head
    return dict(sorted(groups.items(), key=lambda kv: (kv[0] != "main", kv[0])))


# --------------------------------------------------------------------------- #
#  Неразрешённые внешние символы
# --------------------------------------------------------------------------- #
_CALL_RE = re.compile(r"([A-Za-z_]\w*)\s*\(")


def find_externals(units: Iterable[FunctionUnit], limit: int = 300) -> List[str]:
    """Имена, которые вызываются, но не определены в восстановленном модуле."""
    defined = set()
    for unit in units:
        defined.add(unit.display_name)
        defined.add(unit.name)

    found: List[str] = []
    seen = set()
    for unit in units:
        body = unit.effective_body or ""
        masked = mask_code(body)
        for match in _CALL_RE.finditer(masked):
            name = match.group(1)
            if name in seen or name in defined or name in STD_NAMES:
                continue
            if len(name) < 2:
                continue
            before = masked[max(0, match.start() - 2):match.start()]
            if "::" in before or "." in before or "->" in before:
                continue
            seen.add(name)
            found.append(name)
            if len(found) >= limit:
                return found
    return found


def _unresolved_header(names: Sequence[str], comment_lang: str) -> str:
    lines = [
        "#pragma once",
        "// ---------------------------------------------------------------------------",
        "// Символы, которые вызываются в восстановленном коде, но не были восстановлены.",
        "// Это шаблонные заглушки: компилятор примет вызов с любыми аргументами,",
        "// функция вернёт 0. Нужны только чтобы проект собирался; поведение — заглушка.",
        "// Найдено: %d. Убирайте по мере восстановления реальных функций." % len(names),
        "// ---------------------------------------------------------------------------",
        "#include <cstdint>",
        "",
    ]
    for name in names:
        lines.append("template <typename... Args>")
        lines.append("inline std::intptr_t %s(Args...) { return 0; }" % name)
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


# --------------------------------------------------------------------------- #
#  Модуль целиком
# --------------------------------------------------------------------------- #
def hoist_includes(units: Iterable[FunctionUnit]) -> List[str]:
    """Убирает #include из тел функций и возвращает уникальный список."""
    includes: List[str] = []
    for unit in units:
        if not unit.refined_body:
            continue
        keep: List[str] = []
        for line in unit.refined_body.splitlines():
            if INCLUDE_RE.match(line):
                line = line.strip()
                if line not in includes:
                    includes.append(line)
            else:
                keep.append(line)
        unit.refined_body = "\n".join(keep).strip()
    includes.sort(key=lambda s: (0 if "cstdint" in s else 1, s))
    return includes


def _unit_block(unit: FunctionUnit, index: int) -> str:
    head = [
        "[%d] %s -> %s" % (index, unit.name, unit.display_name),
        "Сводка: %s" % (unit.summary or "—"),
        "Статус: %s | уверенность %.2f | источник: %s | время %.2fs" % (
            unit.status, unit.confidence, unit.meta.get("decompiler", "?"), unit.seconds),
    ]
    if unit.tags:
        head.append("Теги: %s" % ", ".join(unit.tags))
    if unit.error:
        head.append("Ошибка ИИ: %s" % unit.error.replace("\n", " ")[:300])

    body = unit.effective_body.rstrip()
    if unit.language == "asm" and "{" not in body:
        body = ("// TODO: восстановить C++ по ассемблеру (см. original_pseudo.asm)\n"
                "void %s(void)\n{\n    // TODO: тело функции\n}\n") % unit.display_name
    return _banner(head) + "\n" + body + "\n"


def _declarations(units: Sequence[FunctionUnit]) -> str:
    chunks: List[str] = []
    for unit in units:
        sig = (unit.new_signature or unit.signature or "").strip().rstrip(";")
        if "(" not in sig:
            # либо имя без сигнатуры, либо ассемблер без восстановления
            sig = "void %s(void)" % unit.display_name
        if unit.summary:
            chunks.append("// %s" % unit.summary.replace("\n", " ")[:180])
        chunks.append("%s;" % sig)
        chunks.append("")
    return "\n".join(chunks).rstrip()


def _module_header(module: str, units: Sequence[FunctionUnit],
                   externals: Sequence[str], comment_lang: str) -> str:
    ident = _ident(module)
    parts = [
        "#pragma once",
        "// %s.h — объявления восстановленных функций (cppdecomp)" % ident,
        '#include "recovered_types.h"',
        '#include "unresolved.h"',
        "",
        _declarations(units),
    ]
    return "\n".join(parts).rstrip() + "\n"


def _cmake(module: str) -> str:
    ident = _ident(module)
    return """cmake_minimum_required(VERSION 3.16)
project({ident}_recovered LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

if (MSVC)
  add_compile_options(/utf-8 /EHsc /W3)
else()
  add_compile_options(-Wno-unused-variable -Wno-unused-parameter)
endif()

file(GLOB RECOVERED_SOURCES CONFIGURE_DEPENDS "${{CMAKE_CURRENT_SOURCE_DIR}}/src/*.cpp")

if (EXISTS "${{CMAKE_CURRENT_SOURCE_DIR}}/src/main.cpp")
  add_executable({ident}_recovered ${{RECOVERED_SOURCES}})
else()
  add_library({ident}_recovered STATIC ${{RECOVERED_SOURCES}})
endif()

target_include_directories({ident}_recovered PRIVATE "${{CMAKE_CURRENT_SOURCE_DIR}}/include")
""".format(ident=ident)


BUILD_BAT = """@echo off
rem Сборка восстановленного проекта. Нужен CMake (+ компилятор MSVC/MinGW).
setlocal
where cmake >nul 2>&1
if errorlevel 1 (
  echo [!] CMake не найден: https://cmake.org/download/
  exit /b 1
)
cmake -S "%~dp0." -B "%~dp0build" -DCMAKE_BUILD_TYPE=Release
if errorlevel 1 exit /b 1
cmake --build "%~dp0build" --config Release
if errorlevel 1 exit /b 1
echo [+] готово: build\\
"""

BUILD_SH = """#!/usr/bin/env sh
# Сборка восстановленного проекта (нужен cmake + компилятор C++).
set -e
cd "$(dirname "$0")"
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
echo "[+] готово: build/"
"""


def _module_readme(module: str, result: BinaryResult, settings: Settings,
                   groups: Dict[str, List[FunctionUnit]], externals: Sequence[str],
                   model_label: str) -> str:
    ident = _ident(module)
    total = len(result.units)
    ai = result.ai_done
    lines = [
        "# Восстановленные исходники: `%s`" % Path(result.path).name,
        "",
        "Модуль получен автоматической декомпиляцией с помощью **cppdecomp %s**." % VERSION,
        "",
        "| Параметр | Значение |",
        "|---|---|",
        "| Исходный бинарник | `%s` |" % result.path,
        "| Формат | %s |" % (result.kind or "?"),
        "| Бэкенд | %s |" % result.backend,
        "| Модель | %s |" % model_label,
        "| Функций | %d (ИИ: %d, эвристика: %d, ошибок: %d) |" % (
            total, ai, result.fallback_done, result.failed),
        "| Синтаксис | %s |" % (result.syntax or "не проверялся"),
        "",
        "## Структура",
        "",
        "```",
        "%s/" % module,
        "  include/",
        "    recovered_types.h   — typedefs декомпилятора (undefined4, uint, ...)",
        "    %s.h%s— объявления восстановленных функций" % (ident, " " * max(1, 16 - len(ident))),
        "    unresolved.h        — заглушки символов, которые не удалось восстановить",
        "  src/",
    ]
    for group, items in groups.items():
        lines.append("    %s.cpp%s— %d функц." % (group, " " * max(1, 18 - len(group)), len(items)))
    lines += [
        "  original_pseudo.*     — сырой вывод декомпилятора (для сверки)",
        "  symbols.csv           — таблица переименований",
        "  CMakeLists.txt        — сборка проекта",
        "  build.bat / build.sh  — сборка одной командой",
        "```",
        "",
        "## Сборка",
        "",
        "```bat",
        "build.bat            :: Windows",
        "```",
        "",
        "```sh",
        "./build.sh           # Linux / macOS / MSYS",
        "```",
        "",
        "Или вручную:",
        "",
        "```sh",
        "cmake -S . -B build -DCMAKE_BUILD_TYPE=Release",
        "cmake --build build -j",
        "```",
        "",
        "## Что важно понимать",
        "",
        "1. Это **реконструкция**, а не оригинальные исходники. Имена, типы и структуры",
        "   восстановлены приблизительно; логика эквивалентна лишь настолько, насколько",
        "   её удалось понять декомпилятору и модели.",
        "2. Символы из `unresolved.h` — заглушки, возвращающие 0. Именно они отвечают за",
        "   отличие поведения собранной программы от оригинала. Начните с них.",
        "3. Пометки `// TODO` в коде отмечают места, где модель не была уверена.",
        "4. Уверенность каждой функции указана в баннере и в `symbols.csv`.",
        "",
    ]
    if result.overview:
        lines += ["## Анализ модуля", "", result.overview.strip(), ""]
    if externals:
        lines += ["## Невосстановленные символы (%d)" % len(externals), "",
                  ", ".join("`%s`" % n for n in externals[:60]), ""]
    return "\n".join(lines)


def refresh_module_readme(folder: Path, result: BinaryResult, settings: Settings,
                          model_label: str) -> None:
    """Перезаписывает README модуля — например, после проверки синтаксиса."""
    units = list(result.units)
    groups = group_units(units)
    externals = find_externals(units)
    util.write_text(Path(folder) / "README.md",
                    _module_readme(Path(folder).name, result, settings, groups, externals,
                                   model_label))


def write_module(result: BinaryResult, settings: Settings, out_root: Path,
                 used_names: Dict[str, int], model_label: str,
                 comment_lang: str) -> Dict[str, str]:
    """Пишет каталог с исходниками по одному модулю. Возвращает пути."""
    module = _module_dir_name(result, used_names)
    folder = util.ensure_dir(out_root / module)
    src_dir = util.ensure_dir(folder / "src")
    inc_dir = util.ensure_dir(folder / "include")
    paths: Dict[str, str] = {"dir": str(folder)}

    units = list(result.units)
    includes = hoist_includes(units)
    groups = group_units(units)
    externals = find_externals(units)
    ident = _ident(module)

    # --- include/ --- #
    util.write_text(inc_dir / "recovered_types.h", STUB_TYPES)
    util.write_text(inc_dir / "unresolved.h", _unresolved_header(externals, comment_lang))
    util.write_text(inc_dir / ("%s.h" % ident), _module_header(module, units, externals,
                                                              comment_lang))
    paths["header"] = str(inc_dir / ("%s.h" % ident))

    # --- src/ --- #
    cpp_files: List[str] = []
    for group, items in groups.items():
        parts = [
            "// %s.cpp — восстановленные функции модуля %s" % (group, Path(result.path).name),
            "// Сгенерировано cppdecomp %s, модель: %s" % (VERSION, model_label),
            "// ВНИМАНИЕ: код получен автоматически, требуется ревью человека.",
            "",
            '#include "%s.h"' % ident,
        ]
        if includes:
            parts.append("")
            parts.extend(includes)
        parts.append("")
        for unit in items:
            parts.append(_unit_block(unit, unit.index))
        target = src_dir / ("%s.cpp" % group)
        util.write_text(target, "\n".join(parts).rstrip() + "\n")
        cpp_files.append(str(target))
        if group == "main":
            paths["main"] = str(target)
    paths["cpp"] = cpp_files[0] if cpp_files else ""
    paths["cpp_files"] = cpp_files  # type: ignore[assignment]

    # --- сборка --- #
    util.write_text(folder / "CMakeLists.txt", _cmake(module))
    util.write_text(folder / "build.bat", BUILD_BAT)
    util.write_text(folder / "build.sh", BUILD_SH)
    paths["cmake"] = str(folder / "CMakeLists.txt")

    # --- исходный псевдокод и таблица символов --- #
    if settings.keep_original:
        has_asm = bool(units) and all(u.language == "asm" for u in units)
        raw_ext = ".asm" if has_asm else ".c"
        raw_parts = [_banner(["Оригинальный вывод декомпилятора (без правок ИИ)"])]
        for unit in units:
            raw_parts.append(_banner(["[%d] %s | %s | %s" % (
                unit.index, unit.name, unit.entry, unit.status)]))
            raw_parts.append(unit.body.rstrip())
        util.write_text(folder / ("original_pseudo" + raw_ext), "\n\n".join(raw_parts) + "\n")
        paths["original"] = str(folder / ("original_pseudo" + raw_ext))

    csv_path = folder / "symbols.csv"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["index", "original_name", "restored_name", "signature", "entry",
                         "status", "confidence", "seconds", "summary"])
        for unit in units:
            writer.writerow([unit.index, unit.name, unit.display_name,
                             unit.effective_signature, unit.entry, unit.status,
                             "%.2f" % unit.confidence, "%.2f" % unit.seconds,
                             (unit.summary or "").replace("\n", " ")])
    paths["symbols"] = str(csv_path)

    # --- README модуля --- #
    util.write_text(folder / "README.md",
                    _module_readme(module, result, settings, groups, externals, model_label))
    paths["readme"] = str(folder / "README.md")

    # --- убираем файлы предыдущих версий, чтобы не путали --- #
    for legacy in ("restored.cpp", "restored.h"):
        legacy_path = folder / legacy
        if legacy_path.is_file():
            try:
                legacy_path.unlink()
            except OSError:
                pass

    if result.overview:
        util.write_text(folder / "overview.md",
                        "# Модуль `%s`\n\n%s\n" % (module, result.overview.strip()))
        paths["overview"] = str(folder / "overview.md")

    return paths


# --------------------------------------------------------------------------- #
#  Манифест и общий отчёт
# --------------------------------------------------------------------------- #
def write_manifest(report: RunReport, settings: Settings, out_root: Path,
                   extra: Dict[str, object] = None) -> Path:
    from .config import settings_snapshot

    data = report.to_dict()
    data["settings"] = settings_snapshot(settings)
    if extra:
        data["run"] = extra
    path = out_root / "manifest.json"
    util.write_json(path, data)
    return path


def write_report(report: RunReport, settings: Settings, out_root: Path,
                 module_dirs: Dict[str, str], extra: Dict[str, object] = None) -> Path:
    lines: List[str] = []
    add = lines.append

    add("# Отчёт AI-декомпиляции")
    add("")
    add("| Параметр | Значение |")
    add("|---|---|")
    add("| Цель | `%s` |" % report.target)
    add("| Бэкенд декомпиляции | `%s` |" % report.backend)
    mode = "локальная модель" if report.ai_mode == "ai" else "эвристика (без ИИ)"
    add("| Режим | %s |" % mode)
    if report.ai_mode == "ai":
        add("| Модель | `%s` |" % (report.ai_model or "?"))
        add("| API | `%s` @ `%s` |" % (report.ai_api or "?", report.ai_url or "?"))
    add("| Язык комментариев | `%s` |" % report.comment_lang)
    add("| Начало | %s |" % report.started_at)
    add("| Длительность | %s |" % util.human_time(report.seconds))
    add("")
    add("## Сводка")
    add("")
    add("| Показатель | Значение |")
    add("|---|---|")
    add("| Файлов обработано | %d |" % len(report.binaries))
    add("| Функций всего | %d |" % report.total_units)
    add("| Восстановлено ИИ | %d |" % report.total_ai)
    add("| Восстановлено эвристикой | %d |" % report.total_fallback)
    add("| Ошибок | %d |" % report.total_failed)
    add("")

    if report.binaries:
        add("## Исходники по модулям")
        add("")
        add("| Модуль | Формат | Функций | ИИ | Эвристика | Ошибок | Синтаксис | Исходники |")
        add("|---|---|---|---|---|---|---|---|")
        for b in report.binaries:
            folder = module_dirs.get(b.path, "")
            rel = Path(folder).name if folder else "—"
            src = "`%s/src/`" % rel if rel != "—" else "—"
            add("| `%s` | %s | %d | %d | %d | %d | %s | %s |" % (
                Path(b.path).name, b.kind or "?", len(b.units), b.ai_done,
                b.fallback_done, b.failed, b.syntax or "—", src))
        add("")

    syntax_issues = [(b, b.syntax_log) for b in report.binaries if b.syntax_log]
    if syntax_issues:
        add("## Синтаксические ошибки (`--verify`)")
        add("")
        add("Проверка `cl /Zs` или `-fsyntax-only`: код не обязан компилироваться "
            "(нет реальных типов и внешних функций), но грубые ошибки видны.")
        add("")
        for b, log in syntax_issues:
            add("<details><summary><code>%s</code></summary>" % Path(b.path).name)
            add("")
            add("```text")
            add(log)
            add("```")
            add("")
            add("</details>")
            add("")

    if report.warnings:
        add("## Предупреждения")
        add("")
        for w in report.warnings:
            add("- %s" % w)
        add("")

    symbols = [(b, u) for b in report.binaries for u in b.units]
    if symbols:
        add("## Восстановленные символы")
        add("")
        add("| Исходный модуль | Было | Стало | Уверенность | Статус | Описание |")
        add("|---|---|---|---|---|---|")
        limit = 500
        for b, u in symbols[:limit]:
            summary = (u.summary or "").replace("|", "\\|").replace("\n", " ")
            add("| `%s` | `%s` | `%s` | %.2f | %s | %s |" % (
                Path(b.path).name, u.name, u.display_name, u.confidence, u.status,
                summary[:150]))
        if len(symbols) > limit:
            add("")
            add("_Показаны первые %d из %d функций; полный список — в `manifest.json` "
                "и `symbols.csv` по каждому модулю._" % (limit, len(symbols)))
        add("")

    imported = [(b, i) for b in report.binaries for i in b.imports]
    if imported:
        add("## Импортируемые API (контекст для человека)")
        add("")
        for b, imp in imported:
            funcs = imp.get("functions") or []
            add("- **%s** (`%s`): %s" % (Path(b.path).name, imp.get("dll", "?"),
                                         ", ".join(str(f) for f in funcs[:40])
                                         + (" …" if len(funcs) > 40 else "")))
        add("")

    if report.ai_mode == "ai":
        add("## Как это делалось")
        add("")
        add("1. Декомпилятор (`%s`) выдал псевдокод функций." % report.backend)
        add("2. Каждая функция ушла в локальную модель `%s` с промптом на восстановление "
            "имён, типов, структур и комментариев." % (report.ai_model or "?"))
        add("3. Ответы распарсены, проверены на баланс скобок, разложены по файлам "
            "`src/<группа>.cpp` с общим заголовком.")
        add("4. Отдельным запросом собрана сводка по модулю и заголовочный файл.")
        add("5. Невосстановленные вызовы вынесены в `include/unresolved.h` как заглушки, "
            "чтобы проект собирался.")
        add("")

    add("## Как читать результат")
    add("")
    add("- Каждый каталог модуля — это готовый проект исходников: `include/` + `src/` + "
        "`CMakeLists.txt` + `build.bat`.")
    add("- `src/main.cpp` появляется, если в бинарнике восстановлена точка входа; тогда "
        "CMake соберёт исполняемый файл, иначе статическую библиотеку.")
    add("- `include/unresolved.h` — заглушки вызовов, которые не удалось восстановить "
        "(возвращают 0). Это главный источник отличий от оригинала.")
    add("- `original_pseudo.*` — сырой вывод декомпилятора для сверки.")
    add("- `symbols.csv` — таблица переименований (удобно для Excel).")
    add("- `manifest.json` — машиночитаемый отчёт: все функции, метаданные, настройки.")
    add("")
    add("_Восстановление C++ из бинарника принципиально неполно: результат — карта для "
        "ручного анализа, а не оригинальный исходный код._")
    add("")
    add("---")
    add("Сгенерировано cppdecomp %s" % VERSION)

    path = out_root / "report.md"
    util.write_text(path, "\n".join(lines))
    return path
