"""Generate invented tones to test the experiment pipeline without any infant recordings."""
import argparse
import csv
import math
from pathlib import Path
import struct
import wave


LABELS = ("hunger", "discomfort", "isolation")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=Path("local/synthetic-cry"))
    args = parser.parse_args()
    args.directory.mkdir(parents=True, exist_ok=True)
    if any(args.directory.iterdir()):
        parser.error("Choose an empty directory for the generated clips.")
    with (args.directory / "manifest.csv").open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(("file", "label", "group_id"))
        for label_index, label in enumerate(LABELS):
            for replica in range(3):
                key = label_index * 3 + replica + 1
                name = f"tone-{key:02}.wav"
                frequency = 205 + label_index * 95 + replica * 7
                samples = [
                    round(6500 * math.sin(2 * math.pi * frequency * i / 16000)
                          * math.sin(math.pi * i / 16000) ** 2)
                    for i in range(16000)
                ]
                with wave.open(str(args.directory / name), "wb") as audio:
                    audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                    audio.writeframes(struct.pack("<16000h", *samples))
                writer.writerow((name, label, f"synthetic-{key:02}"))


if __name__ == "__main__":
    main()
