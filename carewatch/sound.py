"""本地声音事件分类（ced.cpp / ced-gguf）。

职责边界：
- 完全本地 CPU 推理，不联网，不上传音频。
- 只输出声音事件标签与分数，**不做需求判断**：能说"检测到哭声这件事本身"，
  说不出"饿了/困了/疼了"，也不能用来解释"为什么变安静"。

关于分数的三条硬规则（2026-11-01 修订，针对上一版的缺陷）：
1. `baby_cry` **只认精确标签** ``Baby cry, infant cry``。``Crying, sobbing``、
   ``Whimper`` 等属于"通用哭声"，另列在 ``generic_cry``，**不自动归给宝宝**
   —— 成人啜泣、影视片段同样会命中这些标签。
2. 读取足够多的类别后再取值。目标标签不在读取范围内时，返回 ``state='unknown'``
   且 ``score=None``，**绝不填 0**——"没看到"和"确定没有"是两件事。
3. 分数**未校准**。它只是模型 logits 的归一化结果，不是概率意义上的置信度。
   低分不保证没有哭声，高分也不等于确认。

失败语义：空输出、格式损坏、NaN、越界、工具缺失、超时，一律 ``available=False``
并带机器可读的 ``error`` 类别。**不把 stderr、绝对路径或临时文件名外传**给手机或模型。
"""

from __future__ import annotations

import math
import os
import subprocess
import uuid
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
TOOL_DIR = Path(os.environ['CARE_CED_TOOL_DIR']).resolve() if os.environ.get('CARE_CED_TOOL_DIR') else (
    ROOT / 'local' / 'tools' / 'ced'
)

CLI_CANDIDATES = (
    TOOL_DIR / 'ced-v0.2.0-bin-win-cpu-x64' / 'ced-cli.exe',
    TOOL_DIR / 'ced-cli.exe',
    TOOL_DIR / 'ced-cli',
)
MODEL_CANDIDATES = (
    TOOL_DIR / 'ced-tiny-q8_0.gguf',
    TOOL_DIR / 'ced-mini-q8_0.gguf',
)

TIMEOUT = 5.0
# 读足够多的类别，才能区分"目标标签不存在"与"目标标签分数低"。
TOP_K = 50
# 只接受与解码链路一致的 16 kHz 单声道浮点 PCM；不做重采样，也不改 WAV 头伪装。
SAMPLE_RATE = 16000
# 目标标签：必须精确匹配（AudioSet 中的原名）
TARGET_LABEL = 'baby cry, infant cry'
# 通用哭声类：可以来自成人或影视，不自动归因于宝宝
GENERIC_CRY = ('crying, sobbing', 'whimper', 'baby cry', 'crying')


def _first(paths):
    for p in paths:
        if p.is_file():
            return p
    return None


def available() -> bool:
    return bool(_first(CLI_CANDIDATES) and _first(MODEL_CANDIDATES))


def _failed(code: str) -> dict:
    """统一失败形状。不含路径、stderr 或原始输出。"""
    return {'available': False, 'error': code,
            'target': {'label': TARGET_LABEL, 'score': None, 'state': 'unknown', 'calibrated': False},
            'generic_cry': [], 'top': [], 'calibrated': False,
            'note': '声音分类不可用；不能据此推断安静或没有哭声'}


def contaminated_result(reason: str = '') -> dict:
    """播报污染的统一结果形状。

    既用于分类前的已知污染，也用于「分类完成后才发现污染」和「污染回执迟到」
    的作废路径——三种情形必须给出同一种形状，前端只认 `error='contaminated'`。
    """
    note = '该片段含播报污染，声音标签已作废；不能据此推断安静或没有哭声'
    if reason:
        note = f'{note}（{reason}）'
    return {'available': False, 'error': 'contaminated',
            'target': {'label': TARGET_LABEL, 'score': None, 'state': 'unknown', 'calibrated': False},
            'generic_cry': [], 'top': [], 'calibrated': False, 'note': note}


