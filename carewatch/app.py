import asyncio
from collections import deque
from contextlib import asynccontextmanager, suppress
import hmac
import json
from pathlib import Path
import secrets
import time
from urllib.parse import urlsplit

from aiohttp import ClientError, ClientSession
from fastapi import BackgroundTasks, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .camera import Camera
from .push import ApplePush, apple_endpoint, new_key, valid_keys
from .settings import digest, private_write
from .speech import load_recognizer, speak, transcribe
from .store import SESSION_SECONDS, Store
from .vision import describe


WEB = Path(__file__).resolve().parent / "web"
ASSETS = {
    "watch.css": "text/css",
    "watch.js": "text/javascript",
    "sw.js": "text/javascript",
    "manifest.webmanifest": "application/manifest+json",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
}
OBSERVATION = "请简短描述画面中清楚可见的区域、物体和变化，碰到看不清的情况请说明。"


class Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ViewerCode(Payload):
    code: str = Field(min_length=1, max_length=96)


class Question(Payload):
    text: str = Field(min_length=1, max_length=160)


class SpeakText(Payload):
    text: str = Field(min_length=1, max_length=420)


class BrowserKeys(Payload):
    p256dh: str = Field(max_length=92)
    auth: str = Field(max_length=32)


class Subscription(Payload):
    endpoint: str = Field(max_length=1200)
    keys: BrowserKeys


async def read_body(request, limit):
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > limit:
            raise HTTPException(413, "请求太大")
        content.extend(chunk)
    return bytes(content)


async def parse_body(request, model):
    raw = await read_body(request, 4096)
    try:
        return model.model_validate_json(raw)
    except ValidationError:
        raise HTTPException(400, "请求格式不正确") from None


def make_push(runtime, subject):
    if not subject:
        return None
    key = runtime / "vapid.pem"
    if not key.exists():
        with suppress(FileExistsError):
            private_write(key, new_key())
    return ApplePush(key, subject)


def dispatch_test(store, push, ident):
    accepted = failed = 0
    expired = []
    for subscription in store.subscriptions():
        status = push.send(subscription, ident)
        if 200 <= status < 300:
            accepted += 1
        else:
            failed += 1
            if status in (404, 410):
                # Avoid removing a subscription re-created while this send was pending.
                expired.append((subscription["endpoint"], json.dumps(subscription, separators=(",", ":"))))
    store.finish_alert(ident, accepted, failed, expired)


