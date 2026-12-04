"""Промпты для локальной модели. Отдельный модуль — чтобы их было легко править."""

from __future__ import annotations

from typing import Any, List, Optional, Sequence

LANG_NAMES = {"ru": "русском", "en": "английском", "de": "немецком", "uk": "украинском"}
LANG_NAMES_SHORT = {"ru": "русский", "en": "english", "de": "deutsch", "uk": "українська"}

ANSWER_FORMAT = """NAME: <имя_функции>
SIGNATURE: <полная сигнатура одной строкой>
SUMMARY: <1-2 предложения о назначении функции>
CONFIDENCE: <число от 0.0 до 1.0>
TAGS: <теги через запятую или пусто>
CODE:
```cpp
<итоговый код функции>
```"""

_SYSTEM_C = """Ты — старший инженер по реверс-инжинирингу C++. На вход даётся псевдокод функции,
полученный декомпилятором (Ghidra/RetDec), либо дизассемблер. Нужно восстановить
аккуратный, читаемый C++17, эквивалентный по поведению исходному коду.

Обязательные правила:
1. Не меняй логику: не удаляй ветвления, проверки, вызовы и побочные эффекты.
2. Дай функции осмысленное имя и переименуй локальные переменные в snake_case.
3. Восстанови типы через <cstdint>: int32_t, uint32_t, int64_t, uint64_t, size_t, intptr_t, bool.
   Вместо /* undefined4 */ используй подходящий по смыслу тип.
4. Смещения вида *(int *)(param_1 + 0x10) превращай в поля структуры:
   объяви struct рядом и обращайся param_1->field_0x10.
5. Комментарии — на {lang} языке: краткое описание в начале функции и пояснения
   к неочевидным местам. Комментарии должны быть короткими и по делу.
6. Если точное восстановление невозможно, поставь // TODO: <что именно неясно>
   и снизь CONFIDENCE.
7. Разрешены только #include: <cstdint>, <cstddef>, <cstring>, <cstdio>, <cstdlib>,
   <string>, <vector>, <memory>, <utility>. Не тяни Windows.h и прочие тяжёлые заголовки.
8. Никаких примеров вызова, никакого main, никаких пояснений вне формата.

Формат ответа строго такой (без markdown-заголовков вокруг полей):
""" + ANSWER_FORMAT

_SYSTEM_ASM = """Ты — старший инженер по реверс-инжинирингу. На вход даётся дизассемблер функции
(x86/x64). Восстанови по нему эквивалентный C++17 код.

Обязательные правила:
1. Учитывай ABI. Win64: аргументы rcx, rdx, r8, r9, возврат rax, теневое пространство стека.
   SysV x64: rdi, rsi, rdx, rcx, r8, r9, возврат rax. x86: стек, eax.
2. Восстанавливай ТОЛЬКО то, что следует из инструкций: не выдумывай логику.
3. Имена функций и переменных — осмысленные; типы — через <cstdint>.
4. Вызовы по адресам оформляй как комментарий // call sub_401000 (адрес) и вызывай
   подходящую по смыслу функцию-заглушку, если имя неизвестно.
5. Комментарии — на {lang} языке, коротко.
6. Если функция не восстанавливается достоверно, верни минимальный каркас,
   отметь // TODO и низкий CONFIDENCE.

Формат ответа строго такой:
""" + ANSWER_FORMAT

_FENCE = {"c": "c", "asm": "asm"}


def system_prompt(language: str, comment_lang: str) -> str:
    lang = LANG_NAMES.get(comment_lang, LANG_NAMES["ru"])
    if language == "asm":
        return _SYSTEM_ASM.format(lang=lang)
    return _SYSTEM_C.format(lang=lang)


