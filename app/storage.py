"""Small JSON document stores. Local files for development; Postgres in production behind the same load/save."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Protocol


class JsonStore(Protocol):
    def load(self) -> Any: ...
    def save(self, data: Any) -> None: ...


class JsonFileStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> Any:
        return json.loads(self.path.read_text()) if self.path.exists() else None

    def save(self, data: Any) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str))
        os.replace(tmp, self.path)


class MemoryJsonStore:
    def __init__(self, data: Any = None) -> None:
        self.data = data

    def load(self) -> Any:
        return json.loads(json.dumps(self.data)) if self.data is not None else None

    def save(self, data: Any) -> None:
        self.data = json.loads(json.dumps(data, default=str))
