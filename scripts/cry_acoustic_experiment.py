"""Offline acoustics experiment. Run as python -m scripts.cry_acoustic_experiment.

The observe CSV requires file,label (and optional contaminated=true for clipped
playback overlaps). The benchmark CSV requires file,label,group_id and uses a
locally staged AST checkpoint. Paths in a CSV are relative to that CSV.
Only include audio cleared for this experiment. Reports belong in ignored
local/ or data/ and exclude audio, file paths, infant IDs and predictions by ID.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

import numpy as np

from carewatch.media import decode_audio_with_pcm
from carewatch import sound

ROOT = Path(__file__).resolve().parents[1]
NEED_LABELS = ("hunger", "discomfort", "isolation")


def read_manifest(path, required):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not set(required).issubset(reader.fieldnames or ()):
            raise ValueError("CSV requires " + ", ".join(required))
        rows = list(reader)
    if not rows or any(not row[key] for row in rows for key in required):
        raise ValueError("CSV needs at least one row and no empty required fields")
    return rows


def read_audio(manifest, row, checksums=None):
    path = (manifest.parent / row["file"]).resolve()
    if not path.is_relative_to(manifest.parent.resolve()):
        raise ValueError("Audio paths must remain within the manifest directory")
    with path.open("rb") as stream:
        data = stream.read(8 * 1024 * 1024 + 1)
    if len(data) > 8 * 1024 * 1024:
        raise ValueError("Use audio clips up to 8 MiB and 16 seconds")
    if checksums is not None:
        identity = hashlib.sha256(data).digest()
        if identity in checksums:
            raise ValueError("A byte-identical audio file appears multiple times")
        checksums.add(identity)
    return decode_audio_with_pcm(data)


def acoustic_features(pcm):
    """Describe audible energy and its gaps without trying to assign a cause."""
    rate = sound.SAMPLE_RATE
    window = rate // 50
    pad = (-pcm.size) % window
    counts = np.minimum(window, pcm.size - np.arange(0, pcm.size, window))
    frames = np.pad(pcm, (0, pad)).astype(np.float64).reshape(-1, window)
    energy = np.sum(frames ** 2, axis=1) / counts
    dbfs = 10 * np.log10(np.maximum(energy, 1e-16))
    gate = max(-55.0, float(dbfs.max()) - 24.0)
    active = dbfs >= gate
    changes = np.flatnonzero(np.diff(np.r_[False, active, False]))
    starts, ends = changes[::2], changes[1::2]
    gaps = starts[1:] - ends[:-1]
    return {
        "energy_gate_dbfs": round(gate, 1),
        "active_seconds": round(float(counts[active].sum()) / rate, 3),
        "interior_gaps_180ms": int(np.sum(gaps >= 9)),
        "longest_interior_gap_ms": int(gaps.max() * 20) if len(gaps) else None,
    }


def observe(args):
    if args.ced_cli:
        sound.CLI_CANDIDATES = (args.ced_cli.resolve(strict=True),)
        sound.MODEL_CANDIDATES = (args.ced_model.resolve(strict=True),)
    results = []
    states = {}
    for index, row in enumerate(read_manifest(args.manifest, ("file", "label")), 1):
        contaminated = (row.get("contaminated") or "").strip().lower() == "true"
        base, pcm = read_audio(args.manifest, row)
        pcm, error = sound.validate_pcm(pcm, sound.SAMPLE_RATE)
        if error:
            raise ValueError(f"Invalid PCM at CSV row {index}: {error}")
        result = sound.classify_pcm(pcm, contaminated=contaminated)
        state = result["error"] or result["target"]["state"]
        states.setdefault(row["label"], Counter())[state] += 1
        results.append({
            "row": index,
            "test_label": row["label"],
            "duration_seconds": base["duration_seconds"],
            "rms_dbfs": None if contaminated else base["rms_dbfs"],
            "acoustics": None if contaminated else acoustic_features(pcm),
            "ced_state": state,
            "ced_uncalibrated_score": result["target"]["score"],
        })
    return {"experiment": "observed_acoustics", "counts": states, "rows": results}


def score_predictions(truth, predicted):
    matrix = {
        actual: {guess: 0 for guess in NEED_LABELS} for actual in NEED_LABELS
    }
    for actual, guess in zip(truth, predicted, strict=True):
        matrix[actual][guess] += 1
    recalls = {}
    for label, guesses in matrix.items():
        support = sum(guesses.values())
        recalls[label] = round(guesses[label] / support, 4) if support else None
    return {
        "accuracy": round(float(np.mean(truth == predicted)), 4),
        "recall": recalls,
        "confusion": matrix,
    }


def benchmark(args):
    import torch
    from sklearn.dummy import DummyClassifier
    from sklearn.ensemble import RandomForestClassifier
    from transformers import ASTFeatureExtractor, ASTModel

    rows = read_manifest(args.manifest, ("file", "label"))
    # Read older manifests which called this column infant_id.
    group_key = "group_id" if "group_id" in rows[0] else "infant_id"
    if any(not (row.get(group_key) or "").strip() for row in rows):
        raise ValueError("Provide a non-empty group_id on every row")
    truth = np.array([row["label"] for row in rows])
    groups = np.array([row[group_key].strip() for row in rows])
    group_names = np.unique(groups)
    if set(truth) != set(NEED_LABELS):
        raise ValueError("Provide groups labelled hunger, discomfort, and isolation")
    if any(len(np.unique(groups[truth == label])) < 2 for label in NEED_LABELS):
        raise ValueError("Each label needs at least two distinct groups")
    paths = {(args.manifest.parent / row["file"]).resolve() for row in rows}
    if len(paths) != len(rows):
        raise ValueError("Each audio file may appear only once")

    directory = args.ast_dir.resolve(strict=True)
    if not directory.is_dir():
        raise ValueError("Pass a local directory containing the AST checkpoint")
    extractor = ASTFeatureExtractor.from_pretrained(directory, local_files_only=True)
    if args.device == "cuda" and not torch.cuda.is_available():
        raise ValueError("CUDA requested but unavailable")
    model = ASTModel.from_pretrained(directory, local_files_only=True, use_safetensors=True).to(args.device).eval()

    chunks = []
    checksums = set()
    with torch.inference_mode():
        for start in range(0, len(rows), 8):
            samples = [read_audio(args.manifest, row, checksums)[1] for row in rows[start:start + 8]]
            inputs = extractor(samples, sampling_rate=sound.SAMPLE_RATE, return_tensors="pt")
            inputs = {key: value.to(args.device) for key, value in inputs.items()}
            chunks.append(model(**inputs).last_hidden_state.mean(dim=1).cpu().numpy())
    features = np.concatenate(chunks)
    expected = np.empty_like(truth)
    predicted = np.empty_like(truth)
    baseline_scores = []
    model_scores = []
    for group in group_names:
        test = groups == group
        train = ~test
        baseline = DummyClassifier(strategy="most_frequent").fit(features[train], truth[train])
        classifier = RandomForestClassifier(
            n_estimators=150, random_state=22, class_weight="balanced", n_jobs=2
        ).fit(features[train], truth[train])
        expected[test] = baseline.predict(features[test])
        predicted[test] = classifier.predict(features[test])
        model_scores.append(float(np.mean(truth[test] == predicted[test])))
        baseline_scores.append(float(np.mean(truth[test] == expected[test])))
    return {
        "experiment": "ast_random_forest_leave_one_group_out",
        "input_kind": "synthetic_controls" if args.synthetic_control else "labelled_recordings",
        "held_out_groups": int(len(group_names)),
        "samples": int(len(rows)),
        "ast": {
            **score_predictions(truth, predicted),
            "mean_accuracy_by_group": round(float(np.mean(model_scores)), 4),
        },
        "fold_training_majority": {
            **score_predictions(truth, expected),
            "mean_accuracy_by_group": round(float(np.mean(baseline_scores)), 4),
        },
        "fixed_class_baseline": {
            "label": args.fixed_class,
            **score_predictions(truth, np.full_like(truth, args.fixed_class)),
        },
        "scope": (
            "Generated fixtures exercise the pipeline; no infant recordings evaluated."
            if args.synthetic_control
            else "Research context labels; no clinical or household accuracy claim."
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    observed = modes.add_parser("observe")
    observed.add_argument("--ced-cli", type=Path)
    observed.add_argument("--ced-model", type=Path)
    evaluated = modes.add_parser("benchmark")
    evaluated.add_argument("--ast-dir", type=Path, required=True)
    evaluated.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    evaluated.add_argument("--fixed-class", choices=NEED_LABELS, default="hunger")
    evaluated.add_argument("--synthetic-control", action="store_true",
                           help="Mark generated fixtures as pipeline smoke tests")
    for mode in (observed, evaluated):
        mode.add_argument("--manifest", type=Path, required=True)
        mode.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "observe" and bool(args.ced_cli) != bool(args.ced_model):
        parser.error("--ced-cli and --ced-model must be supplied together")
    output = args.output.resolve()
    if output.suffix.lower() != ".json" or not any(
        output.is_relative_to(ROOT / name) for name in ("local", "data")
    ):
        parser.error("Write the JSON report under this checkout's ignored local/ or data/")
    try:
        report = observe(args) if args.mode == "observe" else benchmark(args)
    except OSError:
        parser.error("A local input or tool could not be read. Check the written instructions.")
    except ValueError as exc:
        parser.error(f"Invalid audio or experiment configuration: {exc}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


if __name__ == "__main__":
    main()
