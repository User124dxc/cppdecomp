"""Кэш ответов модели: позволяет возобновлять прерванный прогон и не платить
временем за повторную обработку тех же функций.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, Optional

from .. import util


class Cache:
    def __init__(self, root: Path, enabled: bool = True) -> None:
        self.root = Path(root)
        self.enabled = bool(enabled)
        self.hits = 0
        self.misses = 0
        if self.enabled:
            util.ensure_dir(self.root)

    @staticmethod
    def key(payload: Dict[str, Any]) -> str:
        blob = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()[:32]

    def _path(self, key: str) -> Path:
        return self.root / (key[:2] + "_" + key + ".json")

    def get(self, key: str) -> Optional[Dict[str, Any]]:
        if not self.enabled:
            return None
        data = util.read_json(self._path(key))
        if isinstance(data, dict) and data.get("code"):
            self.hits += 1
            return data
        self.misses += 1
        return None

    def put(self, key: str, payload: Dict[str, Any]) -> None:
        if not self.enabled:
            return
        try:
            util.write_json(self._path(key), payload)
        except OSError:
            pass

    def stats(self) -> Dict[str, int]:
        return {"hits": self.hits, "misses": self.misses}
