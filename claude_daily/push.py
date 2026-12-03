"""Phone alerts for breaking news (standard Web Push, no third-party service).

The app's bell button subscribes the phone and shows a code; that code is sealed into
config/push_subs/<phone>.sealed (with the magazine public key), next to the sealed VAPID signing key
config/push_vapid.sealed. Only the build, which holds MAGAZINE_KEY, can open either file.
Payloads are end-to-end encrypted (RFC 8291 aes128gcm) and signed with VAPID (RFC 8292).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import CONFIG_DIR, DATA_DIR

SENT_FILE = DATA_DIR / "push_sent.json"
VAPID_FILE = CONFIG_DIR / "push_vapid.sealed"
SUBS_DIR = CONFIG_DIR / "push_subs"  # one sealed file per phone, so new phones can be added without the key
APP_URL = "https://rshayeb-blip.github.io/Claude-daily/"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def unb64u(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _hmac(key: bytes, data: bytes) -> bytes:
    return hmac.new(key, data, hashlib.sha256).digest()


def _pub_raw(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def new_vapid() -> tuple[str, str]:
    """(public key for the page, private key) as base64url."""
    k = ec.generate_private_key(ec.SECP256R1())
    return b64u(_pub_raw(k)), b64u(k.private_numbers().private_value.to_bytes(32, "big"))


def encrypt(payload: bytes, p256dh: str, auth: str) -> bytes:
    """RFC 8291 aes128gcm body for one subscription."""
    ua_pub = unb64u(p256dh)
    eph = ec.generate_private_key(ec.SECP256R1())
    as_pub = _pub_raw(eph)
    shared = eph.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_pub))
    ikm = _hmac(_hmac(unb64u(auth), shared), b"WebPush: info\x00" + ua_pub + as_pub + b"\x01")
    salt = secrets.token_bytes(16)
    prk = _hmac(salt, ikm)
    cek = _hmac(prk, b"Content-Encoding: aes128gcm\x00\x01")[:16]
    nonce = _hmac(prk, b"Content-Encoding: nonce\x00\x01")[:12]
    ct = AESGCM(cek).encrypt(nonce, payload + b"\x02", None)
    return salt + struct.pack(">IB", 4096, len(as_pub)) + as_pub + ct


def _vapid_header(endpoint: str, priv_b64u: str) -> str:
    key = ec.derive_private_key(int.from_bytes(unb64u(priv_b64u), "big"), ec.SECP256R1())
    u = urlparse(endpoint)
    head = b64u(json.dumps({"typ": "JWT", "alg": "ES256"}).encode())
    body = b64u(json.dumps({"aud": f"{u.scheme}://{u.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": APP_URL}).encode())
    r, s = decode_dss_signature(key.sign(f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256())))
    sig = b64u(r.to_bytes(32, "big") + s.to_bytes(32, "big"))
    return f"vapid t={head}.{body}.{sig}, k={b64u(_pub_raw(key))}"


def send(sub: dict, data: dict, priv: str, ttl: int = 3 * 3600) -> int:
    body = encrypt(json.dumps(data).encode(), sub["keys"]["p256dh"], sub["keys"]["auth"])
    req = urllib.request.Request(sub["endpoint"], data=body, method="POST", headers={
        "Content-Encoding": "aes128gcm", "Content-Type": "application/octet-stream", "TTL": str(ttl),
        "Urgency": "high", "Authorization": _vapid_header(sub["endpoint"], priv)})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def parse_code(code: str) -> dict:
    """The code the app's bell button shows -> a subscription dict."""
    code = re.sub(r"\s+", "", code.strip()).removeprefix("CDPUSH:")
    sub = json.loads(base64.b64decode(code + "=" * (-len(code) % 4)))
    assert sub["endpoint"].startswith("https://") and sub["keys"]["p256dh"] and sub["keys"]["auth"]
    return {"endpoint": sub["endpoint"], "keys": {"p256dh": sub["keys"]["p256dh"], "auth": sub["keys"]["auth"]}}


def add_phone(code: str, name: str) -> str:
    """Seal a phone's subscription code into config/push_subs/<name>.sealed."""
    from .sealed import seal
    sub = parse_code(code)
    SUBS_DIR.mkdir(exist_ok=True)
    out = SUBS_DIR / f"{re.sub(r'[^a-z0-9-]+', '-', name.lower())}.sealed"
    out.write_text(json.dumps(seal(json.dumps(sub).encode())))
    return str(out)


def _toks(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", t.lower()) if len(w) > 3}


def send_breaking(stories: list, bcfg: dict) -> None:
    files = sorted(SUBS_DIR.glob("*.sealed")) if SUBS_DIR.exists() else []
    if not (VAPID_FILE.exists() and files and os.environ.get("MAGAZINE_KEY")):
        print("  · Push: not set up yet (no subscribed phone)")
        return
    from .sealed import open_sealed
    try:
        priv = open_sealed(json.loads(VAPID_FILE.read_text())).decode().strip()
        subs = [json.loads(open_sealed(json.loads(f.read_text()))) for f in files]
    except Exception as e:
        print(f"  ! Push: could not open keys ({type(e).__name__})")
        return
    now = time.time()
    try:
        sent = [x for x in json.loads(SENT_FILE.read_text()) if now - x["t"] < 86400]
    except Exception:
        sent = []
    per_run, per_day = int(bcfg.get("max_push_per_run", 2)), int(bcfg.get("max_push_per_day", 6))
    picks = []
    for st in sorted((s for s in stories if getattr(s, "breaking", 0) >= 2), key=lambda s: -s.score):
        if len(picks) >= per_run or len(sent) + len(picks) >= per_day:
            break
        tk = _toks(st.lead.title)
        if any(len(tk & set(x["k"])) / max(1, min(len(tk), len(x["k"]))) >= 0.5 for x in sent + picks):
            continue  # already alerted about this story
        picks.append({"t": now, "k": sorted(tk), "st": st})
    ok = bad = 0
    for p in picks:
        st = p.pop("st")
        srcs = st.sources
        body = st.lead.title[:160]
        data = {"title": "Breaking" + (f" · {len(srcs)} sources" if len(srcs) > 1 else f" · {srcs[0]}"),
                "body": body, "url": APP_URL + "?tab=breaking", "tag": "cd-" + b64u(hashlib.sha1(body.encode()).digest()[:6])}
        for sub in subs:
            code = send(sub, data, priv)
            ok += 200 <= code < 300
            bad += not (200 <= code < 300)
    sent += picks
    try:
        SENT_FILE.parent.mkdir(parents=True, exist_ok=True)
        SENT_FILE.write_text(json.dumps(sent))
    except Exception:
        pass
    print(f"  · Push: {len(picks)} alerts, {ok} delivered, {bad} failed, {len(subs)} phones, {len(sent)} in last 24h")
