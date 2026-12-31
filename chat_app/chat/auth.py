"""Chat tickets: short-lived (90 s) Ed25519 tokens issued by IntelliBI Identity with aud "chat". The chat service only VERIFIES them
with Identity's public key; it can never mint one. A ticket is accepted once per connection / renewal and then not trusted again."""
from __future__ import annotations

import base64
import json
import re
import time
from typing import Any, Dict, List, Optional

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

PREFIX = "ibi1."
_PEM = re.compile(r"-----BEGIN PUBLIC KEY-----.+?-----END PUBLIC KEY-----", re.S)


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def load_public_keys(pem_text: str) -> List[Ed25519PublicKey]:
    """One or more PEM public keys in one file (two while Identity rotates its signing key)."""
    keys: List[Ed25519PublicKey] = []
    for block in _PEM.findall(pem_text or ""):
        k = serialization.load_pem_public_key(block.encode())
        if isinstance(k, Ed25519PublicKey):
            keys.append(k)
    return keys


def verify_ticket(keys: List[Ed25519PublicKey], token: str, *, max_age: int = 120, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The claims of a genuine, unexpired chat ticket (aud "chat", typ "chat-ticket", issued at most `max_age` s ago), else None."""
    try:
        if not isinstance(token, str) or not token.startswith(PREFIX) or "." not in token[len(PREFIX):] or len(token) > 4096:
            return None
        body_s, sig_s = token[len(PREFIX):].split(".", 1)
        body, sig = _unb64(body_s), _unb64(sig_s)
        ok = False
        for k in keys:
            try:
                k.verify(sig, body)
                ok = True
                break
            except Exception:
                continue
        if not ok:
            return None
        p = json.loads(body)
        t = int(now if now is not None else time.time())
        if int(p.get("exp", 0)) < t or p.get("aud") != "chat" or p.get("typ") != "chat-ticket":
            return None
        if t - int(p.get("iat", 0)) > max_age or int(p.get("iat", 0)) - t > 60:
            return None
        if not p.get("sub") or not isinstance(p.get("sub"), str):
            return None
        return p
    except Exception:
        return None
