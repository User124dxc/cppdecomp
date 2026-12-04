"""Разбор текста на отдельные функции: псевдокод C/C++, вывод objdump и dumpbin.

Всё построено на маскировании комментариев/строк, чтобы скобки в литералах
не ломали подсчёт вложенности.
"""

from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .models import FunctionUnit

C_KEYWORDS = {
    "if", "else", "for", "while", "switch", "case", "default", "do", "return",
    "sizeof", "new", "delete", "throw", "try", "catch", "goto", "using",
    "namespace", "typedef", "struct", "class", "union", "enum", "template",
    "extern", "static_assert", "decltype", "alignof", "noexcept", "operator",
    "public", "private", "protected", "friend", "inline", "explicit", "virtual",
}


# --------------------------------------------------------------------------- #
#  Маскирование
# --------------------------------------------------------------------------- #
def mask_code(text: str) -> str:
    """Заменяет содержимое комментариев и строк пробелами (длина сохраняется)."""
    out: List[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif ch == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join("\n" if c == "\n" else " " for c in text[i:j]))
            i = j
        elif ch in ("\"", "'"):
            quote = ch
            j = i + 1
            while j < n:
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == quote:
                    j += 1
                    break
                j += 1
            seg_len = j - i
            if seg_len >= 2:
                out.append(quote + " " * (seg_len - 2) + quote)
            else:
                out.append(text[i:j])
            i = j
        else:
            out.append(ch)
            i += 1
    return "".join(out)


# --------------------------------------------------------------------------- #
#  C / C++
# --------------------------------------------------------------------------- #
_FUNC_START = re.compile(
    r"(?m)^[ \t]*(?P<decl>[^\n;{}()]*?)"
    r"(?P<name>[A-Za-z_~][\w:~]*)[ \t]*\("
    r"(?P<params>[^;{}()]*)"
    r"\)[ \t]*(?:const[ \t]*)?(?:noexcept[ \t]*)?(?:override[ \t]*)?(?:final[ \t]*)?"
    r"(?:->[ \t]*[A-Za-z_][\w:<>,*& \t]*)?[ \t]*"
    r"(?:\n[ \t]*)?(?P<brace>\{)"
)

_DECL_REJECT = re.compile(r"(?:=>|\breturn\b|=|,|\.|->|\bnew\b|\(|\)|\bsizeof\b|\bcase\b)\s*$")


def _valid_decl(decl: str, name: str) -> bool:
    """Отсекает вызовы и конструкции, похожие на определения функций."""
    decl = decl.strip()
    if not decl:
        return False
    if _DECL_REJECT.search(decl):
        return False
    if not re.search(r"[A-Za-z_~]", decl):
        return False
    # "auto x" / "return x" и подобное
    if decl.split()[0] in ("return", "case", "goto", "delete", "new", "throw", "else"):
        return False
    return True


def _match_brace(masked: str, start: int, limit: int = 4_000_000) -> int:
    depth = 0
    end = min(len(masked), start + limit)
    for i in range(start, end):
        c = masked[i]
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def _collapse(s: str, limit: int = 240) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


