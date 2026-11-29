import base64
import json
import re
import time
from urllib.parse import urlsplit

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
import requests


def apple_endpoint(value: str) -> bool:
    if not 1 <= len(value) <= 1200 or not value.isascii() or re.search(r"[\s\\]", value):
        return False
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        return (url.scheme == "https" and host.endswith(".push.apple.com")
                and all(re.fullmatch("[a-z0-9-]+", label) for label in host.split("."))
                and url.port in (None, 443) and url.username is None
                and url.path.startswith("/") and len(url.path) > 1 and not url.fragment)
    except ValueError:
        return False


def valid_keys(p256dh: str, auth: str) -> bool:
    if not re.fullmatch(r"[A-Za-z0-9_-]{87}", p256dh) or not re.fullmatch(r"[A-Za-z0-9_-]{22}", auth):
        return False
    try:
        point = base64.urlsafe_b64decode(p256dh + "=")
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), point)
        return len(base64.urlsafe_b64decode(auth + "==")) == 16
    except ValueError:
        return False


def new_key():
    return ec.generate_private_key(ec.SECP256R1()).private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )


class DirectPushSession(requests.Session):
    def __init__(self):
        super().__init__()
        self.trust_env = False

    def request(self, method, url, **kwargs):
        if method != "POST" or not apple_endpoint(url):
            raise ValueError("Only direct Apple Web Push is supported")
        kwargs["allow_redirects"] = False
        return super().request(method, url, **kwargs)


class ApplePush:
    def __init__(self, key_path, subject):
        self.key_path = key_path
        self.subject = subject
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError("Use a P-256 VAPID key")
        raw = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.public_key = base64.urlsafe_b64encode(raw).decode().rstrip("=")
        self.authorization = {}

    def headers(self, endpoint):
        from py_vapid import Vapid

        # Reuse the signed VAPID authorization for each provider origin as Apple requires.
        parsed = urlsplit(endpoint)
        audience = f"{parsed.scheme}://{parsed.netloc}"
        now = int(time.time())
        cached = self.authorization.get(audience)
        if cached and cached[0] > now + 3600:
            return cached[1].copy()
        expires = now + 12 * 3600
        key = Vapid.from_file(str(self.key_path))
        # Config validates the contact URI. py-vapid's strict check rejects
        # valid HTTPS contacts on hosts with an IP address (RFC 8292 allows them).
        key.conf["no-strict"] = True
        headers = key.sign({"aud": audience, "sub": self.subject, "exp": expires})
        if len(self.authorization) >= 16:
            self.authorization.clear()
        self.authorization[audience] = (expires, headers)
        return headers.copy()

    def send(self, subscription, alert_id):
        from pywebpush import WebPushException, WebPusher

        payload = json.dumps({"alert": alert_id, "kind": "test"}, separators=(",", ":"))
        try:
            headers = self.headers(subscription["endpoint"])
            headers["Urgency"] = "normal"
            with DirectPushSession() as session:
                reply = WebPusher(subscription, requests_session=session).send(
                    data=payload, headers=headers, ttl=45, timeout=4.0, content_encoding="aes128gcm",
                )
            return reply.status_code
        except WebPushException as exc:
            return exc.response.status_code if exc.response is not None else 0
        except (requests.RequestException, ValueError):
            return 0
