import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import secrets
import threading
import time

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from carewatch.app import create_app
from carewatch.settings import Settings, digest


DEFAULT_ORIGIN = "http://127.0.0.1:8765"


def login(client, origin, code):
    return client.post("/api/login", json={"code": code}, headers={"Origin": origin})


def first_frame(client):
    for _ in range(40):
        response = client.get("/api/frame")
        if response.status_code == 200:
            return response
        time.sleep(0.05)
    raise AssertionError("No fresh frame")


def test_access_timing_and_no_prefill(tmp_path):
    code = secrets.token_urlsafe(18)
    settings = Settings(origin=DEFAULT_ORIGIN, viewer_sha256=digest(code))
    with TestClient(create_app(settings, tmp_path), base_url=DEFAULT_ORIGIN) as client:
        assert client.get("/api/state").status_code == 401
        assert client.get("/api/frame").status_code == 401
        assert client.get("/settings.json").status_code == 404
        assert client.get("/", headers={"Host": "example.invalid"}).status_code == 403
        assert not client.get("/").headers["Cache-Control"].startswith("public")
        assert login(client, "https://example.invalid", code).status_code == 403
        signed_in = login(client, DEFAULT_ORIGIN, code)
        assert signed_in.status_code == 200
        assert "HttpOnly" in signed_in.headers["set-cookie"]
        assert "SameSite=strict" in signed_in.headers["set-cookie"]
        first = client.get("/api/state").json()
        time.sleep(0.13)
        second = client.get("/api/state").json()
        assert second["uptime_seconds"] > first["uptime_seconds"] + 0.09
        assert second["camera"] == "demo" and second["alerts"] == []
        response = first_frame(client)
        assert response.content.startswith(b"\xff\xd8")
        assert 0 <= int(response.headers["X-Frame-Age-Ms"]) < 4000
        assert client.post("/api/test-notification").status_code == 403
        headers = {"Origin": DEFAULT_ORIGIN}
        assert client.post("/api/test-notification", headers=headers).status_code == 202
        assert client.post("/api/test-notification", headers=headers).status_code == 429
        assert client.get("/api/state").json()["alerts"][0]["state"] == "local"
        assert client.post("/api/logout", headers=headers).status_code == 200
        assert client.get("/api/frame").status_code == 401
    with TestClient(create_app(settings, tmp_path), base_url=DEFAULT_ORIGIN) as client:
        login(client, DEFAULT_ORIGIN, code)
        assert client.get("/api/state").json()["uptime_seconds"] < second["uptime_seconds"]


def test_private_endpoints_only():
    code = digest(secrets.token_urlsafe())
    for changes in ({"origin": "https://example.invalid"}, {"vision_origin": "https://example.invalid"},
                    {"speech_origin": "http://127.0.0.1/path"}, {"camera_url": "rtsp://example.invalid/test"},
                    {"camera_url": "file:///camera"}, {"observe_seconds": 2}):
        options = {"origin": DEFAULT_ORIGIN, "viewer_sha256": code} | changes
        with pytest.raises(ValidationError):
            Settings(**options)


def test_push_receipts_are_separate_from_device_arrival(tmp_path):
    class LocalReceipt:
        public_key = "test-public-key"

        def send(self, subscription, alert_id):
            assert subscription["endpoint"].endswith("/synthetic-test")
            assert len(alert_id) == 32
            return 201

    key = ec.generate_private_key(ec.SECP256R1()).public_key()
    point = key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    def b64url(raw):
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")
    sub = {"endpoint": "https://web.push.apple.com/synthetic-test",
           "keys": {"p256dh": b64url(point), "auth": b64url(secrets.token_bytes(16))}}
    origin = "https://127.0.0.1:8765"
    code = secrets.token_urlsafe(18)
    app = create_app(Settings(origin=origin, viewer_sha256=digest(code)), tmp_path, push_transport=LocalReceipt())
    with TestClient(app, base_url=origin) as client:
        login(client, origin, code)
        headers = {"Origin": origin}
        assert client.post("/api/push", headers=headers, json=sub | {"endpoint": "https://example.invalid/test"}).status_code == 400
        assert client.post("/api/push", headers=headers, json=sub).status_code == 200
        assert client.post("/api/test-notification", headers=headers).status_code == 202
        value = client.get("/api/state").json()
        assert value["alerts"][0]["state"] == "accepted"
        assert value["alerts"][0]["accepted"] == 1
        assert sub["endpoint"] not in json.dumps(value)
        assert client.delete("/api/push", headers=headers).status_code == 200
        assert not client.get("/api/state").json()["subscribed"]


def test_local_model_and_streaming_speech(tmp_path):
    calls = []

    class ModelStandIn(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, body))
            self.send_response(200)
            self.send_header("X-Sample-Rate", "24000")
            self.end_headers()
            if self.path.endswith("completions"):
                self.wfile.write(json.dumps({"choices": [{"message": {"content": "合成画面联调回答"}}]}).encode())
            else:
                for event in ({"type": "speech.audio.delta", "audio": base64.b64encode(bytes(2400)).decode()},
                              {"type": "speech.audio.done", "stop": "complete"}):
                    self.wfile.write(b"data: " + json.dumps(event).encode() + b"\n\n")

        def log_message(self, *_args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), ModelStandIn) as endpoint:
        thread = threading.Thread(target=endpoint.serve_forever, daemon=True)
        thread.start()
        try:
            code = secrets.token_urlsafe(18)
            local_model = f"http://127.0.0.1:{endpoint.server_port}"
            settings = Settings(origin=DEFAULT_ORIGIN, viewer_sha256=digest(code),
                                vision_origin=local_model, speech_origin=local_model)
            with TestClient(create_app(settings, tmp_path), base_url=DEFAULT_ORIGIN) as client:
                login(client, DEFAULT_ORIGIN, code)
                first_frame(client)
                headers = {"Origin": DEFAULT_ORIGIN}
                answer = client.post("/api/ask", headers=headers, json={"text": "画面里有什么？"})
                assert answer.status_code == 200 and answer.json()["frame"] > 0
                response = client.post("/api/speak", headers=headers, json={"text": answer.json()["text"]})
                assert response.status_code == 200
                chunks = [json.loads(line) for line in response.text.splitlines()]
                assert base64.b64decode(chunks[0]["pcm"]) == bytes(2400)
                assert chunks[-1] == {"done": True}
                user_message = calls[0][1]["messages"][1]["content"]
                assert user_message[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
                assert calls[1][1]["input"] == answer.json()["text"]
        finally:
            endpoint.shutdown()
            thread.join(timeout=2)