def split_c_functions(text: str, origin: str = "") -> List[FunctionUnit]:
    """Делит псевдокод на функции. Возвращает хотя бы один юнит даже для обрывка."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.strip():
        return []

    masked = mask_code(text)
    units: List[FunctionUnit] = []
    cursor = 0
    prelude_end = -1

    for m in _FUNC_START.finditer(masked):
        start = m.start()
        if start < cursor:
            continue
        name = m.group("name")
        base_name = name.split("::")[-1]
        if base_name in C_KEYWORDS or name in C_KEYWORDS:
            continue
        if not _valid_decl(m.group("decl"), name):
            continue
        brace = m.start("brace")
        end = _match_brace(masked, brace)
        if end < 0:
            continue
        if prelude_end < 0:
            prelude_end = start
        signature = _collapse(text[start:m.start("brace")])
        body = text[start:end + 1]
        if len(body) < 12:
            cursor = end + 1
            continue
        units.append(FunctionUnit(
            name=name,
            signature=signature,
            body=body,
            language="c",
            origin=origin,
            index=len(units),
            meta={"offset": start, "lines": body.count("\n") + 1},
        ))
        cursor = end + 1

    if not units:
        return [FunctionUnit(name="chunk_000", signature="", body=text,
                             language="c", origin=origin, index=0,
                             meta={"fallback": True, "lines": text.count("\n") + 1})]

    prelude = text[:prelude_end].strip() if prelude_end > 0 else ""
    if prelude:
        prelude = prelude[-4000:]
        for u in units:
            u.meta["prelude"] = prelude
    return units


# --------------------------------------------------------------------------- #
#  objdump / llvm-objdump
# --------------------------------------------------------------------------- #
_OBJDUMP_LABEL = re.compile(r"(?m)^([0-9a-fA-F]{4,16})[ \t]+<([^>\n]+)>:[ \t]*$")
_DUMPBIN_INSN = re.compile(r"^\s*([0-9A-Fa-f]{4,16}):\s+(.+)$")
_DUMPBIN_HEADER = re.compile(r"^\s*([0-9A-Fa-f]{4,16})?\s*(.+?):\s*$")


def split_asm_units(text: str, origin: str = "") -> List[FunctionUnit]:
    """Формат `objdump -d`: блоки `0000... <имя>:`."""
    text = text.replace("\r\n", "\n")
    marks = list(_OBJDUMP_LABEL.finditer(text))
    units: List[FunctionUnit] = []
    if not marks:
        return units
    for i, m in enumerate(marks):
        start = m.end()
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = text[start:end].strip("\n")
        name = m.group(2).strip()
        if name.startswith(".text") and " " not in name:
            continue
        if len(body) < 4:
            continue
        units.append(FunctionUnit(
            name=name,
            signature=name,
            body=body,
            language="asm",
            entry="0x%x" % int(m.group(1), 16),
            origin=origin,
            index=len(units),
            meta={"instructions": _count_insns(body)},
        ))
    return units


def _count_insns(body: str) -> int:
    return sum(1 for line in body.splitlines() if _DUMPBIN_INSN.match(line) or re.match(r"^\s+[0-9a-fA-F]+:\s", line))


def split_dumpbin_labelled(text: str, origin: str = "") -> List[FunctionUnit]:
    """Формат `dumpbin /disasm` для .obj: строка `??...Z (подпись):` + инструкции."""
    lines = text.replace("\r\n", "\n").split("\n")
    raw: List[Dict[str, object]] = []
    cur: Optional[Dict[str, object]] = None

    for line in lines:
        stripped = line.rstrip()
        if (stripped and not stripped[0].isspace() and stripped.endswith(":")
                and not stripped.startswith(("Dump of file", "File Type", "COFF", "Summary",
                                             "SECTION", "Raw Data", "Relocation", "  "))):
            header = stripped[:-1]
            mangled, demangled = header, ""
            if " (" in header:
                mangled, rest = header.split(" (", 1)
                demangled = rest[:-1] if rest.endswith(")") else rest
            cur = {"name": mangled.strip(), "demangled": demangled.strip(), "lines": []}
            raw.append(cur)
            continue
        if cur is not None:
            mm = _DUMPBIN_INSN.match(line)
            if mm:
                cur["lines"].append("%s: %s" % (mm.group(1).lower(), mm.group(2).strip()))  # type: ignore[union-attr]

    units: List[FunctionUnit] = []
    for item in raw:
        body = "\n".join(item["lines"])  # type: ignore[arg-type]
        if _count_insns(body) < 2:
            continue
        name = str(item["name"])
        units.append(FunctionUnit(
            name=name,
            signature=str(item["demangled"]) or name,
            body=body,
            language="asm",
            origin=origin,
            index=len(units),
            meta={"instructions": _count_insns(body)},
        ))
    return units


def split_dumpbin_addresses(
    text: str,
    ranges: Sequence[Tuple[int, int]],
    origin: str = "",
    symbols: Optional[Dict[int, str]] = None,
) -> List[FunctionUnit]:
    """Формат `dumpbin /disasm` для PE без символов: режем по диапазонам .pdata."""
    text = text.replace("\r\n", "\n")
    buckets: Dict[int, List[str]] = {}
    stray: List[str] = []

    for line in text.split("\n"):
        mm = _DUMPBIN_INSN.match(line)
        if not mm:
            continue
        addr = int(mm.group(1), 16)
        insn = "%X: %s" % (addr, mm.group(2).strip())
        placed = False
        for idx, (begin, end) in enumerate(ranges):
            if begin <= addr < end:
                buckets.setdefault(idx, []).append(insn)
                placed = True
                break
        if not placed:
            stray.append(insn)

    units: List[FunctionUnit] = []
    for idx, (begin, end) in enumerate(ranges):
        body = "\n".join(buckets.get(idx, []))
        if _count_insns(body) < 2:
            continue
        name = (symbols or {}).get(begin) or "sub_%X" % begin
        units.append(FunctionUnit(
            name=name,
            signature=name,
            body=_trim_asm_tail(body),
            language="asm",
            entry="0x%X" % begin,
            origin=origin,
            index=len(units),
            meta={"instructions": _count_insns(body), "range": [hex(begin), hex(end)]},
        ))

    if not units and stray:
        units.append(FunctionUnit(
            name="sub_%X" % _first_addr(stray),
            signature="",
            body="\n".join(stray),
            language="asm",
            origin=origin,
            index=0,
            meta={"instructions": len(stray), "fallback": True},
        ))
    return units


def _first_addr(lines: Sequence[str]) -> int:
    try:
        return int(lines[0].split(":", 1)[0], 16)
    except (ValueError, IndexError):
        return 0


def _trim_asm_tail(body: str, keep_empty: int = 0) -> str:
    lines = body.split("\n")
    while lines and re.search(r":\s*(int\s+3|nop)\s*$", lines[-1]):
        lines.pop()
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  Разное
# --------------------------------------------------------------------------- #
def dedupe(units: Iterable[FunctionUnit]) -> List[FunctionUnit]:
    seen: Dict[str, int] = {}
    out: List[FunctionUnit] = []
    for u in units:
        key = u.name
        if key in seen:
            seen[key] += 1
            u.name = "%s_%d" % (key, seen[key])
        else:
            seen[key] = 1
        u.index = len(out)
        out.append(u)
    return out


def reindex(units: List[FunctionUnit]) -> List[FunctionUnit]:
    for i, u in enumerate(units):
        u.index = i
    return units
