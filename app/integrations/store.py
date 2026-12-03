"""Where integration credentials live on the server.

LocalSecretStore keeps them in .secrets/integrations.json, readable only by the server's user
(chmod 600, git-ignored). For local development only. In production, store them in Google Secret
Manager (one secret per integration) behind the same get/put/delete interface.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Protocol


class SecretStore(Protocol):
    def get(self, name: str) -> dict[str, Any] | None: ...
    def put(self, name: str, value: dict[str, Any]) -> None: ...
    def delete(self, name: str) -> None: ...


class LocalSecretStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text() or "{}")

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        # Create with owner-only permissions before writing any secret into it.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, self.path)
        os.chmod(self.path, 0o600)

    def get(self, name: str) -> dict[str, Any] | None:
        return self._read().get(name)

    def put(self, name: str, value: dict[str, Any]) -> None:
        data = self._read()
        data[name] = value
        self._write(data)

    def delete(self, name: str) -> None:
        data = self._read()
        if data.pop(name, None) is not None:
            self._write(data)


class MemorySecretStore:
    """For tests."""

    def __init__(self) -> None:
        self._data: dict[str, dict[str, Any]] = {}

    def get(self, name: str) -> dict[str, Any] | None:
        return self._data.get(name)

    def put(self, name: str, value: dict[str, Any]) -> None:
        self._data[name] = dict(value)

    def delete(self, name: str) -> None:
        self._data.pop(name, None)
