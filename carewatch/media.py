import io
import math

import av
import numpy as np


def decode_audio_with_pcm(raw):
    """解码并同时返回 PCM，供声音分类复用同一次解码结果。

    调用方负责标记已知的播报污染，解码不自动运行分类。
    """
    blocks = []
    with av.open(io.BytesIO(raw)) as container:
        if not container.streams.audio:
            raise ValueError('没有可解码音轨')
        resampler = av.AudioResampler(format='fltp', layout='mono', rate=16000)
        count = 0
        for frame in container.decode(audio=0):
            for out in resampler.resample(frame):
                block = out.to_ndarray().flatten()
                count += len(block)
                if count > 16 * 16000:
                    raise ValueError('音频片段超过16秒上限；请保持前台并重新开始')
                blocks.append(block)
        for out in resampler.resample(None):
            block = out.to_ndarray().flatten()
            count += len(block)
            if count > 16 * 16000:
                raise ValueError('音频片段超过 16 秒上限')
            blocks.append(block)
    if not blocks:
        raise ValueError('音频为空')
    pcm = np.concatenate(blocks)
    rms = float(np.sqrt(np.mean(pcm.astype(np.float64) ** 2)))
    features = {'decoded': True, 'sample_rate': 16000, 'duration_seconds': round(len(pcm)/16000, 3),
                'rms_dbfs': round(20*math.log10(max(rms, 1e-8)), 1),
                'peak': round(float(np.max(np.abs(pcm))), 4),
                'source': 'PyAV decoded PCM; deterministic RMS/peak',
                'semantic_status': '尚未分析哭声或语音语义', 'confidence': None,
                'limitation': '音量不是哭声分类；安静、缺音轨和受播报污染分别记录'}
    return features, pcm
