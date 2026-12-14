"""Compare the application with the independently installed Basic Pitch 0.4.0."""

from pathlib import Path
from tempfile import TemporaryDirectory
import sys

from basic_pitch.inference import Model, run_inference
from basic_pitch.note_creation import model_output_to_notes
import numpy as np
import onnxruntime as ort
import soundfile as sf

from motor_sound.transcription import BasicPitch, RATE, decode, open_audio


def check(model, paths):
    engine, official = BasicPitch(), Model(model)
    threads = ort.SessionOptions()
    threads.intra_op_num_threads = threads.inter_op_num_threads = 1
    official.model = ort.InferenceSession(str(model), threads, providers=["CPUExecutionProvider"])
    with TemporaryDirectory() as temporary:
        wav = Path(temporary) / "same-input.wav"
        for path in paths:
            samples = open_audio(path)
            sf.write(wav, samples, RATE, subtype="FLOAT")
            reference, actual = run_inference(wav, official), engine.infer(samples)
            delta = max(float(np.max(np.abs(reference[key] - actual[key]))) for key in reference)
            assert delta < 5e-5, delta
            _, events = model_output_to_notes(reference, .5, .3, include_pitch_bends=False)
            expected = sorted((round(a, 7), round(b, 7), int(n)) for a, b, n, *_ in events)
            notes = sorted((round(n.start, 7), round(n.end, 7), n.note)
                           for n in decode(actual, len(samples) / RATE))
            assert expected == notes, (expected, notes)
            print(f"{path.parent.name}: {len(notes)} identical note events, max activation delta {delta:g}")


if __name__ == "__main__":
    check(Path(sys.argv[1]), list(map(Path, sys.argv[2:])))
