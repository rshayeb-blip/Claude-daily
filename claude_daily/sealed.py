"""Seal magazine summaries so they never sit in the public repo in readable form.

Anyone can seal a file with the public key in config/magazine_pubkey.txt; only the build
(which holds the MAGAZINE_KEY secret) can open it. X25519 + HKDF-SHA256 + AES-GCM.
"""
from __future__ import annotations

import base64
import json
import os
import secrets

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import CONFIG_DIR

b64e = lambda b: base64.b64encode(b).decode()
b64d = base64.b64decode
RAW = dict(encoding=serialization.Encoding.Raw, format=serialization.PublicFormat.Raw)


def _key(shared: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"claude-daily-magazine").derive(shared)


def new_keypair() -> tuple[str, str]:
    priv = X25519PrivateKey.generate()
    raw_priv = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    return b64e(priv.public_key().public_bytes(**RAW)), b64e(raw_priv)


def seal(data: bytes, pub_b64: str | None = None) -> dict:
    pub_b64 = pub_b64 or (CONFIG_DIR / "magazine_pubkey.txt").read_text().strip()
    eph = X25519PrivateKey.generate()
    shared = eph.exchange(X25519PublicKey.from_public_bytes(b64d(pub_b64)))
    iv = secrets.token_bytes(12)
    return {"v": 1, "epk": b64e(eph.public_key().public_bytes(**RAW)), "iv": b64e(iv),
            "ct": b64e(AESGCM(_key(shared)).encrypt(iv, data, None))}


def open_sealed(box: dict, priv_b64: str | None = None) -> bytes:
    priv_b64 = priv_b64 or os.environ["MAGAZINE_KEY"].strip()
    priv = X25519PrivateKey.from_private_bytes(b64d(priv_b64))
    shared = priv.exchange(X25519PublicKey.from_public_bytes(b64d(box["epk"])))
    return AESGCM(_key(shared)).decrypt(b64d(box["iv"]), b64d(box["ct"]), None)


def seal_file(src: str, dest_dir) -> str:
    data = open(src, "rb").read()
    json.loads(data)  # refuse to seal a broken file
    name = os.path.basename(src) + ".sealed"
    out = dest_dir / name
    out.write_text(json.dumps(seal(data)))
    return str(out)
