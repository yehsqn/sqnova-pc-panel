"""User accounts, sessions, PC ownership and link codes for the shared relay."""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import time
import uuid
from collections import defaultdict, deque
from typing import Any

try:
    from relay.db import Database, is_unique_violation
except ImportError:  # pragma: no cover - running the file directly
    from db import Database, is_unique_violation  # type: ignore[no-redef]

SESSION_COOKIE = "sq_session"
SESSION_TTL_SECONDS = 365 * 24 * 3600
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_LEN = 128
LINK_CODE_TTL_SECONDS = 600
_LINK_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]+\.[^@\s]{2,}$")

# scrypt cost: 16 MiB of memory per hash, ~50 ms on a small server.
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1


class AccountError(ValueError):
    """User-facing validation error (message is shown as-is)."""


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def validate_credentials(email: str, password: str) -> str:
    clean = normalize_email(email)
    if len(clean) > 254 or not _EMAIL_RE.match(clean):
        raise AccountError("Geçerli bir e-posta adresi girin.")
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LEN:
        raise AccountError(f"Şifre en az {MIN_PASSWORD_LEN} karakter olmalı.")
    if len(password) > MAX_PASSWORD_LEN:
        raise AccountError("Şifre çok uzun.")
    return clean


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, hash_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        expected = base64.b64decode(hash_b64)
        digest = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt_b64),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
        return hmac.compare_digest(digest, expected)
    except Exception:
        return False


_DUMMY_HASH = hash_password(secrets.token_urlsafe(16))


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_link_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())


class RateLimiter:
    """Sliding-window failure counter per key (IP, e-mail, user)."""

    def __init__(self, max_failures: int, window_seconds: float) -> None:
        self.max_failures = max_failures
        self.window = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def _prune(self, key: str, now: float) -> deque[float]:
        q = self._hits[key]
        while q and now - q[0] > self.window:
            q.popleft()
        return q

    def retry_after(self, *keys: str) -> int:
        now = time.monotonic()
        worst = 0.0
        for key in keys:
            q = self._prune(key, now)
            if len(q) >= self.max_failures:
                worst = max(worst, self.window - (now - q[0]))
        return int(worst) + 1 if worst > 0 else 0

    def fail(self, *keys: str) -> None:
        now = time.monotonic()
        for key in keys:
            self._prune(key, now).append(now)

    def reset(self, *keys: str) -> None:
        for key in keys:
            self._hits.pop(key, None)


