"""Слой локального ИИ: HTTP-клиент, промпты, разбор ответа, эвристический резерв."""

from .client import AIError, AIInfo, LocalAIClient
from .parse import AIAnswer, parse_answer

__all__ = ["AIError", "AIInfo", "LocalAIClient", "AIAnswer", "parse_answer"]
