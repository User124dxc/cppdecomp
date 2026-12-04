"""Командная строка cppdecomp."""

from __future__ import annotations

import argparse
import json
import platform
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__, backends, binaries, detect, util
from .config import VERSION, Settings, load_settings
from .pipeline import PipelineError, run

KNOWN_COMMANDS = {"run", "scan", "doctor", "models", "mock-ai", "help"}

EPILOG = """примеры:
  cppdecomp run target.exe                      # всё сразу: декомпиляция + локальный ИИ
  cppdecomp target.exe -o out -v                # то же самое, подробный вывод
  cppdecomp run ./build -o out --backend ghidra # целый каталог через Ghidra
  cppdecomp run dumps/ --backend import         # готовые дампы псевдокода
  cppdecomp run target.exe --no-ai              # без модели, эвристика
  cppdecomp doctor                              # что установлено и что будет выбрано
  cppdecomp mock-ai                             # демо-ИИ, если модели нет
  cppdecomp scan ./build                        # только найти бинарники

переменные среды:
  CPPDECOMP_AI_URL, CPPDECOMP_AI_MODEL, CPPDECOMP_AI_API, OLLAMA_HOST

конфигурация: .cppdecomp.json в каталоге цели или выше (все ключи Settings).
"""


# --------------------------------------------------------------------------- #
#  Парсер
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cppdecomp",
        description="cppdecomp %s — декомпиляция C++ проектов вместе с локальным ИИ.\n"
                    "Бинарник -> псевдокод (Ghidra/RetDec/objdump/dumpbin) -> "
                    "локальная LLM -> читаемый C++ и отчёт." % VERSION,
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version="cppdecomp " + VERSION)
    sub = parser.add_subparsers(dest="command", metavar="команда")

    # ---- run ---- #
    rp = sub.add_parser("run", help="полный конвейер декомпиляции",
                        formatter_class=argparse.RawDescriptionHelpFormatter)
    rp.add_argument("target", nargs="+", help="бинарник, дамп или каталог проекта")
    _common(rp)
    rp.add_argument("--backend", metavar="ИМЯ",
                    help="auto | ghidra | retdec | objdump | dumpbin | import")
    rp.add_argument("-o", "--out", dest="out_dir", metavar="КАТАЛОГ",
                    help="куда писать результат (по умолчанию ./decompiled)")
    rp.add_argument("--ai-url", metavar="URL", help="адрес локального ИИ-сервера")
    rp.add_argument("--ai-model", metavar="МОДЕЛЬ", help="имя модели (например qwen2.5-coder:7b)")
    rp.add_argument("--ai-api", metavar="API", choices=["auto", "ollama", "openai"],
                    help="протокол локального ИИ")
    rp.add_argument("--ai-timeout", type=float, metavar="СЕК", help="таймаут одного запроса")
    rp.add_argument("--ai-retries", type=int, metavar="N", help="число повторов запроса")
    rp.add_argument("--no-ai", action="store_true", help="не использовать модель (эвристика)")
    rp.add_argument("--temperature", type=float, metavar="T", help="температура генерации")
    rp.add_argument("--max-tokens", type=int, metavar="N", help="лимит токенов ответа")
    rp.add_argument("--num-ctx", type=int, metavar="N", help="размер контекста (Ollama)")
    rp.add_argument("--concurrency", type=int, metavar="N", help="параллельных запросов (1..8)")
    rp.add_argument("--max-chars", type=int, metavar="N", help="макс. символов функции на запрос")
    rp.add_argument("--comment-lang", metavar="ЯЗЫК", choices=["ru", "en", "uk", "de"],
                    help="язык комментариев в коде")
    rp.add_argument("--max-functions", type=int, metavar="N", help="ограничить число функций")
    rp.add_argument("--min-function-chars", type=int, metavar="N", help="пропускать функции короче N")
    rp.add_argument("--include", action="append", metavar="GLOB", help="включать только файлы")
    rp.add_argument("--exclude", action="append", metavar="GLOB", help="исключать файлы")
    rp.add_argument("--max-file-mb", type=float, metavar="МБ", help="предельный размер файла")
    rp.add_argument("--no-cache", dest="cache", action="store_false", default=None,
                    help="не использовать кэш ответов модели")
    rp.add_argument("--no-synthesize", dest="synthesize", action="store_false", default=None,
                    help="не делать сводку по модулю")
    rp.add_argument("--no-original", dest="keep_original", action="store_false", default=None,
                    help="не сохранять сырой псевдокод")
    rp.add_argument("--verify", action="store_true", help="проверять результат компилятором")
    rp.add_argument("--dry-run", action="store_true",
                    help="только декомпиляция, без ИИ и без записи модулей")

    # ---- scan ---- #
    sp = sub.add_parser("scan", help="найти бинарники или дампы в каталоге")
    sp.add_argument("target", nargs="+", help="каталог или файл")
    _common(sp)
    sp.add_argument("--text", action="store_true", help="искать текстовые дампы кода")
    sp.add_argument("--include", action="append", metavar="GLOB")
    sp.add_argument("--exclude", action="append", metavar="GLOB")
    sp.add_argument("--max-file-mb", type=float, metavar="МБ")
    sp.add_argument("-o", "--out", dest="out_dir", metavar="КАТАЛОГ", help=argparse.SUPPRESS)
    sp.add_argument("--json", action="store_true", help="вывести JSON")

    # ---- doctor ---- #
    dp = sub.add_parser("doctor", help="проверить окружение: декомпиляторы, ИИ, компилятор")
    dp.add_argument("--ai-url", metavar="URL")
    dp.add_argument("--ai-model", metavar="МОДЕЛЬ")
    dp.add_argument("--ai-api", metavar="API", choices=["auto", "ollama", "openai"])
    dp.add_argument("--json", action="store_true")
    _common(dp)

    # ---- models ---- #
    mp = sub.add_parser("models", help="список моделей локального ИИ-сервера")
    mp.add_argument("--ai-url", metavar="URL")
    mp.add_argument("--ai-api", metavar="API", choices=["auto", "ollama", "openai"])
    _common(mp)

    # ---- mock-ai ---- #
    kp = sub.add_parser("mock-ai", help="поднять демонстрационный ИИ-сервер без модели")
    kp.add_argument("--host", default="127.0.0.1", metavar="АДРЕС")
    kp.add_argument("--port", type=int, default=11434, metavar="ПОРТ")
    kp.add_argument("--model", default="mock-coder:1.5b", metavar="ИМЯ")
    kp.add_argument("--delay", type=float, default=0.0, metavar="СЕК",
                    help="искусственная задержка ответа")
    _common(kp)

    return parser


