"""Разбор ответа локальной модели: NAME/SIGNATURE/SUMMARY/CONFIDENCE/TAGS/CODE.

Парсер намеренно «прощающий»: маленькие локальные модели часто добавляют
markdown-заголовки, лишние пояснения, обрезают закрывающие скобки.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from ..split import mask_code

_FENCE = re.compile(r"```[ \t]*([\w+.\-]*)[ \t]*\r?\n(.*?)```", re.S)
_THINK = re.compile(r"<(think|thinking|reasoning)>.*?</\1>", re.S | re.I)
_REFUSAL = re.compile(
    r"(?i)^\s*(?:извините|к сожалению|я не могу|не могу|i (?:can(?:no|')t|cannot)|"
    r"i'm sorry|sorry,|as an ai)")
_CODE_MARK = re.compile(r"(?im)^[ \t]*(?:#{1,4}[ \t]*)?CODE[ \t]*[:\-][ \t]*$")


@dataclass
class AIAnswer:
    name: str = ""
    signature: str = ""
    summary: str = ""
    confidence: float = 0.0
    tags: List[str] = field(default_factory=list)
    code: str = ""
    notes: str = ""
    ok: bool = False

    def cleaned_name(self, fallback: str) -> str:
        name = (self.name or "").strip().strip("`'\"")
        if not name:
            return fallback
        name = re.sub(r"\s+", "_", name)
        name = re.sub(r"[^\w:~]", "_", name).strip("_")
        if not name or name[0].isdigit():
            return fallback
        return name[:80]


def _field(text: str, name: str) -> str:
    m = re.search(r"(?im)^[ \t]*(?:#{1,4}[ \t]*)?%s[ \t]*[:\-][ \t]*(.*)$" % name, text)
    return m.group(1).strip() if m else ""


def strip_noise(text: str) -> str:
    text = _THINK.sub("", text or "")
    text = text.replace("\x00", "")
    return text.strip()


def _extract_code(text: str) -> str:
    m = _CODE_MARK.search(text)
    tail = text[m.end():] if m else text
    blocks = _FENCE.findall(tail)
    if not blocks:
        blocks = _FENCE.findall(text)
    if blocks:
        block = max(blocks, key=lambda b: len(b[1]))
        return block[1]
    if m:
        return tail.strip()
    if _looks_like_code(text):
        return text.strip()
    return ""


def _looks_like_code(text: str) -> bool:
    if len(text) < 24:
        return False
    if "{" not in text or ";" not in text:
        return False
    prose = sum(1 for line in text.splitlines()
                if line.strip() and not re.search(r"[;{}()=]|^\s*//|^\s*#", line))
    return prose <= max(2, len(text.splitlines()) // 3)


def balance_braces(code: str) -> Tuple[str, bool, bool]:
    """Достраивает недостающие закрывающие скобки. Возвращает (код, изменён, перебор)."""
    masked = mask_code(code)
    depth = 0
    min_depth = 0
    for ch in masked:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            min_depth = min(min_depth, depth)
    changed = False
    if min_depth < 0:
        # лишние закрывающие — режем хвост до баланса
        out = []
        d = 0
        for ch in code:
            if ch == "}":
                if d == 0:
                    continue
                d -= 1
            elif ch == "{":
                d += 1
            out.append(ch)
        code = "".join(out)
        changed = True
        depth = d
    if depth > 0:
        code = code.rstrip() + "\n" + "}" * depth
        changed = True
    return code, changed, min_depth < 0


def parse_answer(text: str, fallback_name: str = "") -> AIAnswer:
    raw = strip_noise(text)
    if not raw:
        return AIAnswer(notes="пустой ответ")

    answer = AIAnswer(
        name=_field(raw, "NAME"),
        signature=_field(raw, "SIGNATURE"),
        summary=_field(raw, "SUMMARY"),
        tags=[],
    )
    conf = _field(raw, "CONFIDENCE")
    if conf:
        m = re.search(r"-?\d+(?:[.,]\d+)?", conf)
        if m:
            try:
                value = float(m.group(0).replace(",", "."))
                if value > 1.0 and value <= 100.0:
                    value /= 100.0
                answer.confidence = max(0.0, min(1.0, value))
            except ValueError:
                pass

    tags = _field(raw, "TAGS")
    if tags:
        answer.tags = [t.strip().strip("#") for t in re.split(r"[,;]+", tags) if t.strip()]

    code = _extract_code(raw)
    if not code.strip():
        if _REFUSAL.search(raw):
            return AIAnswer(name=answer.name, summary=raw[:200], notes="отказ модели", ok=False)
        return AIAnswer(name=answer.name, signature=answer.signature,
                        summary=answer.summary or raw[:200], confidence=answer.confidence,
                        tags=answer.tags, notes="в ответе нет кода", ok=False)

    note_parts: List[str] = []
    if "TODO" in code:
        note_parts.append("в коде есть TODO")
    code, changed, over = balance_braces(code)
    if changed:
        note_parts.append("исправлен баланс скобок")
    if over:
        note_parts.append("в ответе были лишние закрывающие скобки")

    if not _looks_like_code(code):
        return AIAnswer(name=answer.name, signature=answer.signature,
                        summary=answer.summary, confidence=answer.confidence,
                        tags=answer.tags, notes="код выглядит неполным", ok=False)

    answer.code = code.strip()
    answer.notes = "; ".join(note_parts)
    answer.ok = True
    if not answer.summary:
        answer.summary = ""
    return answer


def parse_synthesis(text: str) -> Tuple[str, str]:
    """Возвращает (overview, header)."""
    raw = strip_noise(text)
    overview = ""
    m = re.search(r"(?im)^[ \t]*(?:#{1,4}[ \t]*)?OVERVIEW[ \t]*[:\-][ \t]*(.*)$", raw)
    if m:
        rest = raw[m.end():]
        head_end = re.search(r"(?im)^[ \t]*(?:#{1,4}[ \t]*)?HEADER[ \t]*[:\-]", rest)
        overview = (rest[:head_end.start()] if head_end else rest).strip()
    header = ""
    m = re.search(r"(?im)^[ \t]*(?:#{1,4}[ \t]*)?HEADER[ \t]*[:\-][ \t]*$", raw)
    if m:
        blocks = _FENCE.findall(raw[m.end():])
        if blocks:
            header = max(blocks, key=lambda b: len(b[1]))[1]
        else:
            header = raw[m.end():].strip()
    if not header:
        blocks = _FENCE.findall(raw)
        if blocks:
            header = max(blocks, key=lambda b: len(b[1]))[1]
    return overview.strip(), header.strip()
