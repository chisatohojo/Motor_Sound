"""Publish only staged dependencies and source-controlled distribution assets."""

import hashlib
import importlib.metadata
import shutil
import subprocess
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def collect_licenses(root):
    root.mkdir(exist_ok=True)
    dependencies = ("mido", "numpy", "packaging", "pyaudiowpatch", "pyinstaller", "onnxruntime",
                    "scipy", "soundfile", "cffi", "protobuf", "flatbuffers", "sympy", "mpmath", "pycparser")
    for name in dependencies:
        distribution = importlib.metadata.distribution(name)
        files = [entry for entry in distribution.files or ()
                 if entry.name.lower().startswith(("license", "copying", "thirdpartynotices"))
                 and ("dist-info" in str(entry) or len(entry.parts) == 1 or name == "onnxruntime")]
        if not files:
            raise RuntimeError(f"Missing license for {name}")
        for entry in files:
            shutil.copyfile(entry.locate(), root / f"{name}-{entry.name}")
    base = Path(sys.base_prefix)
    shutil.copyfile(base / "LICENSE.txt", root / "Python-LICENSE.txt")
    sndfile = importlib.metadata.distribution("soundfile")
    copying = next(entry for entry in sndfile.files or () if str(entry).replace("\\", "/").endswith("_soundfile_data/COPYING"))
    shutil.copyfile(copying.locate(), root / "libsndfile-COPYING.txt")
    for entry in Path("scripts/third_party").iterdir():
        shutil.copyfile(entry, root / entry.name)
    shutil.copyfile(base / "tcl/tk8.6/license.terms", root / "Tk-license.terms")
    (root / "Motor_Sound-notice.txt").write_text(
        "Motor_Sound Player source and original test MIDI: https://github.com/chisatohojo/Motor_Sound\n"
        "Third-party notices in this directory apply to their respective software.\n",
        encoding="utf-8")


def publish(stage, dist):
    if not (stage / "Motor_Sound_Player.exe").is_file():
        raise RuntimeError("The staged Windows executable is missing")
    filenames = subprocess.check_output(["git", "ls-files", "-z", "--", ":(glob)samples/*.mid"]).decode().split("\0")
    midi_paths = [Path(name) for name in filenames if name]
    if len(midi_paths) != 13:
        raise RuntimeError(f"Expected 13 tracked MIDI files, got {len(midi_paths)}")
    for path in midi_paths:
        destination = stage / "samples" / path.name
        destination.parent.mkdir(exist_ok=True)
        shutil.copyfile(path, destination)
    staged = {p.name for p in (stage / "samples").iterdir() if p.name not in ("ai_comparison", "studio_comparison")}
    if staged != {p.name for p in midi_paths}:
        raise RuntimeError("Unexpected file in staged samples")
    comparison = subprocess.check_output(["git", "ls-files", "-z", "--", "samples/ai_comparison",
                                           "samples/studio_comparison"]).decode().split("\0")
    for path in map(Path, filter(None, comparison)):
        destination = stage / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, destination)
    shutil.copyfile("docs/PORTABLE.md", stage / "README.md")
    (stage / "docs").mkdir(exist_ok=True)
    for doc in ("PLAYER.md", "SWEEP.md", "HARDWARE.md", "HARDWARE_TESTS.md", "PHASE5B_RESULTS.md",
                "PHASE5B_TESTS.md", "PHASE4B_TESTS.md", "PLAYER_TESTS.md", "PHASE1_RESULTS.md",
                "PHASE4A1_RESULTS.md", "PHASE4C_TESTS.md", "REALTIME_AUDIO.md", "PROTOCOL.md",
                "AI_TRANSCRIPTION.md", "PHASE4D_TESTS.md", "PHASE4D_METRICS.md", "PHASE4D1_TESTS.md",
                "PHASE4D1_RESULTS.md", "PHASE4E.md", "PHASE4E_MODELS.md", "PHASE4E_METRICS.md",
                "PHASE4E_TESTS.md", "OFFLINE_STUDIO.md", "PHASE6A_TESTS.md", "PHASE6B_TESTS.md"):
        shutil.copyfile(Path("docs") / doc, stage / "docs" / doc)
    (stage / "config").mkdir(exist_ok=True)
    shutil.copyfile("host/motor_sound/default_profiles.json", stage / "config/default_profiles.json")
    collect_licenses(stage / "licenses")

    release = dist / "releases" / "v0.9.0"
    latest = dist / "latest"
    release.mkdir(parents=True, exist_ok=True)
    latest.mkdir(parents=True, exist_ok=True)
    name = "Motor_Sound_Player_Portable_win-x64.zip"
    temporary = release / (name + ".tmp")
    archive = release / name
    with ZipFile(temporary, "w", ZIP_DEFLATED, compresslevel=6) as zip_file:
        for file in sorted(stage.rglob("*")):
            if file.is_file():
                relative = file.relative_to(stage)
                if (relative.parts[0] not in {"samples", "docs", "config", "_internal", "licenses"}
                        and relative.name not in {"README.md", "Motor_Sound_Player.exe"}):
                    raise RuntimeError(f"Unexpected staged file: {relative}")
                zip_file.write(file, Path("Motor_Sound_Player") / relative)
    temporary.replace(archive)
    shutil.copy2(archive, latest / name)
    app = release / "Motor_Sound_Player"
    shutil.copytree(stage, app, dirs_exist_ok=True)
    with archive.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    record = f"{digest.hexdigest()}  {name}\n"
    for folder in (release, latest):
        (folder / "SHA256SUMS.txt").write_text(record, encoding="ascii")
    print(f"{archive} {archive.stat().st_size} bytes\n{record}", end="")


if __name__ == "__main__":
    publish(Path(sys.argv[1]), Path(sys.argv[2]))
