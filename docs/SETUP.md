# 自建与接入

建议从 [无需摄像头的本地演示](../README.md#五分钟试起来) 开始。看护进程使用单实例配置。模型已经安装好时，视觉、听写和合成可按需放在一台或多台家中电脑上。手机浏览器负责显示和主动录音。

## 接入局域网摄像头

1. 选型号和固件明确支持本地 RTSP 的摄像头。用自己的设备权限设置独立设备密码。电脑与摄像头接入同一可信局域网，用 VLC 或其他 RTSP 播放器核对主码流或子码流。不同型号的路径以厂商说明为准。 [TP-LINK 的 RTSP 文档](https://security.tp-link.com.cn/m/detail_article_4432.html)
2. 编辑初始化生成的 `local/watch/settings.json`，把 `camera_url` 从 `null` 改为自己的 URL。通用格式为 `rtsp://USER:ENCODED_PASSWORD@CAMERA_LAN_HOST:PORT/STREAM_PATH`，有特殊字符的账号或密码先做 URL 编码。默认走 TCP，允许回环和 RFC 1918 局域网地址。设备密码留在自己的配置目录。
3. 重启本应用，用观看码登录。看到「局域网 RTSP」及新画面后，先拿空景检查断流状态、恢复速度和光照变化。摄像头掉线时程序会在超时后尝试重连，能否长期运行取决于设备和网络。刷新耗时是浏览器请求至解码，悬停可见服务端帧龄。它们均不包含摄像头曝光至电脑收到帧之前的时间。

### 在手机上打开

同一 Wi-Fi 使用可信 HTTPS。为设备配置自己的证书，证书的 SAN 应匹配手机访问的私网 IPv4。手机需要信任这份证书的签发链。站点运行在使用者选定的地址和端口，避免对互联网开放摄像头和看护端口。使用协议的默认端口时，配置 `origin` 中省略端口，以匹配浏览器发送的来源。

在新的运行目录生成另一套配置。把命令里的 `LAN_IP` 换成自己的看护电脑地址。

```bash
python -m carewatch init --directory local/lan-watch --origin https://LAN_IP:8765
```

确认已填好相机与模型选项，然后把证书和私钥路径换成自己的路径。

```bash
python -m carewatch serve --config local/lan-watch/settings.json --cert local/tls/server.pem --key local/tls/server-key.pem
```

用手机访问和证书一致的 HTTPS 地址，再用该目录生成的观看码登录。家人设备的本地网络权限、证书信任和通知权限应分别确认。

## 接入本地模型

先让本地模型服务独立运行，再修改配置和重启看护页。模型地址限回环或私网 IPv4。调用由应用发起，浏览器不会直接拿到模型凭据。跨机部署时按实际需求限制模型端口和访问范围。

| 配置项 | 作用 |
| --- | --- |
| `vision_origin` | 支持 `POST /v1/chat/completions` 和 JPEG `image_url` 的本地 HTTP(S) 服务。如在同机，可用 `http://127.0.0.1:18000`。 |
| `vision_model` | 模型服务提供的名称，例 `joyai-int4`。 |
| `vision_key_file` | 可选，放在部署配置目录内的模型服务凭据文件。 |
| `observe_seconds` | 自动观察的间隔，0 关闭。接好模型后可先设为 15，再用空景核对是否跟上。 |
| `asr_model_dir` | 可选，Sherpa Zipformer 本地模型目录，见下方。 |
| `speech_origin` / `speech_voice` | 可选，同网的 `speech.cpp` 服务和音色，可用 `serena`。 |

### 视觉

按 [JoyAI 官方仓库](https://github.com/jd-opensource/JoyAI-VL-Interaction) 选择与硬件匹配的本地运行方式。可在 [JoyAI-VL-Interaction INT4 权重页](https://huggingface.co/jdopensource/JoyAI-VL-Interaction-INT4) 直接下载原型所用的量化版本。使用 vLLM 时，确保服务接受图片和文本同时进入同一轮聊天。填写自己的端口和模型名后，可先在合成场景里问「左边有什么」。等图像问答通过后再开启自动观察。请求关联的是提问时的一张新鲜画面。

### 听写与播报

安装听写依赖。

```bash
python -m pip install -r requirements-speech.txt
```

可用 [Sherpa-ONNX 公开的中文 Zipformer 14M](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/online-transducer/zipformer-transducer-models.html#sherpa-onnx-streaming-zipformer-zh-14m-2023-02-23-chinese) 或同名文件结构的中英流式模型。目录需要 `tokens.txt`、`encoder-epoch-99-avg-1.int8.onnx`、`decoder-epoch-99-avg-1.onnx` 和 `joiner-epoch-99-avg-1.int8.onnx`。用 `asr_model_dir` 指向该目录。页面录音最多 8 秒，结束后本地听写并回填输入框，由人确认后发送。

播报使用 [speech.cpp](https://github.com/nyosegawa/speech.cpp/releases/tag/v0.11.0) 和兼容的 [Qwen3-TTS CustomVoice GGUF](https://huggingface.co/sakasegawa/Qwen3-TTS-12Hz-1.7B-CustomVoice-GGUF)。从上游获取适合设备的程序和模型，在语音主机上单独启动。下例的 `MODEL.gguf` 和设备名按实际环境替换。

```bash
speech serve MODEL.gguf --host 127.0.0.1 --port 18001 --device Vulkan0 --voice serena
```

同机时把 `speech_origin` 指向 `http://127.0.0.1:18001`。应用调用 `/v1/audio/speech`，使用 SSE 的 24 kHz PCM 分段返回。回答生成后点「读出回答」，可以随时停止。

## 主屏幕 Web App 与 Apple 通知

1. 确认看护页有可信 HTTPS。需要系统通知时，在自己的配置填 `push_subject` 为部署者愿意用作 VAPID 联系方式的 HTTPS 地址或 `mailto:`。重启时服务在运行目录私下生成 VAPID 密钥。
2. 在 iOS/iPadOS 支持的版本用浏览器把页面添加到主屏幕，再打开图标登录，点击「开启系统通知」。当前版本接受 Apple 的 Web Push 订阅。 [WebKit Web Push 文档](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/)
3. 点「发送测试提醒」。系统配置关闭时它只记在此页。启用后，最近记录会显示 Apple 是否接受请求。把关联的 iPhone 锁屏、佩戴并解锁 Apple Watch，按系统设置核对是否实际到达。通知会由系统选择显示在配对的手机或手表上。 [Apple Watch 通知规则](https://support.apple.com/zh-cn/108369)

当前公开实现的系统通知用于手动测试。浏览器的通知设置和设备联网都会影响到达。除主动启用的 Apple 推送外，应用本身没有远程托管或中继服务。使用者的 RTSP 地址、观看码、模型凭据、证书、SQLite 和订阅保存在自己的运行目录。

## 开发检查

```bash
python -m pip install -r requirements-dev.txt
```

```bash
python -m pytest -q
```

测试使用合成画面、回环模型替身和模拟推送回执。模型权重、摄像头环境与 Apple 真机显示需要按部署环境核对。