def _common(sp: argparse.ArgumentParser) -> None:
    sp.add_argument("-v", "--verbose", action="count", default=None,
                    help="подробный вывод (можно повторять)")
    sp.add_argument("-q", "--quiet", action="store_true", help="только ошибки и итог")


# --------------------------------------------------------------------------- #
#  Вспомогательное
# --------------------------------------------------------------------------- #
def _setup_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def _normalize_argv(argv: List[str]) -> List[str]:
    if not argv:
        return ["help"]
    first = argv[0]
    if first in KNOWN_COMMANDS or first in ("-h", "--help", "--version"):
        return argv
    return ["run"] + argv


def _apply_verbosity(args: argparse.Namespace) -> None:
    count = getattr(args, "verbose", None)
    quiet = getattr(args, "quiet", False)
    if quiet:
        level = 0
    elif count is None:
        level = 1
    else:
        level = min(3, 1 + int(count))
    util.set_verbosity(level)
    if hasattr(args, "verbose"):
        args.verbose = level


# --------------------------------------------------------------------------- #
#  Команды
# --------------------------------------------------------------------------- #
def cmd_run(args: argparse.Namespace) -> int:
    settings = load_settings(args)
    try:
        outcome = run(settings, args.target)
    except PipelineError as exc:
        util.error(str(exc))
        return 2
    except KeyboardInterrupt:
        util.warn("прервано")
        return 130
    return outcome.exit_code


