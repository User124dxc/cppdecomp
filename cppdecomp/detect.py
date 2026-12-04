"""Поиск внешних инструментов: Ghidra, RetDec, objdump, dumpbin, компилятор, MSVC.

Всё максимально терпимо к отсутствию инструментов: возвращаем None и поясняем,
что именно нужно установить.
"""

from __future__ import annotations

import glob
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from . import util

WIN = os.name == "nt"
_MEMO: Dict[str, object] = {}


# --------------------------------------------------------------------------- #
#  Ghidra
# --------------------------------------------------------------------------- #
def _ghidra_candidates() -> List[Path]:
    roots: List[str] = []
    for env in ("GHIDRA_HOME", "GHIDRA_INSTALL_DIR", "CPPDECOMP_GHIDRA"):
        if os.environ.get(env):
            roots.append(util.expand_env(os.environ[env]))
    if WIN:
        roots += [
            r"C:\ghidra*",
            r"C:\Program Files\ghidra*",
            r"C:\Tools\ghidra*",
            r"C:\Program Files (x86)\ghidra*",
            os.path.expandvars(r"%USERPROFILE%\ghidra*"),
            os.path.expandvars(r"%LOCALAPPDATA%\ghidra*"),
            os.path.expandvars(r"%USERPROFILE%\Downloads\ghidra*"),
            str(Path.cwd() / "ghidra*"),
            str(Path.cwd() / ".tools" / "ghidra*"),
        ]
    else:
        roots += [
            os.path.expanduser("~/ghidra*"),
            "/opt/ghidra*",
            "/usr/share/ghidra*",
            "/usr/local/ghidra*",
        ]
    out: List[Path] = []
    for pattern in roots:
        for hit in glob.glob(pattern):
            p = Path(hit)
            if p.is_dir() and p not in out:
                out.append(p)
    return out


def find_ghidra() -> Optional[Path]:
    """Каталог установки Ghidra (в нём есть support/analyzeHeadless)."""
    if "ghidra" in _MEMO:
        return _MEMO["ghidra"]  # type: ignore[return-value]
    result: Optional[Path] = None
    for cand in _ghidra_candidates():
        if headless_in(cand):
            result = cand
            break
    _MEMO["ghidra"] = result
    return result


def headless_in(root: Path) -> Optional[Path]:
    for name in ("analyzeHeadless.bat", "analyzeHeadless"):
        p = root / "support" / name
        if p.is_file():
            return p
    return None


def ghidra_headless() -> Optional[Path]:
    root = find_ghidra()
    return headless_in(root) if root else None


# --------------------------------------------------------------------------- #
#  RetDec
# --------------------------------------------------------------------------- #
def find_retdec() -> Optional[Path]:
    if "retdec" in _MEMO:
        return _MEMO["retdec"]  # type: ignore[return-value]
    found = util.which("retdec-decompiler", "retdec-decompiler.exe")
    if not found:
        patterns = []
        if WIN:
            patterns += [
                r"C:\Program Files\RetDec\bin\retdec-decompiler.exe",
                r"C:\Program Files (x86)\RetDec\bin\retdec-decompiler.exe",
                r"C:\retdec\bin\retdec-decompiler.exe",
                os.path.expandvars(r"%USERPROFILE%\retdec\bin\retdec-decompiler.exe"),
            ]
        else:
            patterns += ["/usr/local/bin/retdec-decompiler", "/opt/retdec/bin/retdec-decompiler"]
        for pat in patterns:
            if Path(pat).is_file():
                found = pat
                break
    _MEMO["retdec"] = found
    return found


