"""Export only named original corpus examples for the portable demo."""

import shutil
import sys
from pathlib import Path

import soundfile as sf

EXAMPLES = ("piano_line", "piano_chords", "duet", "trio", "game", "rock_pop")


def export(root, target):
    for name in EXAMPLES:
        source = root / name
        output = target / name
        output.mkdir(parents=True, exist_ok=True)
        audio, rate = sf.read(source / "mix.wav", dtype="float32", always_2d=True)
        sf.write(output / "mix.flac", audio.mean(axis=1), rate)
        for title in ("reference", "POLY", "MUSIC"):
            shutil.copyfile(source / f"{title}.mid", output / f"{title}.mid")


if __name__ == "__main__":
    export(Path(sys.argv[1]), Path(sys.argv[2]))
