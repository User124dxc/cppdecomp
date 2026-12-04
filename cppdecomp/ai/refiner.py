"""Оркестрация «псевдокод -> локальная модель -> восстановленный C++»."""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence, Tuple

from .. import util
from ..config import PROMPT_VERSION, Settings
from ..models import FunctionUnit
from . import heuristic, prompts
from .cache import Cache
from .client import AIError, LocalAIClient
from .parse import AIAnswer, parse_answer, parse_synthesis

ProgressFn = Callable[[int, int, FunctionUnit], None]

_SIG_NAME = re.compile(r"([A-Za-z_~][\w:~]*)\s*\(")


def rename_signature(signature: str, new_name: str) -> str:
    """Подставляет новое имя функции в её сигнатуру (сохраняя квалификатор класса)."""
    if not signature or not new_name:
        return signature
    match = _SIG_NAME.search(signature)
    if not match:
        return signature
    token = match.group(1)
    short = new_name.split("::")[-1]
    replacement = (token.rsplit("::", 1)[0] + "::" + short) if "::" in token else short
    return signature[:match.start(1)] + replacement + signature[match.end(1):]


def apply_renames(units: Sequence[FunctionUnit]) -> int:
    """Гарантирует уникальность имён и переписывает вызовы внутри кода.

    Модели (особенно небольшие) часто переименовывают функцию, но забывают
    вызовы в других функциях. Здесь это делается детерминированно.
    """
    used = {}
    for unit in units:
        name = (unit.new_name or "").strip()
        if not name:
            continue
        if name in used:
            used[name] += 1
            unit.new_name = "%s_%d" % (name, used[name])
        else:
            used[name] = 1

    mapping = {u.name: u.display_name for u in units
               if u.display_name and u.display_name != u.name and u.language != "asm"}
    if not mapping:
        return 0

    changed = 0
    for unit in units:
        if unit.language == "asm" or not unit.refined_body:
            unit.new_signature = rename_signature(unit.new_signature or "", unit.display_name)
            continue
        body = unit.refined_body
        for old, new in mapping.items():
            if old == new:
                continue
            pattern = re.compile(r"(?<![\w:])%s(?![\w:])" % re.escape(old))
            body, count = pattern.subn(new, body)
            if count:
                changed += count
        unit.refined_body = body
        unit.new_signature = rename_signature(unit.new_signature or "", unit.display_name)
    return changed


@dataclass
class ModuleContext:
    name: str = ""
    path: str = ""
    kind: str = ""
    backend: str = ""
    imports: List[str] = field(default_factory=list)
    exports: List[str] = field(default_factory=list)
    prelude: str = ""
    known_functions: List[str] = field(default_factory=list)
    language: str = "c"


def split_body(body: str, max_chars: int) -> List[str]:
    if max_chars <= 0 or len(body) <= max_chars:
        return [body]
    lines = body.splitlines(keepends=True)
    parts: List[str] = []
    current: List[str] = []
    size = 0
    for line in lines:
        if current and size + len(line) > max_chars:
            parts.append("".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line)
    if current:
        parts.append("".join(current))
    return parts or [body]


def merge_answers(answers: Sequence[AIAnswer]) -> AIAnswer:
    if not answers:
        return AIAnswer()
    if len(answers) == 1:
        return answers[0]
    first = answers[0]
    tags: List[str] = []
    for a in answers:
        for t in a.tags:
            if t not in tags:
                tags.append(t)
    code_parts = []
    for i, a in enumerate(answers):
        code_parts.append("// --- часть %d/%d ---\n%s" % (i + 1, len(answers), a.code))
    confidences = [a.confidence for a in answers if a.confidence > 0]
    return AIAnswer(
        name=first.name,
        signature=first.signature,
        summary=first.summary,
        confidence=min(confidences) if confidences else 0.0,
        tags=tags,
        code="\n\n".join(code_parts),
        notes="; ".join(filter(None, [a.notes for a in answers])),
        ok=all(a.ok for a in answers) or any(a.ok for a in answers),
    )


