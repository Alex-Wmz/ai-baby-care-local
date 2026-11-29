# AI 智能看护助手

**在家里的电脑上运行的宝宝看护原型。开一页浏览器就能看画面，接入本地模型后还能对画面提问和听回答。**

宝宝哭的时候，我想知道，几秒录音能不能告诉我为什么哭。我用家里的电脑和摄像头搭了套看护系统，顺手做了一次对照。随机森林在 18 段公开录音里猜中 7 段，固定猜「饿了」也猜中 6 段。最后我把检测、猜分类和结合照护记录的回放分开，也给系统留了一个回答：「暂时分不出来」。

![AI 智能看护助手的合成演示页面，左侧是画面和刷新耗时，右侧是问答与手动提醒记录](docs/media/preview.png)

<sub>截图来自合成演示。刷新耗时由浏览器当场测得，右侧是主动发送的测试提醒。</sub>

## 五分钟试起来

需要 Python 3.12。演示模式用程序生成画面，第一步可以直接在一台电脑上做。

```bash
python -m pip install -r requirements.txt
```

在仓库根目录生成一套自己的配置和观看码。

```bash
python -m carewatch init
```

启动服务，打开浏览器的 `http://127.0.0.1:8765/`，用 `local/watch/viewer.txt` 里的观看码登录。这时能看到不断更新的合成画面、运行时长和预览刷新耗时。

```bash
python -m carewatch serve
```

| 想做什么 | 从哪里开始 |
| --- | --- |
| 在家里的 Wi-Fi 上用手机查看 RTSP 摄像头 | [自建与接入指南](docs/SETUP.md#接入局域网摄像头) |
| 对最新画面提问、录音听写、朗读回答 | [本地视觉和语音](docs/SETUP.md#接入本地模型) |
| 在 iPhone 或 Apple Watch 上试一条普通系统通知 | [主屏幕与通知](docs/SETUP.md#主屏幕-web-app-与-apple-通知) |
| 复跑「只听声音猜哭因」和「结合上下文留线索」的实验 | [哭声研究复现](docs/CRY_RESEARCH.md) |

## 可选模型从哪里下载

- **看图问答**用京东 JoyAI-VL-Interaction。可直接下载 [INT4 权重](https://huggingface.co/jdopensource/JoyAI-VL-Interaction-INT4)，按上游说明启动兼容的本地视觉服务。
- **朗读回答**用 [Qwen3-TTS 1.7B CustomVoice GGUF](https://huggingface.co/sakasegawa/Qwen3-TTS-12Hz-1.7B-CustomVoice-GGUF) 和 [speech.cpp](https://github.com/nyosegawa/speech.cpp/releases/tag/v0.11.0)。录音转文字由独立的 Sherpa-ONNX 模型处理。

各模型的地址、启动方式和接入步骤见 [搭建指南](docs/SETUP.md#接入本地模型)。下载的源码里有看护网页、服务和模型接入代码，权重从各自上游获取。

## 数据怎么走

```mermaid
flowchart LR
    camera["局域网 RTSP / 合成画面"] --> home["家庭电脑"]
    home -->|"新鲜 JPEG"| browser["看护网页"]
    browser -->|"文字问题 / 主动录音"| home
    home -->|"最新一帧 + 文字问题"| vision["局域网视觉模型"]
    home -->|"回答文本"| speech["局域网语音服务"]
    home -->|"可选 · 手动测试内容"| push["Apple Web Push"]
```

- **画面。** 家庭端保留最近一帧，断流后撤下旧画面。网页不录像。运行时长从本次服务启动算起，刷新耗时测的是从浏览器发起画面请求到 JPEG 解码完成。
- **问答。** 支持接入本地 JoyAI 或兼容的带图问答服务。Sherpa 听写和 Qwen3-TTS 可以按需启用。录音提问由照护人主动点开。
- **通知。** 页内保留通用手动测试。启用 Apple Web Push 后，独立记录服务回执，设备实际是否显示要用真机核对。
- **哭声。** CED 声音事件检测、AST 随机森林实验、上下文线索回放都有独立入口。它们区分「听到了什么」和「还有什么值得去看一眼」，不会向设备发出哭因或安全结论。

## 复现结果

在三类各 6 段的探索样本里，冻结 AST 提声音特征、小型随机森林做分类，留一组评估猜中 **7/18**。事先约定的固定猜一类基线是 **6/18**。标签来自投稿者推测，分组来自 App 安装实例。这个差距只足够说明值得把实验记下来，无法据此判断真实家用效果。

看护原型用于画面观察和提醒验证。宝宝出现异常时请现场确认。

[搭建步骤](docs/SETUP.md) · [实验方法和限制](docs/CRY_RESEARCH.md) · [上游项目与许可](docs/THIRD_PARTY.md)

## 许可与商业授权

本项目自有代码采用 [PolyForm Noncommercial License 1.0.0](LICENSE)。符合许可的非商业用途免费，超出许可范围的商业使用需另行取得书面授权。具体方式见 [商业授权说明](COMMERCIAL_LICENSE.md)。第三方组件沿用各自的许可。