class AccountService:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._session_cache: dict[str, tuple[float, dict[str, Any] | None]] = {}
        self._link_codes: dict[str, tuple[str, float]] = {}
        self.login_limiter = RateLimiter(10, 15 * 60)
        self.link_limiter = RateLimiter(10, 10 * 60)

    async def init(self) -> None:
        await self.db.init()

    # -- users ------------------------------------------------------------
    async def register(self, email: str, password: str) -> dict[str, Any]:
        clean = validate_credentials(email, password)
        if await self.db.fetchone("SELECT id FROM users WHERE email = ?", clean):
            raise AccountError("Bu e-posta ile zaten bir hesap var. Giriş yapın.")
        user_id = uuid.uuid4().hex
        try:
            await self.db.execute(
                "INSERT INTO users (id, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                user_id,
                clean,
                hash_password(password),
                int(time.time()),
            )
        except Exception as exc:
            if is_unique_violation(exc):
                raise AccountError("Bu e-posta ile zaten bir hesap var. Giriş yapın.") from exc
            raise
        return {"id": user_id, "email": clean}

    async def authenticate(self, email: str, password: str) -> dict[str, Any] | None:
        clean = normalize_email(email)
        row = await self.db.fetchone("SELECT id, email, password_hash FROM users WHERE email = ?", clean)
        if row is None:
            verify_password(password or "", _DUMMY_HASH)  # same timing whether or not the e-mail exists
            return None
        if not verify_password(password or "", row[2]):
            return None
        return {"id": row[0], "email": row[1]}

    # -- sessions ---------------------------------------------------------
    async def create_session(self, user_id: str, user_agent: str = "") -> str:
        token = secrets.token_urlsafe(32)
        now = int(time.time())
        await self.db.execute(
            "INSERT INTO sessions (token_hash, user_id, user_agent, created_at, last_seen_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            token_hash(token),
            user_id,
            (user_agent or "")[:300],
            now,
            now,
            now + SESSION_TTL_SECONDS,
        )
        return token

    async def resolve_session(self, token: str | None) -> dict[str, Any] | None:
        if not token or len(token) > 200:
            return None
        th = token_hash(token)
        now = time.monotonic()
        cached = self._session_cache.get(th)
        if cached is not None and now - cached[0] < 60.0:
            return cached[1]
        row = await self.db.fetchone(
            "SELECT u.id, u.email, s.expires_at, s.last_seen_at FROM sessions s"
            " JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
            th,
        )
        user: dict[str, Any] | None = None
        wall = int(time.time())
        if row is not None and int(row[2]) > wall:
            user = {"id": row[0], "email": row[1]}
            if wall - int(row[3]) > 3600:
                await self.db.execute("UPDATE sessions SET last_seen_at = ? WHERE token_hash = ?", wall, th)
        if len(self._session_cache) > 5000:
            self._session_cache.clear()
        self._session_cache[th] = (now, user)
        return user

    async def delete_session(self, token: str | None) -> None:
        if not token:
            return
        th = token_hash(token)
        self._session_cache.pop(th, None)
        await self.db.execute("DELETE FROM sessions WHERE token_hash = ?", th)

    # -- PCs --------------------------------------------------------------
    async def pc_owner(self, pc_id: str) -> dict[str, Any] | None:
        row = await self.db.fetchone(
            "SELECT u.id, u.email FROM pcs p JOIN users u ON u.id = p.owner_id WHERE p.pc_id = ?", pc_id
        )
        return {"id": row[0], "email": row[1]} if row else None

    async def list_pcs(self, user_id: str) -> list[dict[str, Any]]:
        rows = await self.db.fetchall(
            "SELECT pc_id, name, created_at, last_seen_at FROM pcs WHERE owner_id = ? ORDER BY created_at", user_id
        )
        return [{"pc_id": r[0], "name": r[1], "created_at": int(r[2]), "last_seen_at": int(r[3])} for r in rows]

    async def touch_pc(self, pc_id: str, name: str | None = None) -> None:
        if name:
            await self.db.execute(
                "UPDATE pcs SET last_seen_at = ?, name = ? WHERE pc_id = ?", int(time.time()), name[:80], pc_id
            )
        else:
            await self.db.execute("UPDATE pcs SET last_seen_at = ? WHERE pc_id = ?", int(time.time()), pc_id)

    async def rename_pc(self, user_id: str, pc_id: str, name: str) -> bool:
        clean = (name or "").strip()[:80]
        if not clean:
            raise AccountError("Bilgisayar adı boş olamaz.")
        n = await self.db.execute("UPDATE pcs SET name = ? WHERE pc_id = ? AND owner_id = ?", clean, pc_id, user_id)
        return bool(n)

    async def unlink_pc(self, pc_id: str, user_id: str | None = None) -> bool:
        if user_id is None:
            n = await self.db.execute("DELETE FROM pcs WHERE pc_id = ?", pc_id)
        else:
            n = await self.db.execute("DELETE FROM pcs WHERE pc_id = ? AND owner_id = ?", pc_id, user_id)
        return bool(n)

    # -- link codes ---------------------------------------------------------
    def new_link_code(self, pc_id: str) -> str:
        now = time.monotonic()
        for code, (_, exp) in list(self._link_codes.items()):
            if exp <= now or self._link_codes[code][0] == pc_id:
                self._link_codes.pop(code, None)
        while True:
            raw = "".join(secrets.choice(_LINK_ALPHABET) for _ in range(6))
            if raw not in self._link_codes:
                break
        self._link_codes[raw] = (pc_id, now + LINK_CODE_TTL_SECONDS)
        return f"{raw[:3]}-{raw[3:]}"

    def peek_link_code(self, code: str) -> str | None:
        entry = self._link_codes.get(normalize_link_code(code))
        return entry[0] if entry is not None and entry[1] > time.monotonic() else None

    async def redeem_link_code(self, user_id: str, code: str, name: str = "") -> str:
        """Bind the PC behind `code` to `user_id`. Returns the pc_id."""
        raw = normalize_link_code(code)
        entry = self._link_codes.get(raw)
        if entry is None or entry[1] <= time.monotonic():
            self._link_codes.pop(raw, None)
            raise AccountError("Kod geçersiz veya süresi dolmuş. PC'deki kodu yenileyip tekrar deneyin.")
        pc_id = entry[0]
        owner = await self.pc_owner(pc_id)
        if owner is not None and owner["id"] != user_id:
            raise AccountError("Bu bilgisayar başka bir hesaba bağlı. Önce PC'den hesap bağlantısını kaldırın.")
        now = int(time.time())
        if owner is None:
            await self.db.execute(
                "INSERT INTO pcs (pc_id, owner_id, name, created_at, last_seen_at) VALUES (?, ?, ?, ?, ?)",
                pc_id,
                user_id,
                (name or "").strip()[:80],
                now,
                now,
            )
        elif name:
            await self.db.execute("UPDATE pcs SET name = ? WHERE pc_id = ?", name.strip()[:80], pc_id)
        self._link_codes.pop(raw, None)
        return pc_id
