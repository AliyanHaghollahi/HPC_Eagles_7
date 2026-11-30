"""Privacy for the cloud backup.

The cloud only ever stores an ENCRYPTED copy of the user's personal facts:
  - the edge encrypts each value before it syncs it to the cloud,
  - the cloud stores and returns the ciphertext but has no key, so it cannot read it,
  - the glasses (coordinator) decrypt the value locally and phrase the answer themselves.

Facts marked "backup": false in the personal data file never leave the edge at all.
If the edge is down, questions about them cannot be answered (graceful degradation).

The key is a Fernet key (AES-128-CBC + HMAC-SHA256) stored in a file that exists only
on the edge and on the glasses, never on the cloud machine.
"""
from __future__ import annotations

from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .config import load_json, resolve_path


class Vault:
    def __init__(self, key_file: str | Path):
        path = resolve_path(key_file)
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(Fernet.generate_key())
        self._f = Fernet(path.read_bytes().strip())

    def encrypt(self, text: str) -> str:
        return self._f.encrypt(text.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        try:
            return self._f.decrypt(token.encode("ascii")).decode("utf-8")
        except InvalidToken as exc:
            raise ValueError("cannot decrypt: wrong key or damaged data") from exc


def edge_only_keys(cfg: dict) -> set[str]:
    """Personal facts that must never be copied to the cloud."""
    return {p["key"] for p in load_json(cfg["data"]["personal"]) if p.get("backup") is False}


def labels(cfg: dict) -> dict[str, str]:
    return {p["key"]: p["label"] for p in load_json(cfg["data"]["personal"])}