# --------------------------------------------------------------------------- #
#  objdump
# --------------------------------------------------------------------------- #
def find_objdump() -> Optional[Path]:
    if "objdump" in _MEMO:
        return _MEMO["objdump"]  # type: ignore[return-value]
    names = [
        "objdump", "llvm-objdump", "llvm-objdump.exe",
        "x86_64-w64-mingw32-objdump", "i686-w64-mingw32-objdump",
        "aarch64-linux-gnu-objdump",
    ]
    found = util.which(*names)
    if not found:
        # LLVM-инструменты, которые ставит Visual Studio
        patterns = [
            r"C:\Program Files\Microsoft Visual Studio\**\VC\Tools\Llvm\x64\bin\llvm-objdump.exe",
            r"C:\Program Files\Microsoft Visual Studio\**\VC\Tools\Llvm\bin\llvm-objdump.exe",
            r"C:\Program Files\LLVM\bin\llvm-objdump.exe",
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\LLVM\bin\llvm-objdump.exe"),
        ]
        for pat in patterns:
            hits = glob.glob(pat, recursive=True)
            if hits:
                found = hits[0]
                break
    _MEMO["objdump"] = found
    return found


# --------------------------------------------------------------------------- #
#  MSVC (cl.exe, dumpbin.exe, переменные окружения)
# --------------------------------------------------------------------------- #
@dataclass
class MsvcInfo:
    cl: str
    dumpbin: Optional[str] = None
    vcvars: Optional[str] = None
    version: str = ""
    env: Optional[Dict[str, str]] = None

    def ensure_env(self) -> Dict[str, str]:
        if self.env is None:
            self.env = capture_msvc_env(self.vcvars)
        return self.env


def _vswhere() -> Optional[str]:
    p = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / \
        "Microsoft Visual Studio" / "Installer" / "vswhere.exe"
    return str(p) if p.is_file() else None


def find_msvc() -> Optional[MsvcInfo]:
    if "msvc" in _MEMO:
        return _MEMO["msvc"]  # type: ignore[return-value]

    install_root: Optional[Path] = None
    vswhere = _vswhere()
    if vswhere:
        res = util.run([vswhere, "-latest", "-products", "*", "-property", "installationPath"],
                       timeout=60)
        path = (res.out or "").strip().splitlines()
        if res.ok and path and Path(path[0]).is_dir():
            install_root = Path(path[0].strip())

    if install_root is None:
        for base in (r"C:\Program Files\Microsoft Visual Studio",
                     r"C:\Program Files (x86)\Microsoft Visual Studio"):
            hits = sorted(glob.glob(os.path.join(base, "*", "*", "VC", "Tools", "MSVC")), reverse=True)
            if hits:
                install_root = Path(hits[0]).parents[3]
                break

    info: Optional[MsvcInfo] = None
    if install_root:
        tools = install_root / "VC" / "Tools" / "MSVC"
        versions = sorted([p for p in tools.glob("*") if p.is_dir()], reverse=True) if tools.is_dir() else []
        for ver in versions:
            for host in ("Hostx64", "Hostx86"):
                for tgt in ("x64", "x86"):
                    candidate = ver / "bin" / host / tgt / "cl.exe"
                    if candidate.is_file():
                        dumpbin = candidate.with_name("dumpbin.exe")
                        info = MsvcInfo(
                            cl=str(candidate),
                            dumpbin=str(dumpbin) if dumpbin.is_file() else None,
                            vcvars=str(install_root / "VC" / "Auxiliary" / "Build" / ("vcvars64.bat" if tgt == "x64" else "vcvars32.bat")),
                            version=ver.name,
                        )
                        break
                if info:
                    break
            if info:
                break

    _MEMO["msvc"] = info
    return info


_ENV_CAPTURE: Dict[str, Dict[str, str]] = {}


def capture_msvc_env(vcvars: Optional[str]) -> Dict[str, str]:
    """Выполняет vcvarsXX.bat и забирает получившееся окружение (через `set`)."""
    if not vcvars or not Path(vcvars).is_file():
        return {}
    if vcvars in _ENV_CAPTURE:
        return _ENV_CAPTURE[vcvars]

    res = util.run_shell('call "%s" >nul 2>&1 && set' % vcvars, timeout=180)
    env: Dict[str, str] = {}
    if res.ok:
        for line in res.out.splitlines():
            if "=" in line:
                key, _, val = line.partition("=")
                env[key.strip()] = val
    _ENV_CAPTURE[vcvars] = env
    return env


def find_dumpbin() -> Optional[str]:
    found = util.which("dumpbin", "dumpbin.exe")
    if found:
        return found
    info = find_msvc()
    if info and info.dumpbin:
        return info.dumpbin
    return None


