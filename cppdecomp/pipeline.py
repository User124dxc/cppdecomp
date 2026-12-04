"""Конвейер: входные файлы -> декомпиляция -> локальный ИИ -> файлы и отчёт."""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from . import assemble, backends, binaries, detect, pe, util
from .ai.cache import Cache
from .ai.client import AIError, LocalAIClient
from .ai.refiner import ModuleContext, Refiner
from .config import VERSION, Settings, settings_snapshot
from .models import BinaryResult, FunctionUnit, RunReport


class PipelineError(RuntimeError):
    """Фатальная ошибка конвейера (нет входных файлов, нет бэкенда и т.п.)."""


@dataclass
class Outcome:
    report: RunReport
    out_dir: Path
    module_dirs: Dict[str, str] = field(default_factory=dict)
    exit_code: int = 0
    report_path: Optional[Path] = None


# --------------------------------------------------------------------------- #
#  Прогресс
# --------------------------------------------------------------------------- #
def make_progress(total: int, title: str = "") -> Callable[[int, int, FunctionUnit], None]:
    tty = sys.stdout.isatty()
    verbose = util.verbosity()
    state = {"last": 0}

    def callback(done: int, total_: int, unit: FunctionUnit) -> None:
        if total_ <= 0:
            return
        if verbose >= 2:
            util.info("  [%*d/%d] %-28s -> %-28s %-9s %.1fs",
                      len(str(total_)), done, total_, unit.name[:28],
                      unit.display_name[:28], unit.status, unit.seconds)
            return
        if tty:
            line = "  [%d/%d] %s -> %s" % (done, total_, unit.name[:30], unit.display_name[:30])
            sys.stdout.write("\r" + line[:110].ljust(110))
            sys.stdout.flush()
            state["last"] = done
        else:
            step = max(1, total_ // 4)
            if done % step == 0 or done == total_:
                util.info("  обработано %d/%d", done, total_)

    return callback


def _end_progress_line() -> None:
    if sys.stdout.isatty():
        sys.stdout.write("\r" + " " * 110 + "\r")
        sys.stdout.flush()


# --------------------------------------------------------------------------- #
#  Один модуль
# --------------------------------------------------------------------------- #
def _module_context(found: binaries.FoundFile, result: BinaryResult,
                    units: Sequence[FunctionUnit]) -> ModuleContext:
    imports: List[str] = []
    for imp in result.imports:
        dll = str(imp.get("dll") or "?")
        for fn in (imp.get("functions") or [])[:60]:
            imports.append("%s!%s" % (dll, fn))
    exports = [str(e.get("name")) for e in result.exports][:40]
    prelude = next((u.meta.get("prelude", "") for u in units if u.meta.get("prelude")), "")
    return ModuleContext(
        name=found.name,
        path=str(found.path),
        kind=found.kind,
        backend=result.backend,
        imports=imports[:120],
        exports=exports,
        prelude=str(prelude)[:4000],
        known_functions=[u.name for u in units],
        language=units[0].language if units else "c",
    )


def _process_one(found: binaries.FoundFile, backend, settings: Settings, refiner: Refiner,
                 work: Path, out_dir: Path, used_names: Dict[str, int],
                 model_label: str, report: RunReport):
    """Возвращает (результат по модулю, пути записанных файлов)."""
    started = time.time()
    result = BinaryResult(path=str(found.path), kind=found.kind, backend=backend.name)

    try:
        units = backend.decompile(found, work)
    except Exception as exc:
        result.status = "error"
        result.errors.append(str(exc))
        result.seconds = time.time() - started
        util.error("%s: %s", found.name, exc)
        report.warnings.append("%s: %s" % (found.name, exc))
        return result, {}

    units = [u for u in units if (u.body or "").strip()]
    if settings.min_function_chars > 0:
        units = [u for u in units if len(u.body) >= settings.min_function_chars]
    if settings.max_functions and len(units) > settings.max_functions:
        report.warnings.append("%s: показаны первые %d функций из %d (--max-functions)"
                               % (found.name, settings.max_functions, len(units)))
        units = units[: settings.max_functions]

    if found.kind == "pe":
        try:
            info = pe.parse_pe(found.path)
            if info:
                result.imports = pe.format_imports(info)
                result.exports = pe.format_exports(info)
                result.kind = "pe/%s%s" % (info.arch, "/dll" if info.is_dll else "")
        except Exception as exc:  # pragma: no cover
            util.detail("не удалось разобрать PE-контекст: %s", exc)

    util.info("  %s: %d функций, формат %s", found.name, len(units), result.kind or "?")
    context = _module_context(found, result, units)

    if settings.dry_run:
        for unit in units:
            unit.status = "skipped"
            unit.summary = "декомпиляция без ИИ (--dry-run)"
    else:
        refiner.refine_many(units, context, progress=make_progress(len(units), found.name))
        _end_progress_line()

        if refiner.use_ai and settings.synthesize and len(units) >= 2:
            util.detail("сводка по модулю %s ...", found.name)
            overview, header = refiner.synthesize(units, context)
            result.overview = overview
            result.header = header

    result.units = units
    result.seconds = time.time() - started

    report_paths: Dict[str, str] = {}
    if not settings.dry_run:
        try:
            report_paths = assemble.write_module(result, settings, out_dir, used_names,
                                                 model_label, settings.comment_lang)
        except Exception as exc:  # pragma: no cover
            result.errors.append("не удалось записать файлы: %s" % exc)
            util.error("не удалось записать файлы для %s: %s", found.name, exc)
            report_paths = {}
        else:
            if settings.verify and report_paths.get("cpp_files"):
                from . import verify as verify_mod
                cpp_files = [Path(p) for p in report_paths["cpp_files"]]
                status, log = verify_mod.check_syntax(cpp_files, Path(report_paths["dir"]) / "include")
                result.syntax = status
                result.syntax_log = log
                if status == "ok":
                    util.info("   синтаксис: ok (%d файл.)", len(cpp_files))
                elif status:
                    util.warn("   синтаксис: %s", status)
                try:
                    assemble.refresh_module_readme(Path(report_paths["dir"]), result,
                                                   settings, model_label)
                except Exception:  # pragma: no cover - косметика
                    pass

    result.status = "ok" if not result.errors else "partial"
    summary = "%-32s %4d функций | ИИ %4d | эвристика %3d | ошибок %2d | %s" % (
        found.name[:32], len(units), result.ai_done, result.fallback_done,
        result.failed, util.human_time(result.seconds))
    util.ok(summary)
    if report_paths.get("dir"):
        util.detail("   -> %s", report_paths["dir"])
    return result, report_paths


# --------------------------------------------------------------------------- #
#  Основной запуск
# --------------------------------------------------------------------------- #
def _choose_inputs(settings: Settings, targets: Sequence[str]):
    requested = (settings.backend or "auto").strip().lower()
    requested = backends.ALIASES.get(requested, requested)
    explicit_text = requested in backends.TEXT_BACKENDS

    def collect(text: bool) -> List[binaries.FoundFile]:
        found: List[binaries.FoundFile] = []
        seen = set()
        for target in targets:
            path = Path(target).expanduser()
            if not path.exists():
                raise PipelineError("путь не найден: %s" % path)
            for item in binaries.iter_inputs(path, settings, text_mode=text):
                key = str(item.path.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    found.append(item)
        return found

    files = collect(explicit_text)
    text_mode = explicit_text
    if not files and requested == "auto" and not explicit_text:
        files = collect(True)
        if files:
            text_mode = True
            util.detail("бинарников не найдено, работаем с текстовыми дампами кода")
    return files, text_mode


def run(settings: Settings, targets: Sequence[str] = ()) -> Outcome:
    started = time.time()
    started_at = util.timestamp()
    if isinstance(targets, (str, Path)):
        targets = [targets]
    targets = [str(t) for t in targets if str(t).strip()]
    if not targets:
        targets = [settings.target]

    out_dir = util.ensure_dir(settings.out_path())
    work = util.ensure_dir(settings.work_path())
    tools = detect.detect_tools()

    files, text_mode = _choose_inputs(settings, targets)
    if not files:
        raise PipelineError(
            "во входных путях не найдено ни бинарников, ни текстовых дампов.\n"
            "  Бинарники: .exe .dll .so .o .obj .lib .a\n"
            "  Дампы    : .c .cpp .h .txt (режим --backend import)\n"
            "  Проверьте путь или фильтры --include/--exclude.")

    try:
        backend = backends.resolve(settings.backend, settings, tools, text_mode)
    except backends.BackendUnavailable as exc:
        raise PipelineError(str(exc))

    report = RunReport(
        started_at=started_at,
        target=", ".join(targets),
        backend=backend.name,
        comment_lang=settings.comment_lang,
        version=VERSION,
    )

    util.rule("cppdecomp %s — AI-декомпиляция" % VERSION)
    util.info("Цель      : %s", report.target)
    util.info("Файлов    : %d (%s)", len(files), binaries.summarize(files))
    util.info("Бэкенд    : %s", backend.display)

    client: Optional[LocalAIClient] = None
    if settings.no_ai or settings.dry_run:
        reason = "--dry-run" if settings.dry_run else "--no-ai"
        util.info("ИИ        : отключён (%s), работает эвристика", reason)
        report.ai_mode = "heuristic"
    else:
        client = LocalAIClient.autodetect(settings)
        if client is None:
            util.warn("локальный ИИ не найден — включаю эвристический режим.")
            util.warn("  Ollama: https://ollama.com  ->  ollama pull qwen2.5-coder:7b")
            util.warn("  Демо без модели: python -m cppdecomp mock-ai")
            report.ai_mode = "heuristic"
            report.warnings.append("локальный ИИ не найден, использована эвристика")
        else:
            report.ai_mode = "ai"
            report.ai_api = client.api
            report.ai_model = client.model
            report.ai_url = client.base_url
            util.info("ИИ        : %s @ %s (%s)", client.model or "?", client.base_url, client.api)

    model_label = ("%s (%s)" % (client.model, client.api)) if client else "эвристика (без ИИ)"
    cache = Cache(settings.cache_path(), enabled=settings.cache and not settings.dry_run)
    refiner = Refiner(settings, client, cache)
    util.info("Выход     : %s", out_dir)
    util.rule()

    if not text_mode:
        try:
            backend.prepare(files, work)
        except Exception as exc:
            util.warn("подготовка бэкенда не удалась: %s", exc)
            report.warnings.append("подготовка бэкенда: %s" % exc)

    module_dirs: Dict[str, str] = {}
    used_names: Dict[str, int] = {}
    exit_code = 0

    try:
        for index, found in enumerate(files, 1):
            util.info("[%d/%d] %s", index, len(files), util.short_path(found.path, width=90))
            result, paths = _process_one(found, backend, settings, refiner, work, out_dir,
                                         used_names, model_label, report)
            report.binaries.append(result)
            if paths.get("dir"):
                module_dirs[result.path] = paths["dir"]
            if result.status == "error":
                exit_code = 1
    except KeyboardInterrupt:
        util.warn("прервано пользователем — сохраняю частичный результат")
        report.warnings.append("запуск прерван пользователем")
        exit_code = 130

    backend.cleanup()
    report.finished_at = util.timestamp()
    report.seconds = time.time() - started

    # ---- итоговые файлы ---- #
    manifest_extra = {
        "cache": cache.stats(),
        "ai_requests": getattr(client, "calls", 0) if client else 0,
        "inputs": [{"path": str(f.path), "kind": f.kind, "size": f.size} for f in files],
        "tools": {
            "ghidra": bool(tools.ghidra_headless),
            "retdec": bool(tools.retdec),
            "objdump": tools.objdump or "",
            "dumpbin": tools.dumpbin or "",
        },
    }
    manifest = assemble.write_manifest(report, settings, out_dir, manifest_extra)
    report_path = assemble.write_report(report, settings, out_dir, module_dirs, manifest_extra)

    util.rule("Итог")
    util.info("файлов      : %d", len(report.binaries))
    util.info("функций     : %d", report.total_units)
    util.info("через ИИ    : %d", report.total_ai)
    util.info("эвристика   : %d", report.total_fallback)
    util.info("ошибок      : %d", report.total_failed)
    util.info("кэш         : %d попаданий / %d промахов", cache.hits, cache.misses)
    util.info("время       : %s", util.human_time(report.seconds))
    util.ok("отчёт       : %s", report_path)
    util.ok("манифест    : %s", manifest)
    util.info("")
    util.info("Дальше: откройте %s и каталоги модулей рядом.", report_path)

    if not report.binaries:
        exit_code = 1
    return Outcome(report=report, out_dir=out_dir, module_dirs=module_dirs,
                   exit_code=exit_code, report_path=report_path)
