"""Authentication, HMAC session tokens, and brute-force rate limiting."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass

from fastapi import HTTPException, Request, WebSocket, status

SESSION_COOKIE_NAME = "pc_panel_session"
# Set only by the PC's own relay bridge (modules/relay_client.py) on loopback requests.
RELAY_USER_HEADER = "x-sqnova-relay-user"
RELAY_AUTH_HEADER = "x-sqnova-relay-auth"
ACCOUNT_DEVICE_ID = "account"
_LOOPBACK_HOSTS = ("127.0.0.1", "::1")


@dataclass
class RateLimitState:
    attempts: int = 0
    locked_until: float = 0.0


class AuthManager:
    """Handles PIN verification, rate limiting, and signed session tokens."""

    def __init__(self, pin: str, secret_key: str, session_ttl_seconds: int = 31536000) -> None:
        self._pin = str(pin)
        self._secret = secret_key.encode("utf-8")
        self._ttl = session_ttl_seconds
        self._failures: dict[str, RateLimitState] = defaultdict(RateLimitState)
        self.max_attempts = 5
        self.lockout_seconds = 60
        # IP-independent ceiling: per-IP limits alone can be dodged by rotating
        # addresses, so too many failures overall pause PIN logins for everyone.
        # Existing sessions and QR pairing keep working during the pause.
        self.global_max_failures = 30
        self.global_window_seconds = 600
        self.global_lockout_seconds = 300
        self._global_failures: deque[float] = deque()
        self._global_locked_until = 0.0
        # Per-process secret shared with the relay bridge; never written to disk.
        self.relay_auth_secret = secrets.token_urlsafe(32)
        # Account this PC is linked to; empty disables account sign-in.
        self.account_owner_id = ""

    def is_account_connection(self, conn: Request | WebSocket) -> bool:
        """True for a request the relay forwarded on behalf of this PC's linked account.

        Requires all of: a linked owner, a loopback peer (the bridge runs on this PC),
        the bridge's per-process secret, and the owner's id. A LAN client cannot
        forge it without the secret, and the relay strips x-sqnova-* from visitors.
        """
        owner = self.account_owner_id
        if not owner:
            return False
        host = conn.client.host if conn.client else ""
        if host not in _LOOPBACK_HOSTS:
            return False
        sent_secret = conn.headers.get(RELAY_AUTH_HEADER, "")
        sent_user = conn.headers.get(RELAY_USER_HEADER, "")
        return (
            bool(sent_secret)
            and hmac.compare_digest(sent_secret, self.relay_auth_secret)
            and hmac.compare_digest(sent_user, owner)
        )

    def update_pin(self, new_pin: str) -> None:
        self._pin = str(new_pin)

    def _sign(self, payload_b64: str) -> str:
        digest = hmac.new(self._secret, payload_b64.encode("ascii"), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")

    def create_session_token(self, device_id: str | None = None) -> str:
        payload = {
            "iat": int(time.time()),
            "exp": int(time.time()) + self._ttl,
            "nonce": secrets.token_hex(8),
        }
        if device_id:
            payload["did"] = device_id
        raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        payload_b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
        sig = self._sign(payload_b64)
        return f"{payload_b64}.{sig}"

    def decode_session_token(self, token: str | None) -> dict | None:
        """Return the payload of a correctly signed, unexpired token whose device is still paired."""
        if not token or "." not in token:
            return None
        try:
            payload_b64, sig = token.split(".", 1)
            expected_sig = self._sign(payload_b64)
            if not hmac.compare_digest(sig, expected_sig):
                return None
            padded = payload_b64 + "=" * (-len(payload_b64) % 4)
            payload = json.loads(base64.urlsafe_b64decode(padded).decode("utf-8"))
            if int(payload.get("exp", 0)) <= int(time.time()):
                return None
        except Exception:
            return None
        did = payload.get("did")
        if not self.device_check(did):
            return None
        self.device_touch(did)
        return payload

    def verify_session_token(self, token: str | None) -> bool:
        return self.decode_session_token(token) is not None

    # Replaced by the app with the device registry; default accepts any signed token.
    def device_check(self, did: str | None) -> bool:  # noqa: D401 - overridable hook
        return True

    def device_touch(self, did: str | None) -> None:
        return None

    def _request_token(self, conn: Request | WebSocket) -> str | None:
        cookie = conn.cookies.get(SESSION_COOKIE_NAME)
        if self.decode_session_token(cookie) is not None:
            return cookie
        if isinstance(conn, Request):
            auth_header = conn.headers.get("Authorization", "")
            if auth_header.startswith("Bearer "):
                return auth_header[7:].strip()
            return None
        return conn.query_params.get("token")

    def current_device(self, conn: Request | WebSocket) -> tuple[bool, str | None]:
        """(authenticated, device_id) for a request or websocket; device_id is None for legacy tokens."""
        if self.is_account_connection(conn):
            return True, ACCOUNT_DEVICE_ID
        payload = self.decode_session_token(self._request_token(conn))
        if payload is None:
            return False, None
        return True, payload.get("did")

    def verify_pin(self, client_ip: str, candidate_pin: str) -> tuple[bool, int]:
        """Verify PIN with rate limiting. Returns (ok, retry_after_seconds)."""
        now = time.time()
        if self._global_locked_until > now:
            return False, int(self._global_locked_until - now) + 1
        state = self._failures[client_ip]
        if state.locked_until > now:
            return False, int(state.locked_until - now) + 1

        if hmac.compare_digest(candidate_pin.strip(), self._pin):
            self._failures.pop(client_ip, None)
            return True, 0

        self._global_failures.append(now)
        while self._global_failures and self._global_failures[0] <= now - self.global_window_seconds:
            self._global_failures.popleft()
        if len(self._global_failures) >= self.global_max_failures:
            self._global_failures.clear()
            self._global_locked_until = now + self.global_lockout_seconds
            return False, self.global_lockout_seconds

        state.attempts += 1
        if state.attempts >= self.max_attempts:
            state.locked_until = now + self.lockout_seconds
            state.attempts = 0
            return False, self.lockout_seconds
        return False, 0

    def is_request_authenticated(self, request: Request) -> bool:
        if self.is_account_connection(request):
            return True
        cookie = request.cookies.get(SESSION_COOKIE_NAME)
        if self.verify_session_token(cookie):
            return True
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith("Bearer "):
            return self.verify_session_token(auth_header[7:].strip())
        return False

    def require_auth(self, request: Request) -> None:
        if not self.is_request_authenticated(request):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Oturum doğrulanamadı. Lütfen PIN ile giriş yapın.",
            )

    def is_websocket_authenticated(self, websocket: WebSocket) -> bool:
        if self.is_account_connection(websocket):
            return True
        cookie = websocket.cookies.get(SESSION_COOKIE_NAME)
        if self.verify_session_token(cookie):
            return True
        token = websocket.query_params.get("token")
        return self.verify_session_token(token)
