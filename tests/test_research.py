import json
import time

import numpy as np
import pytest

from carewatch.cry_trial import audio_state, observation, trial_case
from scripts.cry_acoustic_experiment import read_audio, score_predictions


def test_context_changes_only_candidate():
    now = time.time()
    supplied = observation("feeding_cue", {"feeding": now - 240}, now - 6, now, "replay")
    missing = observation("feeding_cue", {}, now - 6, now, "replay")
    assert supplied["candidate"] == "feeding"
    assert missing["candidate"] is None
    assert supplied["sound"] == missing["sound"] == "cry"
    assert audio_state([], now) == "unavailable"
    assert audio_state([{"end": now, "state": "unknown"}], now) == "waiting"
    assert observation("eyes_open", {"awake": now - 50, "asleep": now - 5},
                       now - 10, now, "replay")["candidate"] is None


def test_replay_refuses_audio_outside_case(tmp_path):
    outside = tmp_path / "outside.wav"
    outside.touch()
    replay = tmp_path / "case"
    replay.mkdir()
    cfg = replay / "example.json"
    entry = {"file": "../outside.wav", "from": 0, "to": 1}
    cfg.write_text(json.dumps({"audio": [entry, entry]}), encoding="utf-8")
    with pytest.raises(ValueError, match="bounded local"):
        trial_case(cfg)
    with pytest.raises(ValueError, match="within the manifest directory"):
        read_audio(replay / "manifest.csv", entry)


def test_constant_comparator_is_explicit():
    truth = np.array(["hunger", "discomfort", "isolation"])
    predicted = np.full_like(truth, "hunger")
    score = score_predictions(truth, predicted)
    assert score["accuracy"] == 0.3333 and score["recall"]["hunger"] == 1.0
