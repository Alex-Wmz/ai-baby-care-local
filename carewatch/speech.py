"""Local Sherpa recognition and Qwen speech.cpp PCM streaming."""
import asyncio
import base64
import json

from aiohttp import ClientTimeout
import numpy as np

from .media import decode_audio_with_pcm


SAMPLE_RATE = 16000
SPEECH_RATE = 24000


def load_recognizer(directory):
    import sherpa_onnx

    files = {
        "tokens": "tokens.txt",
        "encoder": "encoder-epoch-99-avg-1.int8.onnx",
        "decoder": "decoder-epoch-99-avg-1.onnx",
        "joiner": "joiner-epoch-99-avg-1.int8.onnx",
    }
    paths = {key: directory / name for key, name in files.items()}
    if not all(path.is_file() for path in paths.values()):
        raise FileNotFoundError("Missing local streaming ASR model")
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        **{key: str(path) for key, path in paths.items()},
        sample_rate=SAMPLE_RATE, num_threads=2, provider="cpu", model_type="zipformer",
        enable_endpoint_detection=True, rule1_min_trailing_silence=2.0,
        rule2_min_trailing_silence=0.85, rule3_min_utterance_length=18.0,
    )


def transcribe(recognizer, recording):
    _, samples = decode_audio_with_pcm(recording)
    stream = recognizer.create_stream()
    stream.accept_waveform(SAMPLE_RATE, samples)
    stream.accept_waveform(SAMPLE_RATE, np.zeros(SAMPLE_RATE // 2, dtype=np.float32))
    stream.input_finished()
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
    return recognizer.get_result(stream).strip()[:160]


async def speak(client, origin, text, *, voice="vivian", instructions=""):
    payload = {"input": text, "voice": voice, "language": "zh", "max_seconds": 12,
               "instructions": instructions,
               "response_format": "pcm", "stream_format": "sse"}
    loop = asyncio.get_running_loop()
    until = loop.time() + 4
    while True:
        async with client.post(origin + "/v1/audio/speech", json=payload, allow_redirects=False,
                               timeout=ClientTimeout(total=18)) as response:
            if response.status != 429 or loop.time() >= until:
                response.raise_for_status()
                async for packet in speech_packets(response):
                    yield packet
                return
        await asyncio.sleep(0.25)


async def speech_packets(response):
    total = 0
    if response.headers.get("X-Sample-Rate") != str(SPEECH_RATE):
        raise ValueError("Unexpected speech sample rate")
    async for line in response.content:
        if not line.startswith(b"data: "):
            continue
        event = json.loads(line[6:])
        if event.get("type") == "speech.audio.delta":
            pcm = base64.b64decode(event["audio"], validate=True)
            total += len(pcm)
            if len(pcm) % 2 or total > SPEECH_RATE * 2 * 13:
                raise ValueError("Speech payload exceeded the turn limit")
            for start in range(0, len(pcm), 8192):
                yield base64.b64encode(pcm[start:start + 8192]).decode()
        elif event.get("type") == "speech.audio.done" and total:
            if event.get("stop") != "complete":
                raise ValueError("Speech ended before completion")
            return
    raise ValueError("Speech stream ended early")
