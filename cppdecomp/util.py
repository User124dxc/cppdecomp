"""Мелкие утилиты: файлы, запуск процессов, консольный вывод.

Модуль намеренно не тянет внешних зависимостей — только стандартная библиотека.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence

WIN = os.name == "nt"

_VERBOSITY = 1
_USE_COLOR = None


# --------------------------------------------------------------------------- #
#  Вывод
# --------------------------------------------------------------------------- #
def set_verbosity(level: int) -> None:
    global _VERBOSITY
    _VERBOSITY = max(0, int(level))


def verbosity() -> int:
    return _VERBOSITY


def _color(code: str, text: str) -> str:
    global _USE_COLOR
    if _USE_COLOR is None:
        _USE_COLOR = bool(sys.stdout.isatty()) and not os.environ.get("NO_COLOR")
    if not _USE_COLOR:
        return text
    return "\033[%sm%s\033[0m" % (code, text)


def info(msg: str, *args: Any) -> None:
    if _VERBOSITY >= 1:
        print(_fmt(msg, args), flush=True)


def detail(msg: str, *args: Any) -> None:
    if _VERBOSITY >= 2:
        print(_color("90", _fmt(msg, args)), flush=True)


def ok(msg: str, *args: Any) -> None:
    if _VERBOSITY >= 1:
        print(_color("32", "+ ") + _fmt(msg, args), flush=True)


def warn(msg: str, *args: Any) -> None:
    if _VERBOSITY >= 0:
        print(_color("33", "! ") + _fmt(msg, args), file=sys.stderr, flush=True)


def error(msg: str, *args: Any) -> None:
    print(_color("31", "x ") + _fmt(msg, args), file=sys.stderr, flush=True)


def _fmt(msg: str, args: Sequence[Any]) -> str:
    if not args:
        return msg
    try:
        return msg % args
    except (TypeError, ValueError):
        return msg + " " + " ".join(str(a) for a in args)


def rule(title: str = "", width: int = 72) -> None:
    if _VERBOSITY < 1:
        return
    if title:
        print(_color("36", title), flush=True)
        print("-" * min(width, max(20, len(title))), flush=True)
    else:
        print("-" * width, flush=True)


def table(rows: Iterable[Sequence[Any]], headers: Sequence[str] = ()) -> str:
    data = [["" if c is None else str(c) for c in row] for row in rows]
    if headers:
        data.insert(0, [str(h) for h in headers])
    if not data:
        return ""
    widths = [0] * max(len(r) for r in data)
    for row in data:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], _disp_len(cell))
    out = []
    for n, row in enumerate(data):
        cells = [cell + " " * (widths[i] - _disp_len(cell)) for i, cell in enumerate(row)]
        out.append("  ".join(cells).rstrip())
        if n == 0 and headers:
            out.append("  ".join("-" * w for w in widths).rstrip())
    return "\n".join(out)


def _disp_len(s: str) -> int:
    # грубая оценка ширины: кириллица в большинстве терминалов моноширинная
    return len(s)


# --------------------------------------------------------------------------- #
#  Файлы
# --------------------------------------------------------------------------- #
def ensure_dir(path: os.PathLike | str) -> Path:
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p


def decode_bytes(data: bytes) -> str:
    """Текст из консольной программы: utf-8 -> cp866 -> cp1251."""
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    for enc in ("utf-8", "cp866", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def read_text(path: os.PathLike | str, limit: int = 0) -> str:
    p = Path(path)
    raw = p.read_bytes()
    if limit and len(raw) > limit:
        raw = raw[:limit]
    return decode_bytes(raw)


def write_text(path: os.PathLike | str, text: str, newline: str = "\n") -> Path:
    p = Path(path)
    if p.parent and not p.parent.exists():
        p.parent.mkdir(parents=True, exist_ok=True)
    data = text.replace("\r\n", "\n").replace("\r", "\n")
    if newline != "\n":
        data = data.replace("\n", newline)
    p.write_text(data, encoding="utf-8", newline="")
    return p


def write_json(path: os.PathLike | str, obj: Any) -> Path:
    return write_text(path, json.dumps(obj, ensure_ascii=False, indent=2))


def read_json(path: os.PathLike | str, default: Any = None) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def sha256_file(path: os.PathLike | str, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def safe_name(name: str, fallback: str = "item", maxlen: int = 80) -> str:
    name = _BAD_CHARS.sub("_", str(name or "")).strip(" .")
    name = re.sub(r"\s+", "_", name)
    if not name:
        name = fallback
    return name[:maxlen]


def short_path(path: os.PathLike | str, base: Optional[Path] = None, width: int = 58) -> str:
    p = Path(path)
    try:
        if base is not None:
            p = p.relative_to(Path(base))
    except ValueError:
        pass
    s = str(p)
    if len(s) > width:
        s = "..." + s[-(width - 3):]
    return s


def human_size(n: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024 or unit == "ГБ":
            return ("%d %s" % (n, unit)) if unit == "Б" else ("%.1f %s" % (n, unit))
        n /= 1024.0
    return "%d Б" % n


def human_time(sec: float) -> str:
    if sec < 1:
        return "%.2f с" % sec
    if sec < 90:
        return "%.1f с" % sec
    m, s = divmod(int(sec), 60)
    if m < 60:
        return "%d мин %02d с" % (m, s)
    h, m = divmod(m, 60)
    return "%d ч %02d мин" % (h, m)


def truncate(text: str, limit: int, marker: str = "\n// ... [обрезано] ...") -> str:
    if limit <= 0 or len(text) <= limit:
        return text
    return text[: max(0, limit - len(marker))].rstrip() + marker


# --------------------------------------------------------------------------- #
#  Процессы
# --------------------------------------------------------------------------- #
class RunResult:
    __slots__ = ("argv", "code", "out", "err", "seconds", "error")

    def __init__(self, argv: Sequence[str], code: int, out: str, err: str,
                 seconds: float, error: str = "") -> None:
        self.argv = list(argv)
        self.code = code
        self.out = out
        self.err = err
        self.seconds = seconds
        self.error = error

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.error

    @property
    def text(self) -> str:
        return (self.out + "\n" + self.err).strip()

    def __repr__(self) -> str:  # pragma: no cover - отладка
        return "RunResult(code=%r, error=%r, argv=%r)" % (self.code, self.error, self.argv[:3])


def run(
    cmd: Sequence[Any],
    cwd: Optional[os.PathLike | str] = None,
    timeout: float = 300.0,
    env: Optional[dict] = None,
    stdin_data: Optional[str] = None,
) -> RunResult:
    """Запуск внешней команды с перехватом вывода в байтах."""
    argv = [str(c) for c in cmd]
    if not argv:
        return RunResult(argv, 127, "", "", 0.0, "пустая команда")

    exe = argv[0]
    if WIN:
        low = exe.lower()
        if low.endswith((".bat", ".cmd")):
            inner = subprocess.list2cmdline(argv)
            argv = ["cmd.exe", "/c", inner]
        elif low.endswith(".ps1"):
            inner = subprocess.list2cmdline(argv)
            argv = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File"] + argv[1:]

    full_env = None
    if env:
        full_env = dict(os.environ)
        full_env.update({str(k): str(v) for k, v in env.items()})

    kwargs: dict = {}
    if WIN:
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW

    started = time.time()
    try:
        proc = subprocess.run(
            argv,
            cwd=str(cwd) if cwd else None,
            input=(stdin_data.encode("utf-8") if stdin_data is not None else None),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=full_env,
            **kwargs,
        )
    except FileNotFoundError:
        return RunResult(argv, 127, "", "", time.time() - started, "команда не найдена: %s" % exe)
    except subprocess.TimeoutExpired as exc:
        out = decode_bytes(exc.stdout or b"")
        err = decode_bytes(exc.stderr or b"")
        return RunResult(argv, -9, out, err, time.time() - started,
                         "таймаут %.0f с" % timeout)
    except OSError as exc:
        return RunResult(argv, 126, "", "", time.time() - started, "ошибка запуска: %s" % exc)

    return RunResult(
        argv,
        proc.returncode,
        decode_bytes(proc.stdout or b""),
        decode_bytes(proc.stderr or b""),
        time.time() - started,
    )


def run_shell(command: str, timeout: float = 300.0, cwd: Optional[os.PathLike | str] = None,
              env: Optional[dict] = None) -> RunResult:
    """Запуск строки через системный shell (cmd.exe / sh) — для цепочек `&&`."""
    full_env = None
    if env:
        full_env = dict(os.environ)
        full_env.update({str(k): str(v) for k, v in env.items()})
    kwargs: dict = {}
    if WIN:
        kwargs["creationflags"] = 0x08000000

    started = time.time()
    try:
        proc = subprocess.run(
            command,
            shell=True,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            env=full_env,
            **kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        return RunResult([command], -9, decode_bytes(exc.stdout or b""),
                         decode_bytes(exc.stderr or b""), time.time() - started,
                         "таймаут %.0f с" % timeout)
    except OSError as exc:
        return RunResult([command], 126, "", "", time.time() - started, "ошибка запуска: %s" % exc)

    return RunResult([command], proc.returncode, decode_bytes(proc.stdout or b""),
                     decode_bytes(proc.stderr or b""), time.time() - started)


def which(*names: str) -> Optional[str]:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    return None


def first_existing(*paths: Optional[os.PathLike | str]) -> Optional[Path]:
    for p in paths:
        if p and Path(p).exists():
            return Path(p)
    return None


def expand_env(value: str) -> str:
    return os.path.expandvars(os.path.expanduser(value))


def glob_to_regex(pattern: str) -> "re.Pattern[str]":
    """Простой glob -> regex с поддержкой ** (как в .gitignore, но без магии)."""
    pattern = pattern.replace("\\", "/")
    out = ["^"]
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "*":
            if pattern[i:i + 2] == "**":
                out.append(".*")
                i += 2
                if pattern[i:i + 1] == "/":
                    i += 1
                continue
            out.append("[^/]*")
        elif ch == "?":
            out.append("[^/]")
        elif ch in ".+()|[]{}^$":
            out.append("\\" + ch)
        else:
            out.append(ch)
        i += 1
    out.append("$")
    return re.compile("".join(out))


def matches_any(rel_path: str, patterns: Sequence[str]) -> bool:
    rel = rel_path.replace("\\", "/")
    for pat in patterns:
        if not pat:
            continue
        if glob_to_regex(pat).match(rel):
            return True
        # шаблон без слэша матчим и по имени файла
        if "/" not in pat and glob_to_regex(pat).match(rel.rsplit("/", 1)[-1]):
            return True
    return False


def timestamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def stamp_for_filename() -> str:
    return time.strftime("%Y%m%d-%H%M%S")
