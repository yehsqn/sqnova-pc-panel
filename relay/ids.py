"""PC identity on the shared relay, shared by the relay server and the PC agent."""

from __future__ import annotations

import hashlib
import re

PC_ID_RE = re.compile(r"^[0-9a-f]{20}$")
MIN_PC_SECRET_LEN = 32


def derive_pc_id(pc_secret: str) -> str:
    """Public PC id derived from the PC's private relay secret.

    The relay never stores secrets: whoever holds the secret can register as
    that PC, and the id can be shown in links and QR codes without revealing it.
    """
    return hashlib.sha256(f"sqnova-pc:{pc_secret}".encode("utf-8")).hexdigest()[:20]
