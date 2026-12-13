"""Smoke-test the extracted application with a restricted Windows PATH."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile


def verify(archive, report, previous=None):
    with tempfile.TemporaryDirectory(prefix="Motor_Sound-検証-") as temporary:
        parent = Path(temporary)
        with ZipFile(archive) as package:
            names = package.namelist()
            assert len([name for name in names if "/samples/" in name and name.endswith(".mid")]) == 13
            assert not any("/data/" in name or name.endswith((".csv", ".log", "local.json")) for name in names)
            assert any("_portaudiowpatch" in name and name.endswith(".pyd") for name in names)
            assert any("numpy.libs/" in name and name.endswith(".dll") for name in names)
            assert package.testzip() is None
            package.extractall(parent)
        app = parent / "Motor_Sound_Player"
        executable = app / "Motor_Sound_Player.exe"
        system = Path(os.environ["SystemRoot"])
        env = {key: value for key, value in os.environ.items() if key.upper() not in {
            "PYTHONHOME", "PYTHONPATH", "TCL_LIBRARY", "TK_LIBRARY", "VIRTUAL_ENV"}}
        env.update(PATH=str(system / "System32"), PYTHONHOME=str(parent / "nonexistent-python"),
                   PYTHONPATH=str(parent / "nonexistent-imports"))
        records = []
        for run in range(2):
            smoke = parent / f"検証結果-{run}.json"
            subprocess.run([str(executable), "--smoke-report", str(smoke)], cwd=parent,
                           env=env, check=True, timeout=25)
            result = json.loads(smoke.read_text(encoding="utf-8"))
            assert result["frozen"] and result["python_dll"] and result["preview"]
            assert result["voices"] == 3 and result["samples"] == 13 and result["connection_error_shown"]
            assert result["version"] == "0.5.0" and set(result["audio_preview_notes"]) == {60, 69, 76}
            assert result["audio_tab"] == "リアルタイム音声" and "A4" in result["audio_preview_label"]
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
            migration = parent / "移行結果.json"
            subprocess.run([str(original / executable.name), "--smoke-report", str(migration)],
                           cwd=parent, env=env, check=True, timeout=25)
            old_record = json.loads(migration.read_text(encoding="utf-8"))
            shutil.copytree(original / "data", updated / "data")
            subprocess.run([str(updated / executable.name), "--smoke-report", str(migration)],
                           cwd=parent, env=env, check=True, timeout=25)
            new_record = json.loads(migration.read_text(encoding="utf-8"))
            assert old_record["version"] == "0.4.0" and new_record["version"] == "0.5.0"
            assert new_record["restored_memo"] == "日本語の保存確認" and new_record["voices"] == 3
            records.append({"upgrade_from": old_record["version"], "upgrade_to": new_record["version"],
                            "restored_memo": new_record["restored_memo"], "preview_voices": new_record["voices"]})
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        print("Portable app: MIDI and audio previews, two launches, and settings recovery passed.")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
