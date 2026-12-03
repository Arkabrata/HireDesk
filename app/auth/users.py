"""Console users, password hashing and sign-in sessions.

Passwords are hashed with scrypt (Python standard library) and a per-user salt; plain passwords are never
stored. Sessions are random tokens held in server memory, so a restart signs everyone out. In production, put
users in Postgres and sessions in Redis, or sign in with Google Workspace / Microsoft 365 instead.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from app.storage import JsonStore
from app.tools.roles import Role

SESSION_HOURS = 12
MAX_FAILURES, FAILURE_WINDOW = 5, 15 * 60


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, digest = stored.split("$")
    except ValueError:
        return False
    return hmac.compare_digest(hash_password(password, bytes.fromhex(salt)).split("$")[2], digest)


def password_problem(password: str) -> str | None:
    if len(password) < 8:
        return "Use at least 8 characters."
    if password.lower() in {"password", "admin123", "12345678", "qwerty123"}:
        return "That password is too common."
    return None


@dataclass
class Session:
    token: str
    email: str
    expires: float


class UserStore:
    """Session tokens are signed (HMAC-SHA256), not looked up, so any server instance can check them.
    Ending a user's sessions bumps their session version; signing out revokes that one token here."""

    def __init__(self, store: JsonStore, secret: str | None = None) -> None:
        self.store = store
        self.data: dict[str, Any] = store.load() or {"users": {}}
        self.secret = (secret or secrets.token_urlsafe(32)).encode()
        self.revoked: set[str] = set()
        self.failures: dict[str, list[float]] = defaultdict(list)

    def _save(self) -> None:
        self.store.save(self.data)

    # ---- users ----
    def get(self, email: str) -> dict[str, Any] | None:
        return self.data["users"].get(email.strip().lower())

    def list(self) -> list[dict[str, Any]]:
        return [self.public(u) for u in sorted(self.data["users"].values(), key=lambda u: u["email"])]

    @staticmethod
    def public(u: dict[str, Any]) -> dict[str, Any]:
        return {k: u.get(k) for k in ("email", "name", "role", "active", "created_at", "last_login", "must_change_password")}

    def create(self, email: str, name: str, role: Role, password: str, must_change: bool = False, check: bool = True) -> dict[str, Any]:
        email = email.strip().lower()
        if "@" not in email or "." not in email.split("@")[-1]:
            raise ValueError("Enter a valid email address.")
        if self.get(email):
            raise ValueError("There's already a user with that email.")
        if check and (problem := password_problem(password)):
            raise ValueError(problem)
        user = {"email": email, "name": name.strip() or email.split("@")[0], "role": Role(role).value, "active": True,
                "password": hash_password(password), "must_change_password": must_change,
                "created_at": datetime.now(timezone.utc).isoformat(), "last_login": None}
        self.data["users"][email] = user
        self._save()
        return self.public(user)

    def update(self, email: str, *, role: Role | None = None, active: bool | None = None, name: str | None = None) -> dict[str, Any]:
        u = self.get(email)
        if u is None:
            raise KeyError(email)
        after = {**u, **({"role": Role(role).value} if role is not None else {}), **({"active": active} if active is not None else {})}
        others = [x for x in self.data["users"].values() if x["email"] != u["email"]]
        if not any(x["active"] and x["role"] == Role.hr_admin.value for x in [*others, after]):
            raise ValueError("Keep at least one active HR admin.")  # checked before anything changes
        u.update(role=after["role"], active=after["active"])
        if name is not None:
            u["name"] = name.strip() or u["name"]
        if active is False:
            self.end_sessions(u["email"])
        self._save()
        return self.public(u)

    def set_password(self, email: str, new: str, must_change: bool = False) -> None:
        u = self.get(email)
        if u is None:
            raise KeyError(email)
        if problem := password_problem(new):
            raise ValueError(problem)
        u["password"], u["must_change_password"] = hash_password(new), must_change
        self._save()

    def empty(self) -> bool:
        return not self.data["users"]

    def ensure_admin(self, email: str | None, password: str | None) -> None:
        """First start: create the HR admin from ADMIN_EMAIL / ADMIN_PASSWORD (in .env) if there are no users yet."""
        if self.data["users"] or not email or not password:
            return
        self.create(email, "Admin", Role.hr_admin, password, check=False)

    # ---- sign-in ----
    def _throttled(self, key: str) -> bool:
        now = time.time()
        self.failures[key] = [t for t in self.failures[key] if now - t < FAILURE_WINDOW]
        return len(self.failures[key]) >= MAX_FAILURES

    def sign_in(self, email: str, password: str, client: str) -> Session:
        key = f"{email.strip().lower()}|{client}"
        if self._throttled(key):
            raise PermissionError("Too many attempts. Wait 15 minutes and try again.")
        u = self.get(email)
        if u is None or not u["active"] or not verify_password(password, u["password"]):
            self.failures[key].append(time.time())
            raise ValueError("Email or password is wrong.")
        self.failures.pop(key, None)
        u["last_login"] = datetime.now(timezone.utc).isoformat()
        self._save()
        expires = time.time() + SESSION_HOURS * 3600
        return Session(self._token(u["email"], u.get("session_version", 0), expires), u["email"], expires)

    def _sign(self, payload: str) -> str:
        return hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()

    def _token(self, email: str, version: int, expires: float) -> str:
        payload = base64.urlsafe_b64encode(json.dumps([email, version, int(expires), secrets.token_hex(8)]).encode()).decode()
        return f"{payload}.{self._sign(payload)}"

    def session_user(self, token: str | None) -> dict[str, Any] | None:
        if not token or "." not in token or token in self.revoked:
            return None
        payload, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(sig, self._sign(payload)):
            return None
        try:
            email, version, expires, _ = json.loads(base64.urlsafe_b64decode(payload.encode()))
        except (ValueError, TypeError):
            return None
        if expires < time.time():
            return None
        u = self.get(email)
        if not u or not u["active"] or u.get("session_version", 0) != version:
            return None
        return u

    def sign_out(self, token: str | None) -> None:
        if token:
            self.revoked.add(token)

    def end_sessions(self, email: str) -> None:
        u = self.get(email)
        if u is not None:
            u["session_version"] = u.get("session_version", 0) + 1
            self._save()
