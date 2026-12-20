"""Smoke-test the extracted application with a restricted Windows PATH."""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import wave
from array import array
from pathlib import Path
from zipfile import ZipFile


def launch(executable, report, cwd, env, audio=None):
    args = [str(executable), "--smoke-report", str(report)]
    if audio:
        args.extend(("--smoke-audio", str(audio)))
    completed = subprocess.run(args, cwd=cwd, env=env, timeout=60)
    if not report.is_file():
        raise RuntimeError(f"{executable.name} exited with code {completed.returncode} before writing a report")
    result = json.loads(report.read_text(encoding="utf-8"))
    if completed.returncode or "error" in result:
        raise RuntimeError(f"{executable.name} verification failed: {result}")
    return result


def verify(archive, report, previous=None):
    with tempfile.TemporaryDirectory(prefix="Motor_Sound-検証-") as temporary:
        parent = Path(temporary)
        with ZipFile(archive) as package:
            names = package.namelist()
            files = [name for name in names if "/samples/" in name and name.endswith(".mid")]
            assert sum(name.count("/") == 2 for name in files) == 13
            assert any(name.endswith("/studio_comparison/canon.flac") for name in names)
            assert len([name for name in names if "/ai_comparison/" in name and name.endswith(".flac")]) == 6
            assert not any("/data/" in name or name.endswith((".csv", ".log", "local.json")) for name in names)
            assert any("_portaudiowpatch" in name and name.endswith(".pyd") for name in names)
            assert any("numpy.libs/" in name and name.endswith(".dll") for name in names)
            assert any(name.endswith("/basic_pitch.onnx") for name in names)
            assert any("onnxruntime" in name and name.endswith((".dll", ".pyd")) for name in names)
            assert any("sndfile" in name and name.endswith(".dll") for name in names)
            assert package.testzip() is None
            package.extractall(parent)
        app = parent / "Motor_Sound_Player"
        executable = app / "Motor_Sound_Player.exe"
        system = Path(os.environ["SystemRoot"])
        env = {key: value for key, value in os.environ.items() if key.upper() not in {
            "PYTHONHOME", "PYTHONPATH", "TCL_LIBRARY", "TK_LIBRARY", "VIRTUAL_ENV"}}
        env.update(PATH=str(system / "System32"), PYTHONHOME=str(parent / "nonexistent-python"),
                   PYTHONPATH=str(parent / "nonexistent-imports"), HTTP_PROXY="http://127.0.0.1:1",
                   HTTPS_PROXY="http://127.0.0.1:1")
        wav = parent / "評価音声.wav"
        with wave.open(str(wav), "wb") as output:
            output.setparams((1, 2, 22050, 0, "NONE", "not compressed"))
            samples = array("h", (int(8000 * math.sin(2 * math.pi * 440 * i / 22050) * min(i / 700, 1))
                                  for i in range(16000)))
            output.writeframes(b"\0" * 4400 + samples.tobytes() + b"\0" * 10000)
        records = []
        for run in range(2):
            smoke = parent / f"検証結果-{run}.json"
            result = launch(executable, smoke, parent, env, wav)
            assert result["frozen"] and result["python_dll"] and result["preview"]
            assert result["voices"] == 3 and result["samples"] == 13 and result["connection_error_shown"]
            assert result["version"] == "0.9.0" and set(result["audio_preview_notes"]) == {60, 69, 76}
            assert result["h1_preview"] == "HDD制御" and result["h1_steps"] == 12
            assert result["tone_locked"] and result["burst_us"] == 4546 and result["on_us"] == 840
            assert result["log_exported"] and result["ports"] == 0
            assert 69 in result["ai_notes"] and result["ai_events"] >= 1
            assert result["audio_tab"] == "リアルタイム音声" and "A4" in result["audio_preview_label"]
            assert result["studio_tab"] == "AI採譜・編曲" and 69 in result["studio_notes"]
            assert result["studio_events"] >= 1 and result["studio_preview_rendered"]
            records.append(result)
        assert records[0]["restored_memo"] == ""
        assert records[1]["restored_memo"] == "日本語の保存確認"
        if previous:
            old = parent / "旧版"
            new = parent / "移行後"
            with ZipFile(previous) as package:
                package.extractall(old)
            with ZipFile(archive) as package:
                package.extractall(new)
            original = old / "Motor_Sound_Player"
            updated = new / "Motor_Sound_Player"
            old_record = launch(original / executable.name, parent / "旧版結果.json", parent, env)
            shutil.copytree(original / "data", updated / "data")
            new_record = launch(updated / executable.name, parent / "移行結果.json", parent, env)
            assert old_record["version"] == "0.8.0" and new_record["version"] == "0.9.0"
            assert new_record["restored_memo"] == "日本語の保存確認" and new_record["voices"] == 3
            records.append({"upgrade_from": old_record["version"], "upgrade_to": new_record["version"],
                            "restored_memo": new_record["restored_memo"], "preview_voices": new_record["voices"]})
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Portable app: MIDI, FFT, offline ONNX, Studio and settings migration passed.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