class Refiner:
    def __init__(self, settings: Settings, client: Optional[LocalAIClient] = None,
                 cache: Optional[Cache] = None) -> None:
        self.settings = settings
        self.client = client
        self.cache = cache or Cache(settings.cache_path(), enabled=settings.cache)
        self.system_cache = {}
        self.requests = 0

    @property
    def use_ai(self) -> bool:
        return self.client is not None

    @property
    def model_id(self) -> str:
        if self.client is None:
            return "heuristic"
        return "%s|%s" % (self.client.model or "?", self.client.api)

    # ------------------------------------------------------------------ #
    def refine(self, unit: FunctionUnit, context: ModuleContext) -> None:
        started = time.time()
        try:
            if self.client is None:
                answer = heuristic.heuristic_answer(unit, self.settings.comment_lang)
                self.apply(unit, answer, "heuristic")
            else:
                answers: List[AIAnswer] = []
                cached_flags: List[bool] = []
                parts = split_body(unit.body, self.settings.max_chars)
                for i, part in enumerate(parts):
                    part_info = (i, len(parts)) if len(parts) > 1 else None
                    answer, cached = self._ask(unit, context, part, part_info)
                    answers.append(answer)
                    cached_flags.append(cached)
                merged = merge_answers(answers)
                self.apply(unit, merged, "cache" if all(cached_flags) else "ai")
        except AIError as exc:
            unit.error = str(exc)[:400]
            answer = heuristic.heuristic_answer(unit, self.settings.comment_lang)
            self.apply(unit, answer, "fallback")
            answer.summary = (answer.summary + " Причина: " + unit.error).strip()
            unit.summary = answer.summary
        except Exception as exc:  # pragma: no cover - защитный контур
            unit.error = "%s: %s" % (type(exc).__name__, exc)
            unit.status = "error"
        finally:
            unit.seconds = time.time() - started

    def apply(self, unit: FunctionUnit, answer: AIAnswer, status: str) -> None:
        unit.new_name = answer.cleaned_name(unit.name)
        unit.new_signature = rename_signature((answer.signature or "").strip() or unit.signature,
                                              unit.new_name)
        unit.summary = (answer.summary or "").strip()
        unit.tags = list(answer.tags)
        unit.confidence = float(answer.confidence or 0.0)
        unit.refined_body = answer.code
        unit.status = status

    # ------------------------------------------------------------------ #
    def _ask(self, unit: FunctionUnit, context: ModuleContext, body: str,
             part: Optional[Tuple[int, int]]) -> Tuple[AIAnswer, bool]:
        key = Cache.key({
            "v": PROMPT_VERSION,
            "model": self.model_id,
            "lang": self.settings.comment_lang,
            "language": unit.language,
            "signature": unit.signature,
            "body": util.sha256_text(body),
        })
        hit = self.cache.get(key)
        if hit:
            return AIAnswer(
                name=hit.get("name", ""),
                signature=hit.get("signature", ""),
                summary=hit.get("summary", ""),
                confidence=float(hit.get("confidence") or 0.0),
                tags=list(hit.get("tags") or []),
                code=hit.get("code", ""),
                notes=hit.get("notes", ""),
                ok=True,
            ), True

        system = self._system_prompt(unit.language)
        user = prompts.function_prompt(unit, context, part=part, body=body)
        text = self.client.chat(system, user)  # type: ignore[union-attr]
        self.requests += 1
        answer = parse_answer(text, fallback_name=unit.name)

        if not answer.ok:
            # один корректирующий повтор: маленькие модели часто «забывают» формат
            retry_prompt = (
                user + "\n\n---\nПредыдущий ответ был непригоден: не найден корректный блок "
                "кода. Верни ответ СТРОГО в формате NAME/SIGNATURE/SUMMARY/CONFIDENCE/TAGS/CODE "
                "и только код функции внутри ```cpp ... ``` без пояснений."
            )
            text2 = self.client.chat(system, retry_prompt, temperature=0.0)  # type: ignore[union-attr]
            self.requests += 1
            answer2 = parse_answer(text2, fallback_name=unit.name)
            if answer2.ok:
                answer = answer2

        if answer.ok:
            self.cache.put(key, {
                "name": answer.name,
                "signature": answer.signature,
                "summary": answer.summary,
                "confidence": answer.confidence,
                "tags": answer.tags,
                "code": answer.code,
                "notes": answer.notes,
            })
        return answer, False

    def _system_prompt(self, language: str) -> str:
        key = (language, self.settings.comment_lang)
        if key not in self.system_cache:
            self.system_cache[key] = prompts.system_prompt(language, self.settings.comment_lang)
        return self.system_cache[key]

    # ------------------------------------------------------------------ #
    def refine_many(self, units: Sequence[FunctionUnit], context: ModuleContext,
                    progress: Optional[ProgressFn] = None) -> None:
        total = len(units)
        done = 0
        if not units:
            return
        workers = max(1, min(int(self.settings.concurrency or 1), 8))
        if workers == 1 or not self.use_ai:
            for unit in units:
                self.refine(unit, context)
                done += 1
                if progress:
                    progress(done, total, unit)
            apply_renames(units)
            return

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(self.refine, unit, context): unit for unit in units}
            for future in futures:
                unit = futures[future]
                try:
                    future.result()
                except Exception as exc:  # pragma: no cover
                    unit.status = "error"
                    unit.error = str(exc)
                done += 1
                if progress:
                    progress(done, total, unit)
        apply_renames(units)

    # ------------------------------------------------------------------ #
    def synthesize(self, units: Sequence[FunctionUnit], context: ModuleContext) -> Tuple[str, str]:
        if self.client is None or not units or not self.settings.synthesize:
            return "", ""
        try:
            system = prompts.synthesis_system(self.settings.comment_lang)
            user = prompts.synthesis_prompt(units, context)
            text = self.client.chat(system, user, max_tokens=max(800, self.settings.max_tokens))
            self.requests += 1
            overview, header = parse_synthesis(text)
            if header and len(header) < 40:
                header = ""
            return overview, header
        except AIError as exc:
            util.warn("не удалось получить сводку по модулю: %s", exc)
            return "", ""
        except Exception as exc:  # pragma: no cover
            util.warn("ошибка сводки по модулю: %s", exc)
            return "", ""