def find_compiler() -> Optional[Tuple[str, str, Optional[Dict[str, str]]]]:
    """(имя, путь, окружение) — для необязательной проверки синтаксиса."""
    for name in ("clang++", "g++", "clang", "cl"):
        path = util.which(name)
        if path:
            return name, path, None
    info = find_msvc()
    if info:
        return "cl", info.cl, info.ensure_env()
    return None


# --------------------------------------------------------------------------- #
#  Сводка
# --------------------------------------------------------------------------- #
@dataclass
class ToolSet:
    ghidra: Optional[Path] = None
    ghidra_headless: Optional[Path] = None
    retdec: Optional[Path] = None
    objdump: Optional[Path] = None
    dumpbin: Optional[str] = None
    msvc: Optional[MsvcInfo] = None

    def decompilers(self) -> List[str]:
        names = []
        if self.ghidra_headless:
            names.append("ghidra")
        if self.retdec:
            names.append("retdec")
        if self.objdump:
            names.append("objdump")
        if self.dumpbin:
            names.append("dumpbin")
        return names

    def best_backend(self) -> str:
        if self.ghidra_headless:
            return "ghidra"
        if self.retdec:
            return "retdec"
        if self.objdump:
            return "objdump"
        if self.dumpbin:
            return "dumpbin"
        return "import"


def detect_tools(refresh: bool = False) -> ToolSet:
    if refresh:
        _MEMO.clear()
    return ToolSet(
        ghidra=find_ghidra(),
        ghidra_headless=ghidra_headless(),
        retdec=find_retdec(),
        objdump=find_objdump(),
        dumpbin=find_dumpbin(),
        msvc=find_msvc(),
    )


# --------------------------------------------------------------------------- #
#  Версии инструментов (для doctor)
# --------------------------------------------------------------------------- #
_SEMVER = re.compile(r"\d+\.\d+(?:\.\d+)?")


def tool_version(argv: List[str], timeout: float = 60) -> str:
    res = util.run(argv, timeout=timeout)
    text = res.text
    m = _SEMVER.search(text)
    if m:
        return m.group(0)
    return text.splitlines()[0].strip()[:60] if text else ""


def ghidra_version(root: Optional[Path]) -> str:
    if not root:
        return ""
    for rel in ("application.properties", "Ghidra/application.properties"):
        f = root / rel
        if f.is_file():
            for line in util.read_text(f, limit=8192).splitlines():
                if line.startswith("application.version"):
                    return line.partition("=")[2].strip()
    return ""


def ghidra_required_jdk(root: Optional[Path]) -> int:
    """Ghidra 12.x собрана под Java 25, 11.x — под 21, 10.x — под 17."""
    match = re.match(r"(\d+)", ghidra_version(root) or "")
    major = int(match.group(1)) if match else 0
    if major >= 12:
        return 25
    if major >= 11:
        return 21
    return 17


def find_java() -> Optional[Tuple[str, int]]:
    """Ищет java и возвращает (путь, мажорная версия)."""
    candidates: List[str] = []
    if os.environ.get("JAVA_HOME"):
        candidates.append(str(Path(os.environ["JAVA_HOME"]) / "bin" / "java.exe"))
    exe = util.which("java", "java.exe")
    if exe:
        candidates.append(exe)
    for pattern in (r"C:\Program Files\Microsoft\jdk-*", r"C:\Program Files\Eclipse Adoptium\jdk-*",
                    r"C:\Program Files\Java\jdk-*", r"C:\Program Files\Amazon Corretto\jdk*"):
        for hit in glob.glob(pattern):
            candidate = Path(hit) / "bin" / "java.exe"
            if candidate.is_file():
                candidates.append(str(candidate))
    for candidate in candidates:
        if not Path(candidate).is_file():
            continue
        res = util.run([candidate, "-version"], timeout=30)
        match = re.search(r'version "(\d+)', res.text)
        if match:
            return candidate, int(match.group(1))
    return None


def python_version() -> str:
    import sys
    return "%d.%d.%d" % sys.version_info[:3]
