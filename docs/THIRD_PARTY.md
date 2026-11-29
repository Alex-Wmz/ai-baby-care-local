# 上游项目与许可

本项目通过 Python 包、局域网 API 或本机命令行接入下面的组件。各组件由使用者从各自上游取得并按其许可使用。

| 组件 | 用途和来源 |
| --- | --- |
| PyAV、Pillow、NumPy | 解码、绘制合成演示、音频计算。 [PyAV](https://github.com/PyAV-Org/PyAV) · [Pillow](https://github.com/python-pillow/Pillow) · [NumPy](https://github.com/numpy/numpy) |
| FastAPI、Uvicorn、aiohttp | 局域网网页、本地模型调用。 [FastAPI](https://github.com/fastapi/fastapi) · [Uvicorn](https://github.com/encode/uvicorn) · [aiohttp](https://github.com/aio-libs/aiohttp) |
| pywebpush | 普通 Web Push 加密与发送。 [pywebpush](https://github.com/web-push-libs/pywebpush) |
| JoyAI-VL-Interaction | 可独立部署的京东视觉语言模型。上游提供源码、模型和运行说明。 [京东项目主页](https://github.com/jd-opensource/JoyAI-VL-Interaction) |
| Sherpa-ONNX、Qwen3-TTS、speech.cpp | 可选的本地听写和分段合成。模型文件另取，量化权重遵循其模型卡及原始模型许可。 [Sherpa-ONNX](https://github.com/k2-fsa/sherpa-onnx) · [Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS) · [speech.cpp](https://github.com/nyosegawa/speech.cpp) |
| CED / ced.cpp | 可选声音事件分类。 [运行程序](https://github.com/localai-org/ced.cpp) · [权重](https://huggingface.co/mudler/ced-gguf) |
| 音频研究依赖 | AST 模型卡标明 BSD-3-Clause。随机森林由 scikit-learn 实现。 [AST](https://huggingface.co/MIT/ast-finetuned-audioset-10-10-0.4593) · [PyTorch](https://github.com/pytorch/pytorch) · [Transformers](https://github.com/huggingface/transformers) · [scikit-learn](https://github.com/scikit-learn/scikit-learn) |
| Donate-a-Cry | 原始数据库标明 ODbL 1.0，个别内容适用 Database Contents License。本文记录了聚合结果。 [语料原仓库及许可说明](https://github.com/gveres/donateacry-corpus#license) |

仓库的运行资产仅包含自制通用图标和合成演示截图。模型、推理程序二进制、研究录音和预训练权重由各自来源提供。
