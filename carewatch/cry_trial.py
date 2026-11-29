"""Optional local cry cue replay using two classified windows and staged context."""
import json
import math
from pathlib import Path
import time



AUDIO_AGE = 12
SCENES = {"feeding_cue", "eyes_open", "discomfort_cue", "eyes_closed"}
DIRECTIONS = {
    "feeding_cue": ("feeding", "feeding", "画面见到疑似找奶动作；可先核对喂养记录和当前进食信号。", 10800),
    "discomfort_cue": ("comfort", "diaper", "画面见到疑似不适动作；结合尿布记录，可到现场核对衣物、尿布或环境。", 10800),
    "eyes_open": ("attention", "awake", "画面已睁眼，照护者也记录了刚醒；可以过去看看是否需要回应。", 300),
}
UNKNOWN = "现有声音、画面或照护记录不足以判断原因，请到现场看一下。"


def timing(value):
    return type(value) in (int, float) and math.isfinite(value)


def observation(scene, records, start, end, source):
    candidate, reason, when = None, UNKNOWN, None
    if scene in DIRECTIONS:
        label, kind, explanation, maximum = DIRECTIONS[scene]
        record = records.get(kind)
        asleep = records.get("asleep")
        contradiction = scene == "eyes_open" and timing(asleep) and timing(record) and record <= asleep <= end
        if timing(record) and 0 <= end - record <= maximum and not contradiction:
            candidate, reason, when = label, explanation, record
    return {
        "sound": "cry",
        "source": source,
        "occurred_at": start,
        "observed_at": when,
        "candidate": candidate,
        "reason": reason,
    }


def audio_state(segments, now):
    if not segments or not timing(segments[-1].get("end")) or not -1 <= now - segments[-1]["end"] <= AUDIO_AGE:
        return "unavailable"
    newest = segments[-1].get("state")
    if newest == "absent":
        return "quiet"
    if len(segments) != 2 or any(s.get("state") != "present" for s in segments):
        return "waiting"
    first, last = segments
    stamps = first.get("start"), first["end"], last.get("start"), last["end"]
    if not all(timing(stamp) for stamp in stamps):
        return "waiting"
    start, middle, next_start, end = stamps
    if start < middle <= next_start < end and next_start - middle <= 1.25:
        return "observation"
    return "waiting"


def trial_case(path):
    """Process one private case file. Context is fixture input, never a fixed result."""
    from .media import decode_audio_with_pcm
    from .sound import classify_pcm

    if path.stat().st_size > 4096:
        raise ValueError("Replay case is too large")
    case = json.loads(path.read_text(encoding="utf-8-sig"))
    entries, ages = case["audio"], case.get("records_seconds_ago", {})
    scene = case.get("scene")
    if (not isinstance(entries, list) or len(entries) != 2 or not isinstance(ages, dict)
            or scene not in (*SCENES, None)
            or any(k not in {"awake", "asleep", "feeding", "diaper"} or not timing(v)
                   or not 0 <= v <= 86400 for k, v in ages.items())):
        raise ValueError("Use two nonoverlapping clip sections and structured staged context")

    segments, clock = [], time.time()
    decoded = {}
    previous = None
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Use a file and explicit clip boundaries")
        source = (path.parent / entry["file"]).resolve(strict=True)
        lo, hi = entry["from"], entry["to"]
        if (not source.is_relative_to(path.parent) or source.stat().st_size > 5 * 1024 * 1024
                or not timing(lo) or not timing(hi) or not 0 <= lo < hi <= 16):
            raise ValueError("Replay must refer to a bounded local sample")
        if source not in decoded:
            decoded[source] = decode_audio_with_pcm(source.read_bytes())[1]
        pcm = decoded[source]
        if int(hi * 16000) > len(pcm):
            raise ValueError("Replay section exceeds the recorded sample")
        if previous and source == previous[0] and lo < previous[1]:
            raise ValueError("Replay sections overlap or are out of order")
        previous = source, hi
        result = classify_pcm(pcm[int(lo * 16000):int(hi * 16000)])
        end = clock + (hi - lo)
        if not result["available"]:
            return {"state": "unavailable"}
        segments.append({"start": clock, "end": end, "state": result["target"]["state"]})
        clock = end

    now = time.time()
    offset = now - clock
    for segment in segments:
        for boundary in ("start", "end"):
            segment[boundary] += offset
    state = audio_state(segments, now)
    if state != "observation":
        return {"state": state}
    records = {k: now - age for k, age in ages.items()}
    return {"state": state, "observation": observation(scene, records, segments[0]["start"], now, "replay")}


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    args = parser.parse_args()
    try:
        result = trial_case(args.case.resolve())
    except (OSError, ValueError, KeyError, TypeError):
        parser.error("Could not read this local replay case. Use the case format in the research guide.")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
