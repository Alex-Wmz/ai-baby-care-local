import hashlib
from ipaddress import ip_address, ip_network
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, model_validator


LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
LAN = tuple(ip_network(block) for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))


def local_host(host):
    if host in LOOPBACK:
        return True
    try:
        return any(ip_address(host) in network for network in LAN)
    except ValueError:
        return False


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def private_write(path, content):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
        stream.write(content)


def local_origin(value):
    url = urlsplit(value)
    if (url.scheme not in ("http", "https") or not local_host(url.hostname)
            or url.username is not None or value != f"{url.scheme}://{url.netloc.lower()}"
            or url.port in (0, 443 if url.scheme == "https" else 80)):
        raise ValueError("Use a local loopback or private LAN HTTP(S) origin without a path.")
    return url


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    origin: str
    viewer_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    camera_url: str | None = Field(default=None, max_length=1500, repr=False)
    vision_origin: str | None = None
    vision_model: str = Field(default="joyai-int4", min_length=1, max_length=128)
    vision_key_file: Path | None = None
    observe_seconds: int = Field(default=0, ge=0, le=120)
    asr_model_dir: Path | None = None
    speech_origin: str | None = None
    speech_voice: str = Field(default="serena", pattern=r"^[a-z_]{1,24}$")
    push_subject: str | None = Field(default=None, max_length=256)

    @model_validator(mode="after")
    def validate_settings(self):
        web = local_origin(self.origin)
        if web.scheme == "http" and web.hostname not in LOOPBACK:
            raise ValueError("Serving a private LAN address requires HTTPS.")
        if self.camera_url:
            camera = urlsplit(self.camera_url)
            if (camera.scheme != "rtsp" or not local_host(camera.hostname)
                    or not camera.path or camera.port == 0 or camera.fragment
                    or any(c.isspace() or c == "\\" for c in self.camera_url)):
                raise ValueError("Use a local RTSP URL with encoded credentials and a stream path.")
        for endpoint in (self.vision_origin, self.speech_origin):
            if endpoint:
                local_origin(endpoint)
        if (self.observe_seconds and (not self.vision_origin or self.observe_seconds < 3)
                or self.vision_key_file and not self.vision_origin):
            raise ValueError("Observation needs a local vision endpoint and a period of at least three seconds.")
        if self.push_subject:
            subject = urlsplit(self.push_subject)
            if web.scheme != "https" or subject.scheme not in ("mailto", "https"):
                raise ValueError("Apple Web Push requires a trusted HTTPS page and a VAPID contact URI.")
            if (subject.scheme == "mailto" and ("@" not in subject.path or any(c.isspace() for c in self.push_subject))
                    or subject.scheme == "https" and (not subject.hostname or subject.username is not None)
                    or subject.query or subject.fragment):
                raise ValueError("Set a valid VAPID contact URI without embedded credentials.")
        return self

    @classmethod
    def load(cls, path):
        return cls.model_validate(json.loads(path.read_text(encoding="utf-8-sig")))