def _context_block(context: Any, unit: Any, max_calls: int = 40) -> str:
    lines: List[str] = []
    calls = unit.meta.get("calls") or []
    if calls:
        shown = ", ".join(str(c) for c in calls[:max_calls])
        lines.append("Функция вызывает: %s" % shown)
    imports = getattr(context, "imports", None) or []
    if imports:
        shown = ", ".join(imports[:max_calls])
        lines.append("Модуль импортирует: %s" % shown)
    exports = getattr(context, "exports", None) or []
    if exports:
        lines.append("Модуль экспортирует: %s" % ", ".join(exports[:20]))
    known = getattr(context, "known_functions", None) or []
    if known:
        lines.append("Другие функции модуля (для единообразия имён): %s" %
                     ", ".join(known[:80]))
    if not lines:
        return ""
    return "Контекст модуля:\n" + "\n".join("- " + ln for ln in lines)


def function_prompt(unit: Any, context: Any, part: Optional[tuple] = None,
                    body: Optional[str] = None) -> str:
    body = unit.body if body is None else body
    kind = getattr(context, "kind", "") or "?"
    backend = getattr(context, "backend", "") or "?"
    parts: List[str] = [
        "Файл: %s (%s, бэкенд: %s)" % (getattr(context, "name", "?"), kind, backend),
        "Функция: %s%s" % (unit.name, (" (адрес %s)" % unit.entry) if unit.entry else ""),
    ]
    if unit.signature:
        parts.append("Оригинальная сигнатура: %s" % unit.signature)
    if part is not None:
        parts.append("Это часть %d из %d одной большой функции. Верни только код этой "
                     "части (без сигнатуры функции и без лишних закрывающих скобок "
                     "внешнего блока)." % (part[0] + 1, part[1]))

    prelude = unit.meta.get("prelude") or getattr(context, "prelude", "")
    if prelude:
        parts.append("Объявления из начала файла (для понимания типов):\n%s" % str(prelude)[-2000:])

    ctx = _context_block(context, unit)
    if ctx:
        parts.append(ctx)

    fence = _FENCE.get(unit.language, "c")
    parts.append("Исходный код (%s):\n```%s\n%s\n```" % (fence, fence, body))
    parts.append("Верни ответ строго в формате NAME/SIGNATURE/SUMMARY/CONFIDENCE/TAGS/CODE.")
    return "\n\n".join(parts)


def synthesis_prompt(units: Sequence[Any], context: Any, max_units: int = 120) -> str:
    lines: List[str] = []
    for u in list(units)[:max_units]:
        sig = u.effective_signature or u.name
        summary = u.summary or ""
        lines.append("- %s :: %s" % (sig, summary) if summary else "- %s" % sig)
    imports = getattr(context, "imports", None) or []
    head = [
        "Модуль: %s (%s, бэкенд %s)." % (getattr(context, "name", "?"),
                                         getattr(context, "kind", "?"),
                                         getattr(context, "backend", "?")),
    ]
    if imports:
        head.append("Импортируемые API: %s" % ", ".join(imports[:60]))
    exports = getattr(context, "exports", None) or []
    if exports:
        head.append("Экспортируемые символы: %s" % ", ".join(exports[:40]))
    head.append("Восстановленные функции (%d):" % len(units))
    head.extend(lines)
    head.append(
        "\nСоставь описание модуля и заголовочный файл.\n"
        "Ответ строго в формате:\n"
        "OVERVIEW:\n<5-10 предложений: назначение модуля, ключевые сценарии, "
        "работа с файлами/сетью/реестром>\n"
        "HEADER:\n```cpp\n<заголовочный файл: #pragma once, объявления функций "
        "с краткими комментариями, без реализаций>\n```")
    return "\n".join(head)


def synthesis_system(comment_lang: str) -> str:
    lang = LANG_NAMES.get(comment_lang, LANG_NAMES["ru"])
    return ("Ты — архитектор ПО и реверс-инженер. По списку восстановленных функций "
            "модуля опиши его назначение и собери корректный заголовочный файл C++. "
            "Комментарии — на %s языке. Не выдумывай функций, которых нет в списке." % lang)