def cmd_scan(args: argparse.Namespace) -> int:
    settings = Settings(
        target=args.target[0],
        out_dir=getattr(args, "out_dir", None) or "decompiled",
        include=list(args.include or []),
        exclude=list(args.exclude or []),
        max_file_mb=args.max_file_mb if args.max_file_mb is not None else 200.0,
    )
    rows = []
    total = 0
    for target in args.target:
        path = Path(target).expanduser()
        if not path.exists():
            util.error("путь не найден: %s", path)
            return 2
        for item in binaries.iter_inputs(path, settings, text_mode=args.text):
            rows.append(item)
            total += item.size

    if args.json:
        print(json.dumps([{"path": str(i.path), "kind": i.kind, "size": i.size} for i in rows],
                         ensure_ascii=False, indent=2))
        return 0

    if not rows:
        util.warn("ничего не найдено (%s)", "текстовые дампы" if args.text else "бинарники")
        return 0
    util.info(util.table(
        [(util.short_path(r.path, width=70), r.kind, util.human_size(r.size)) for r in rows],
        headers=("файл", "формат", "размер")))
    util.info("")
    util.info("итого: %d файл(ов), %s", len(rows), util.human_size(total))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    from .ai.client import LocalAIClient

    tools = detect.detect_tools()
    settings = Settings()
    settings.apply_env()
    for field_name in ("ai_url", "ai_api", "ai_model"):
        value = getattr(args, field_name, None)
        if value:
            setattr(settings, field_name, value)

    client = LocalAIClient.autodetect(settings)
    compiler = detect.find_compiler()

    report = {
        "version": VERSION,
        "python": detect.python_version(),
        "os": "%s %s" % (platform.system(), platform.release()),
        "backends": {name: {"available": ok, "detail": detail}
                     for name, ok, detail in _backend_rows(tools)},
        "best_backend": tools.best_backend(),
        "ai": ({"found": True, "api": client.api, "url": client.base_url,
                "model": client.model, "models": client.models[:50]} if client else
               {"found": False}),
        "compiler": {"found": bool(compiler), "name": compiler[0] if compiler else "",
                     "path": compiler[1] if compiler else ""},
        "ghidra_version": detect.ghidra_version(tools.ghidra),
    }

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0

    util.rule("cppdecomp %s — проверка окружения" % VERSION)
    util.info("Python : %s", report["python"])
    util.info("ОС     : %s", report["os"])
    util.info("")
    util.info("Декомпиляторы:")
    rows = []
    for name, ok, detail in _backend_rows(tools):
        rows.append(("%s %s" % ("[+]" if ok else "[ ]", name), "да" if ok else "нет", detail[:90]))
    util.info(util.table(rows, headers=("бэкенд", "готов", "пояснение")))
    util.info("")
    if client:
        util.info("Локальный ИИ : %s", client.describe())
        if client.models:
            util.info("Модели       : %s", ", ".join(client.models[:8]))
        else:
            util.info("Модели       : сервер не вернул список")
    else:
        util.warn("Локальный ИИ : не найден")
    if compiler:
        util.info("Компилятор   : %s (%s)", compiler[0], compiler[1])
    else:
        util.info("Компилятор   : не найден (нужен только для --verify)")

    if tools.ghidra_headless:
        required = detect.ghidra_required_jdk(tools.ghidra)
        java = detect.find_java()
        if not java:
            util.warn("JDK          : не найден, Ghidra %s требует JDK %d",
                      detect.ghidra_version(tools.ghidra) or "", required)
        elif java[1] < required:
            util.warn("JDK          : %d (%s) — Ghidra требует %d", java[1], java[0], required)
            util.info("               исправить: install.cmd -Only jdk")
        else:
            util.info("JDK          : %d (%s) — подходит для Ghidra", java[1], java[0])

    util.info("")
    util.info("Будет выбран бэкенд: %s", tools.best_backend())
    util.info("")
    util.rule("Что делать дальше")
    hints = []
    if not tools.ghidra_headless:
        hints.append("Ghidra даёт лучший псевдокод C: https://ghidra-sre.org "
                     "(задайте GHIDRA_HOME или распакуйте в C:\\ghidra).")
    if not tools.retdec:
        hints.append("Альтернатива без Java: RetDec "
                     "(https://github.com/avast/retdec/releases).")
    if not client:
        hints.append("Поставьте модель:  ollama pull qwen2.5-coder:7b   (или LM Studio)")
        hints.append("Демо без модели:   python -m cppdecomp mock-ai")
    if client and not client.model:
        hints.append("Укажите модель: --ai-model <имя> (список: python -m cppdecomp models)")
    if not hints:
        hints.append("Всё готово: python -m cppdecomp run <файл или каталог>")
    for hint in hints:
        util.info("  * %s", hint)
    return 0


def _backend_rows(tools) -> List[tuple]:
    rows = []
    for key in backends.ORDER:
        backend = backends.REGISTRY[key](Settings(), tools)
        ok, detail = backend.available()
        rows.append((key, ok, detail))
    return rows


def cmd_models(args: argparse.Namespace) -> int:
    from .ai.client import LocalAIClient

    settings = Settings()
    settings.apply_env()
    for field_name in ("ai_url", "ai_api"):
        value = getattr(args, field_name, None)
        if value:
            setattr(settings, field_name, value)
    client = LocalAIClient.autodetect(settings)
    if client is None:
        util.error("локальный ИИ-сервер не найден")
        util.info("Запустите Ollama (ollama serve) или демо: python -m cppdecomp mock-ai")
        return 1
    util.info("%s (%s)", client.base_url, client.api)
    if not client.models:
        util.warn("сервер не вернул список моделей")
        return 0
    for name in client.models:
        marker = " *" if name == client.model else ""
        util.info("  %s%s", name, marker)
    util.info("")
    util.info("выбрана: %s", client.model or "—")
    return 0


def cmd_mock(args: argparse.Namespace) -> int:
    from .ai.mock import run_mock_server

    run_mock_server(host=args.host, port=args.port, model=args.model,
                    delay=args.delay, verbose=util.verbosity() >= 2)
    return 0


def cmd_help(args: argparse.Namespace) -> int:
    build_parser().print_help()
    return 0


# --------------------------------------------------------------------------- #
def main(argv: Optional[List[str]] = None) -> int:
    _setup_console()
    raw = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(_normalize_argv(raw))
    _apply_verbosity(args)

    handlers = {
        "run": cmd_run,
        "scan": cmd_scan,
        "doctor": cmd_doctor,
        "models": cmd_models,
        "mock-ai": cmd_mock,
        "help": cmd_help,
    }
    handler = handlers.get(getattr(args, "command", None) or "help", cmd_help)
    try:
        return handler(args)
    except KeyboardInterrupt:
        util.warn("прервано пользователем")
        return 130
    except BrokenPipeError:  # pragma: no cover
        return 0
    except Exception as exc:  # pragma: no cover - последний рубеж
        if util.verbosity() >= 2:
            import traceback
            traceback.print_exc()
        util.error("непредвиденная ошибка: %s: %s", type(exc).__name__, exc)
        return 3


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
