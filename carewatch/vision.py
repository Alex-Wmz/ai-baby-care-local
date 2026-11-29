import base64
import json

from aiohttp import ClientError, ClientTimeout


SYSTEM = (
    "你提供画面观察。只根据画面可见的信息简短回答，优先说明真正看得清的内容。"
    "识别不到目标、光线不足或看不清时直接说明。"
    "不要判断生命体征、睡眠安全、疾病或哭声的原因，不要给出医疗建议。"
)


async def describe(client, origin, model, key, frame, question):
    jpeg = base64.b64encode(frame.jpeg).decode("ascii")
    message = [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + jpeg}},
        {"type": "text", "text": question},
    ]
    payload = {"model": model, "temperature": 0.1, "max_tokens": 180,
               "messages": [{"role": "system", "content": SYSTEM},
                            {"role": "user", "content": message}]}
    headers = {"Authorization": "Bearer " + key} if key else {}
    try:
        async with client.post(origin + "/v1/chat/completions", json=payload, headers=headers,
                               allow_redirects=False, timeout=ClientTimeout(total=20)) as response:
            if response.status != 200:
                raise ValueError("Vision request failed")
            buffer = bytearray()
            async for chunk in response.content.iter_chunked(8192):
                buffer.extend(chunk)
                if len(buffer) > 64 * 1024:
                    raise ValueError("Vision response too long")
            text = json.loads(buffer)["choices"][0]["message"]["content"].strip()[:420]
            if not text:
                raise ValueError("Empty answer")
            return text
    except (ClientError, TimeoutError, ValueError, KeyError, IndexError, AttributeError, TypeError):
        raise ValueError("本地视觉服务未返回可用的答案。") from None
