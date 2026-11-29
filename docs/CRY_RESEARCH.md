# 哭声研究怎么复现

这里有三种不同的实验。声音事件检测尝试回答「这一小段像不像婴儿哭声」。AST 实验用录音去猜投稿标签。线索回放把已检测到的声音与画面和照护记录放在一起。三个结果分别看待。

## 一｜声音事件检测

用 [ced.cpp v0.2.0](https://github.com/localai-org/ced.cpp/releases/tag/v0.2.0) 加 [CED Tiny GGUF](https://huggingface.co/mudler/ced-gguf) 在本机运行。将 `ced-cli` 或 `ced-cli.exe` 与权重放在 `local/tools/ced/` 下，保留随上游二进制附带的文件。也可用 `CARE_CED_TOOL_DIR` 指向自己的工具目录。检测使用 AudioSet 的精确 `Baby cry, infant cry` 标签，通用哭声类独立处理。缺少目标分数或检测工具不可用时留为未知，输出分数未经校准。

准备一份 CSV 和已取得许可的本地片段。例子里的文件名需换成自己的测试素材。

```csv
file,label,contaminated
positive.wav,cry,false
neutral.wav,background,false
overlap.wav,playback_overlap,true
```

```bash
python -m scripts.cry_acoustic_experiment observe --manifest local/audio/manifest.csv --output local/cry-events.json
```

脚本把音频解码为 16 kHz 单声道，再记录基本声学特征和事件状态。每段最多 8 MiB、16 秒。工具会在其私有工作目录暂写 WAV，通常会在调用结束后清理。标为播放污染的片段不分类。曾在小样本回放中检出 6 段哭声中的 5 段，13 段负例均未触发。不同录音条件下应重新评估。

## 二｜只听录音，能猜中几类

这部分用预训练 [Audio Spectrogram Transformer](https://huggingface.co/MIT/ast-finetuned-audioset-10-10-0.4593) 生成特征。冻结 AST 权重，沿 token 维度聚合每段的表示，然后在每一个训练折拟合一个含 150 棵树的随机森林。每次留出一个完整分组，测试该组的录音。额外给出预先指定的固定类别基线和逐折训练多数类基线。两套基线分开列出。

### 从合成音开始

1. 安装研究依赖。需要 CUDA 时按 PyTorch 的设备安装说明选对应轮子。CPU 可以运行本实验。

   ```bash
   python -m pip install -r requirements-research.txt
   ```

2. 从上面的模型卡下载 AST 的 `model.safetensors`、`config.json`、`preprocessor_config.json` 到 `local/models/ast`。实验只按本机目录加载 Safetensors。
3. 生成 9 段完全合成的测试音与清单。它们使用人工频率，类别名称只是用来跑通代码。

   ```bash
   python -m scripts.generate_cry_fixtures
   ```

4. 运行。报告只包含聚合分数、混淆矩阵和分组数。

   ```bash
   python -m scripts.cry_acoustic_experiment benchmark --ast-dir local/models/ast --manifest local/synthetic-cry/manifest.csv --output local/synthetic-results.json --synthetic-control
   ```

### 用获准的真实样本评估

CSV 列为 `file,label,group_id`。标签为 `hunger`、`discomfort`、`isolation`。每类至少两个分组；同一婴儿、同一段哭闹切片应共享分组，不允许让同源片段同时进入训练和验证。清单引用的文件位于清单所在目录内，报告保存在忽略目录中。为真实研究去掉命令里的 `--synthetic-control`。保留采集者的授权和标签来源。

**一次探索的结果。** 在 [Donate-a-Cry 语料的固定修订](https://github.com/gveres/donateacry-corpus/tree/6baf5aca0460964ad072653585837f968a87c2af)中，原实验从 `hu`、`dc`、`lo` 各取 6 段，检查原始字节和解码 PCM 的重复，并限制每个 App 安装实例只入选 1 段。留一安装实例验证，AST 特征加随机森林猜中 **7/18**，固定猜 `hunger` 猜中 **6/18**。这个平衡样本仅有 18 段。原因来自投稿者猜测，安装实例无法确认对应哪位婴儿。按每一折的训练频率选多数类时，被留出样本所属类会少一条，因此 6/18 来自独立的固定类别基线。发布版用原样本回跑复核了这两个数字。

这里训练的是每一折里的小型分类器，权重不另行保存，AST 本身也未微调。音频、样本索引、分组 ID、逐样本预测和训练权重均由实验者自己保管。不同采集设置、标签可靠性和跨婴儿泛化需要新的设计与数据。

## 三｜回放「哭声 + 画面 + 照护记录」

准备两段有使用许可的短音频、在同目录新建一份案例 JSON。画面和记录是明确填写的模拟输入，请将文件名和时间换成能验证的片段。

```json
{
  "audio": [
    {"file": "clip-a.wav", "from": 0, "to": 3},
    {"file": "clip-b.wav", "from": 0, "to": 3}
  ],
  "scene": "feeding_cue",
  "records_seconds_ago": {"feeding": 1800}
}
```

```bash
python -m carewatch.cry_trial local/replay/case.json
```

场景可为 `feeding_cue`、`discomfort_cue`、`eyes_open`、`eyes_closed` 或 `null`。记录支持 `feeding`、`diaper`、`awake`、`asleep`。在音频和画面不变的情况下，去掉 `feeding` 记录重跑，对比进食候选与未知。重叠片段、播放声和数据过期时要重新准备可用输入。实际检测的是声音，候选是程序根据输入整理的线索。宝宝有明显异常时应现场检查。

相关研究也可以对照阅读。 [自然哭声的原始研究](https://pmc.ncbi.nlm.nih.gov/articles/PMC11332224/)