def validate_pcm(pcm, sample_rate):
    """在任何裁剪/转 int16 之前校验输入。

    返回 ``(array, None)`` 或 ``(None, error_code)``。必须先于外部工具调用，
    否则 NaN 会被 ``astype(int16)`` 静默变成 0，再被当成"安静的音频"分类。
    """
    try:
        rate = int(sample_rate)
    except (TypeError, ValueError):
        return None, 'bad_sample_rate'
    if rate != SAMPLE_RATE:
        return None, 'bad_sample_rate'
    try:
        arr = np.asarray(pcm)
    except Exception:                             # noqa: BLE001
        return None, 'bad_pcm'
    if arr.ndim != 1 or arr.size == 0:
        return None, 'bad_pcm'
    if not (np.issubdtype(arr.dtype, np.floating) or np.issubdtype(arr.dtype, np.integer)):
        return None, 'bad_pcm'
    try:
        if not bool(np.isfinite(arr).all()):
            return None, 'bad_pcm'
    except TypeError:
        return None, 'bad_pcm'
    return arr.astype(np.float32, copy=False), None


def _parse(text: str) -> list[tuple[str, float]]:
    """解析 ced-cli 输出。无法解析的行直接跳过，不猜测。"""
    tags = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            continue
        try:
            score = float(parts[0])
        except ValueError:
            continue
        # NaN / inf / 越界一律视为坏输出
        if not math.isfinite(score) or score < 0.0 or score > 1.0:
            return []
        tags.append((parts[1].strip(), score))
    return tags


def classify_pcm(pcm, sample_rate: int = 16000, contaminated: bool = False) -> dict:
    """对 16 kHz 单声道浮点 PCM 做声音事件分类。永不抛出。"""
    if contaminated:
        # 已知播报污染：不分类，直接标未知，避免把播报声当成环境声
        return contaminated_result()

    # 校验必须在裁剪/转 int16 之前，也必须早于任何外部工具调用。
    samples, pcm_error = validate_pcm(pcm, sample_rate)
    if pcm_error:
        return _failed(pcm_error)

    cli = _first(CLI_CANDIDATES)
    model = _first(MODEL_CANDIDATES)
    if not cli or not model:
        return _failed('tool_missing')

    tmp = None
    try:
        # ced-cli 用 ANSI 解析 argv，含中文的绝对路径会被读成乱码。
        # 因此 cwd 切到 CLI 目录，模型与 WAV 一律走相对路径。
        cli_dir = cli.parent
        work = cli_dir / '_work'
        work.mkdir(parents=True, exist_ok=True)
        # 每次调用独立命名，避免并发互相覆盖
        name = f'{uuid.uuid4().hex}.wav'
        tmp = work / name

        # 输入已在 validate_pcm 里确认是有限、单声道、16 kHz；这里只做裁剪与量化。
        pcm16 = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
        with wave.open(str(tmp), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sample_rate)
            w.writeframes(pcm16.tobytes())

        model_rel = os.path.relpath(model, cli_dir)
        wav_rel = os.path.relpath(tmp, cli_dir)
        flags = 0x08000000 if os.name == 'nt' else 0  # CREATE_NO_WINDOW

        proc = subprocess.run(
            [str(cli), 'classify', model_rel, wav_rel, '--top-k', str(TOP_K)],
            cwd=str(cli_dir), capture_output=True, timeout=TIMEOUT, creationflags=flags,
        )
        if proc.returncode != 0:
            return _failed('tool_failed')

        text = proc.stdout.decode('utf-8', 'replace')
        if not text.strip():
            return _failed('empty_output')
        tags = _parse(text)
        if not tags:
            return _failed('bad_output')

        lowered = [(label.lower(), score, label) for label, score in tags]
        target_score = next((s for low, s, _ in lowered if low == TARGET_LABEL), None)
        generic = []
        for low, score, label in lowered:
            if low == TARGET_LABEL:
                continue
            if any(g == low or low.startswith(g) for g in GENERIC_CRY):
                generic.append({'label': label, 'score': round(score, 4)})

        # 目标标签在读取范围内才给分数；否则 unknown，不是 0
        state = 'unknown' if target_score is None else ('present' if target_score >= 0.3 else 'absent')

        return {
            'available': True,
            'error': None,
            'target': {'label': 'Baby cry, infant cry',
                       'score': None if target_score is None else round(target_score, 4),
                       'state': state, 'calibrated': False},
            'generic_cry': sorted(generic, key=lambda t: -t['score'])[:3],
            'top': [{'label': label, 'score': round(score, 4)} for label, score in tags[:5]],
            'classes_read': len(tags),
            'calibrated': False,
            'note': '分数未校准，低分不保证没有哭声；generic_cry 可能来自成人或影视，不归因于宝宝',
        }
    except subprocess.TimeoutExpired:
        return _failed('timeout')
    except Exception:                             # noqa: BLE001
        return _failed('internal')
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