def create_app(settings, runtime, *, push_transport=None):
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    push = push_transport or make_push(runtime, settings.push_subject)
    store = Store(runtime / "watch.sqlite3")
    camera = Camera(settings.camera_url)
    expected_host = urlsplit(settings.origin).netloc.lower()
    https = settings.origin.startswith("https://")
    cookie = "__Host-carewatch" if https else "carewatch_local"
    key = (runtime / settings.vision_key_file).read_text(encoding="utf-8-sig").strip() if settings.vision_key_file else ""
    if len(key) > 512 or (key and (not key.isascii() or any(c.isspace() for c in key))):
        raise ValueError("Invalid local model key")
    recognizer = load_recognizer(runtime / settings.asr_model_dir) if settings.asr_model_dir else None
    failures = deque()
    started = 0.0
    observation = None
    model_lock = asyncio.Lock()
    audio_lock = asyncio.Lock()
    playback_lock = asyncio.Lock()
    client = None

    async def observe():
        nonlocal observation
        last = 0
        while True:
            frame = camera.fresh()
            if frame and not model_lock.locked() and frame.number != last:
                last = frame.number
                async with model_lock:
                    try:
                        text = await describe(client, settings.vision_origin, settings.vision_model, key, frame, OBSERVATION)
                        observation = {"text": text, "sampled": frame.arrived}
                    except ValueError:
                        observation = None
            await asyncio.sleep(settings.observe_seconds)

    @asynccontextmanager
    async def lifespan(_app):
        nonlocal client, started
        started = time.monotonic()
        camera.start()
        async with ClientSession(trust_env=False) as client:
            task = asyncio.create_task(observe()) if settings.observe_seconds else None
            try:
                yield
            finally:
                if task:
                    task.cancel()
                    with suppress(asyncio.CancelledError):
                        await task
                await asyncio.to_thread(camera.close)

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    def viewer(request):
        device = store.session(request.cookies.get(cookie))
        if not device:
            raise HTTPException(401, "请先输入观看码")
        return device

    @app.middleware("http")
    async def security(request, call_next):
        origin = request.headers.get("origin")
        if (request.headers.get("host", "").lower() != expected_host
                or origin is not None and origin != settings.origin
                or request.method not in ("GET", "HEAD") and origin != settings.origin):
            response = JSONResponse({"detail": "访问地址或请求来源不匹配"}, status_code=403)
        else:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' blob:; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = (
            "camera=(), microphone=(self), geolocation=()" if recognizer else
            "camera=(), microphone=(), geolocation=()"
        )
        return response

    @app.api_route("/", methods=["GET", "HEAD"])
    async def index():
        return FileResponse(WEB / "index.html", media_type="text/html")

    @app.api_route("/{asset}", methods=["GET", "HEAD"])
    async def static(asset: str):
        if asset not in ASSETS:
            raise HTTPException(404)
        return FileResponse(WEB / asset, media_type=ASSETS[asset])

    @app.post("/api/login")
    async def login(request: Request, response: Response):
        body = await parse_body(request, ViewerCode)
        now = time.monotonic()
        while failures and failures[0] < now - 60:
            failures.popleft()
        if not hmac.compare_digest(digest(body.code), settings.viewer_sha256):
            if len(failures) >= 8:
                raise HTTPException(429, "请求太频繁，请稍后重试")
            failures.append(now)
            raise HTTPException(401, "观看码不正确")
        token = store.login(request.cookies.get(cookie))
        response.set_cookie(cookie, token, max_age=SESSION_SECONDS, path="/",
                            secure=https, httponly=True, samesite="strict")
        return {"ok": True}

    @app.post("/api/logout")
    async def logout(request: Request, response: Response):
        device = viewer(request)
        store.logout(request.cookies[cookie], device)
        response.delete_cookie(cookie, path="/", secure=https, httponly=True, samesite="strict")
        return {"ok": True}

    @app.get("/api/state")
    async def state(request: Request):
        device = viewer(request)
        frame = camera.fresh()
        current = None
        if frame and observation and time.monotonic() - observation["sampled"] <= settings.observe_seconds + 20:
            current = observation["text"]
        return {"uptime_seconds": max(0, time.monotonic() - started), "camera": "rtsp" if settings.camera_url else "demo",
                "frame": frame.number if frame else None, "vision": bool(settings.vision_origin),
                "auto_observe": bool(settings.observe_seconds), "observation": current,
                "asr": recognizer is not None, "speech": bool(settings.speech_origin),
                "push_key": push.public_key if push else None, "subscribed": store.subscribed(device) if push else False,
                "alerts": store.alerts()}

    @app.get("/api/frame")
    async def frame(request: Request, after: int = 0):
        viewer(request)
        picture = camera.fresh()
        if not picture:
            raise HTTPException(404, "当前没有新画面")
        if picture.number == after:
            return Response(status_code=204)
        age_ms = round(max(0, time.monotonic() - picture.arrived) * 1000)
        return Response(picture.jpeg, media_type="image/jpeg",
                        headers={"X-Frame-Age-Ms": str(age_ms), "X-Frame-Id": str(picture.number)})

    @app.post("/api/ask")
    async def ask(request: Request):
        viewer(request)
        question = (await parse_body(request, Question)).text.strip()
        if not question:
            raise HTTPException(400, "请输入问题")
        if not settings.vision_origin:
            raise HTTPException(409, "还没有接入本地视觉模型")
        if model_lock.locked():
            raise HTTPException(429, "视觉模型正在处理，请稍后再试")
        picture = camera.fresh()
        if picture is None:
            raise HTTPException(409, "没有可用于问答的新画面")
        async with model_lock:
            try:
                answer = await describe(client, settings.vision_origin, settings.vision_model, key, picture, question)
            except ValueError as exc:
                raise HTTPException(502, str(exc)) from None
        return {"text": answer, "frame": picture.number}

    @app.post("/api/transcribe")
    async def speech_to_text(request: Request):
        viewer(request)
        if recognizer is None:
            raise HTTPException(409, "还没有配置本地听写模型")
        raw = await read_body(request, 2 * 1024 * 1024)
        if audio_lock.locked():
            raise HTTPException(429, "本地听写正在处理")
        async with audio_lock:
            try:
                transcript = await asyncio.to_thread(transcribe, recognizer, raw)
            except (OSError, RuntimeError, ValueError):
                raise HTTPException(422, "录音无法读取，请重录") from None
        return {"text": transcript}

    @app.post("/api/speak")
    async def text_to_speech(request: Request):
        viewer(request)
        if not settings.speech_origin:
            raise HTTPException(409, "还没有配置本地语音服务")
        text = (await parse_body(request, SpeakText)).text.strip()
        if not text:
            raise HTTPException(400, "没有可朗读的文本")
        if playback_lock.locked():
            raise HTTPException(429, "本地语音服务正在播报")

        async def slices():
            async with playback_lock:
                try:
                    async for chunk in speak(client, settings.speech_origin, text, voice=settings.speech_voice):
                        yield json.dumps({"pcm": chunk}) + "\n"
                    yield '{"done":true}\n'
                except (ClientError, TimeoutError, ValueError, TypeError, KeyError, RuntimeError):
                    yield '{"error":true}\n'

        return StreamingResponse(slices(), media_type="application/x-ndjson")

    @app.post("/api/push")
    async def subscribe(request: Request):
        device = viewer(request)
        if not push:
            raise HTTPException(409, "系统通知尚未配置")
        sub = await parse_body(request, Subscription)
        if not apple_endpoint(sub.endpoint) or not valid_keys(sub.keys.p256dh, sub.keys.auth):
            raise HTTPException(400, "需要有效的 Apple Web Push 订阅")
        if not store.subscribe(device, sub.model_dump()):
            raise HTTPException(409, "已达到设备订阅上限")
        return {"ok": True}

    @app.delete("/api/push")
    async def unsubscribe(request: Request):
        store.unsubscribe(viewer(request))
        return {"ok": True}

    @app.post("/api/test-notification", status_code=202)
    async def test_notification(request: Request, background: BackgroundTasks):
        viewer(request)
        ident = secrets.token_hex(16)
        if not store.start_alert(ident, push is not None):
            raise HTTPException(429, "测试间隔至少 15 秒")
        if push:
            background.add_task(dispatch_test, store, push, ident)
        return {"ok": True}

    return app
