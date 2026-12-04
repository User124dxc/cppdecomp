"""Эвристический «рефайнер»: работает без модели.

Не претендует на качество LLM, но даёт осмысленный результат, когда локальный ИИ
не установлен: чистит типы Ghidra, переименовывает FUN_xxxx по смыслу вызовов,
добавляет шапку-комментарий и собирает описание.
"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

from ..models import FunctionUnit
from .parse import AIAnswer

# порядок важен: более специфичные правила выше
_PURPOSE_RULES: List[Tuple[Tuple[str, ...], str, str, str]] = [
    (("regopenkey", "regsetvalue", "regqueryvalue", "regcreatekey", "regclosekey"),
     "registry", "win32", "работа с реестром Windows"),
    (("crypt", "bcrypt", "aes", "sha256", "sha1", "md5", "rc4"),
     "crypto", "crypto", "криптографические операции"),
    (("socket", "wsastartup", "winhttp", "wininet", "sendto", "recvfrom", "gethostbyname"),
     "net", "network", "сетевое взаимодействие"),
    (("createfile", "readfile", "writefile", "fopen", "fwrite", "fread", "fclose",
      "deletefile", "movefile"),
     "file", "io", "работа с файлами"),
    (("getmodulehandle", "getprocaddress", "loadlibrary", "freelibrary"),
     "module", "win32", "загрузка модулей и поиск экспортов"),
    (("createthread", "waitforsingleobject", "entercriticalsection", "mutex"),
     "thread", "threading", "многопоточность и синхронизация"),
    (("gettickcount", "queryperformancecounter", "timegettime", "sleep"),
     "timing", "time", "работа со временем"),
    (("printf", "fprintf", "puts", "cout", "cerr", "messagebox", "outputdebugstring"),
     "print", "log", "вывод сообщений и логирование"),
    (("malloc", "calloc", "realloc", "operator new", "heapalloc", "virtualalloc"),
     "alloc", "memory", "выделение памяти"),
    (("operator delete", "heapfree", "virtualfree"),
     "release", "memory", "освобождение ресурсов"),
    (("memcpy", "memmove", "strcpy", "strncpy", "std::copy"),
     "copy", "memory", "копирование данных"),
    (("strcmp", "strncmp", "memcmp", "std::find"),
     "compare", "compare", "сравнение данных"),
    (("atoi", "atof", "strtol", "sscanf", "scanf", "stoi", "stod", "getline"),
     "parse", "parsing", "разбор входных данных"),
]

_TYPE_MAP: List[Tuple[str, str]] = [
    (r"\bundefined8\b", "uint64_t"),
    (r"\bundefined6\b", "uint64_t"),
    (r"\bundefined4\b", "uint32_t"),
    (r"\bundefined3\b", "uint32_t"),
    (r"\bundefined2\b", "uint16_t"),
    (r"\bundefined1\b", "uint8_t"),
    (r"\bundefined\b", "uint8_t"),
    (r"\bunsigned __int64\b", "uint64_t"),
    (r"\bunsigned __int32\b", "uint32_t"),
    (r"\bunsigned __int16\b", "uint16_t"),
    (r"\bunsigned __int8\b", "uint8_t"),
    (r"\b__int64\b", "int64_t"),
    (r"\b__int32\b", "int32_t"),
    (r"\b__int16\b", "int16_t"),
    (r"\b__int8\b", "int8_t"),
    (r"\buint64\b", "uint64_t"),
    (r"\buint32\b", "uint32_t"),
    (r"\buint16\b", "uint16_t"),
    (r"\buint8\b", "uint8_t"),
    (r"\bulonglong\b", "uint64_t"),
    (r"\blonglong\b", "int64_t"),
    (r"\bulong\b", "unsigned long"),
    (r"\buint\b", "unsigned int"),
    (r"\bushort\b", "unsigned short"),
    (r"\bdword\b", "uint32_t"),
    (r"\bqword\b", "uint64_t"),
    (r"\bword\b", "uint16_t"),
    (r"\bbyte\b", "uint8_t"),
    (r"\bcode \*\b", "void (*"),
    (r"\bcode\b", "void"),
]

_OFFSET_DEREF = re.compile(
    r"\*\(\s*(?:unsigned\s+)?(?:[A-Za-z_]\w*\s+\*+|"
    r"(?:u?int(?:8|16|32|64)_t|int|long|short|char|float|double|void))\s*\*?\s*\)"
    r"\s*\(\s*([A-Za-z_]\w*)\s*\+\s*(0x[0-9A-Fa-f]+|\d+)\s*\)"
)

_STRING = re.compile(r'"([^"\\\n]{4,80})"')
_CALL_NAME = re.compile(r"\b((?:FUN|sub|thunk)_[0-9A-Fa-f]+)\b")


def _purpose(unit: FunctionUnit) -> Tuple[str, str, str]:
    haystack = (unit.body or "").lower()
    if unit.meta.get("calls"):
        haystack += " " + " ".join(str(c).lower() for c in unit.meta["calls"])
    for markers, prefix, tag, desc in _PURPOSE_RULES:
        if any(m in haystack for m in markers):
            return prefix, tag, desc
    return "fn", "", "назначение не очевидно"


_MEANINGLESS = re.compile(r"^(?:FUN|sub|thunk|loc|j_|nullsub)_[0-9A-Fa-f]+$")


def _suffix(unit: FunctionUnit) -> str:
    m = re.search(r"(?:FUN|sub|thunk|loc)_([0-9A-Fa-f]+)", unit.name or "")
    if m:
        return m.group(1).lower()
    if unit.entry:
        digits = re.sub(r"[^0-9A-Fa-f]", "", unit.entry)
        if digits:
            return digits[-6:].lower()
    return "%03d" % unit.index


def heuristic_name(unit: FunctionUnit) -> str:
    """Осмысленные имена не ломаем: переименовываем только FUN_/sub_/loc_."""
    prefix, _, _ = _purpose(unit)
    name = (unit.name or "").strip()
    if _MEANINGLESS.match(name):
        return "%s_%s" % (prefix, _suffix(unit))
    if not name:
        return "%s_%03d" % (prefix, unit.index)
    return name


def clean_types(code: str) -> str:
    for pattern, repl in _TYPE_MAP:
        code = re.sub(pattern, repl, code)
    return code


def lift_offsets(code: str) -> str:
    """*(int *)(p + 0x10) -> p->field_0x10 (только простые случаи)."""
    def repl(match: re.Match) -> str:
        base, offset = match.group(1), match.group(2)
        field = "field_" + offset if offset.lower().startswith("0x") else "field_%#x" % int(offset)
        return "%s->%s" % (base, field)

    return _OFFSET_DEREF.sub(repl, code)


def tidy(code: str) -> str:
    lines = [ln.rstrip() for ln in code.replace("\r\n", "\n").split("\n")]
    out: List[str] = []
    blank = 0
    for ln in lines:
        if not ln.strip():
            blank += 1
            if blank > 1:
                continue
        else:
            blank = 0
        out.append(ln)
    return "\n".join(out).strip()


def guess_summary(unit: FunctionUnit, desc: str) -> str:
    calls = [str(c) for c in (unit.meta.get("calls") or [])][:4]
    strings = [s for s in _STRING.findall(unit.body or "")][:2]
    first = desc[:1].upper() + desc[1:]
    parts = ["%s." % first]
    if calls:
        parts.append("Вызывает: %s." % ", ".join(calls))
    if strings:
        parts.append("Строки: %s." % ", ".join('"%s"' % s for s in strings))
    if not calls and not strings:
        parts.append("Точное назначение требует анализа с помощью ИИ.")
    return " ".join(parts)


_INCLUDE_RULES = [
    (r"\b(strlen|strcmp|strncmp|strncpy|strcpy|memcpy|memmove|memset|strchr)\s*\(", "#include <cstring>"),
    (r"\b(printf|fprintf|snprintf|sprintf|fopen|fgets|fclose|puts|fread|fwrite)\s*\(", "#include <cstdio>"),
    (r"\b(malloc|calloc|realloc|free|strtol|atoi|exit)\s*\(", "#include <cstdlib>"),
]


def _includes_for(body: str) -> List[str]:
    includes = ["#include <cstdint>"]
    for pattern, include in _INCLUDE_RULES:
        if re.search(pattern, body) and include not in includes:
            includes.append(include)
    return includes


def heuristic_answer(unit: FunctionUnit, comment_lang: str = "ru") -> AIAnswer:
    prefix, tag, desc = _purpose(unit)
    new_name = heuristic_name(unit)
    tags = ["heuristic"] + ([tag] if tag else [])

    if unit.language == "asm":
        body = tidy(unit.body or "")
        code = ("// %s -> %s (эвристика, ассемблер)\n"
                "// %s\n"
                "// ВНИМАНИЕ: код не восстановлен в C++ — нужна модель ИИ.\n"
                "/*\n%s\n*/\n") % (unit.name, new_name, guess_summary(unit, desc), body)
    else:
        # Подъём смещений до полей структур оставлен модели: эвристика не знает,
        # является ли база указателем, и легко ломает компилируемость.
        body = tidy(clean_types(unit.body or ""))
        includes = "\n".join(_includes_for(body))
        code = ("%s\n\n// %s -> %s (эвристика без ИИ)\n"
                "// %s\n"
                "// Автоматическая чистка типов Ghidra/RetDec; логика не изменялась.\n%s") % (
            includes, unit.name, new_name, guess_summary(unit, desc), body)

    return AIAnswer(
        name=new_name,
        signature=clean_types(unit.signature or ""),
        summary=guess_summary(unit, desc),
        confidence=0.3,
        tags=tags,
        code=code,
        notes="эвристика",
        ok=True,
    )


def suggest_name(unit: FunctionUnit) -> str:
    return heuristic_name(unit)
