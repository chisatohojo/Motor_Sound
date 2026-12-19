# Motor_Sound Player 0.6.1 Portable for Windows x64

ZIP を書き込み可能なフォルダーに展開し、Motor_Sound_Player.exe を起動します。_internal と samples は exe と同じフォルダーに置きます。Python、VS Code、Pico SDK のインストールは不要です。

Pico をつながず試す場合はヘッダーの **プレビュー** を選び、同梱曲を開いて再生します。停止対策と初発診断の実機再試験には FW 0.3.1 を使います。現行運用は M1〜M3 有効、M4 は交換まで無効です。[操作マニュアル](docs/PLAYER.md) · [実機再試験と互換表](docs/PHASE4D1_TESTS.md)

**リアルタイム音声 → AI 遅延演奏 / OFFLINE** でデスクトップ音声や WAV・FLAC・MP3 を採譜できます。0.6.0 から更新する場合は新しいフォルダーに展開し、両アプリを閉じてから旧版の `data/` を新版へコピーします。[AI の操作](docs/AI_TRANSCRIPTION.md)

ライブラリや運用設定は exe と同じフォルダーの `data/library.json`、モーター設定は `data/motor_profiles.local.json` に保存します。スイープ CSV は `data/exports/` です。別のフォルダーへ更新する場合は `data/` をコピーします。既存設定を移行するには **モーター設定・スイープ → 旧設定を取り込む** で JSON を指定します。

Python、Tcl/Tk、NumPy、Basic Pitch、ONNX Runtime、SciPy、libsndfile と同梱 DLL、PyAudioWPatch、PortAudio などのライセンス情報は `licenses/` にあります。比較用音声は `samples/ai_comparison/` にあります。
