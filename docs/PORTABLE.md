# Motor_Sound Player 0.9.0 Portable for Windows x64

「HDD制御」で FW 0.5.0 の H1 有限バーストと単発診断を利用できます。0.4.0 は単発のみです。初期状態は無効です。Player 0.8.0 からは別フォルダーに展開し、両アプリを閉じた状態で旧 data のコピーを移行してください。[有限バーストの操作・実機試験・復旧](docs/PHASE6B_TESTS.md)

ZIP を書き込み可能なフォルダーに展開し、Motor_Sound_Player.exe を起動します。_internal と samples は exe と同じフォルダーに置きます。Python、VS Code、Pico SDK のインストールは不要です。

Pico をつながず試す場合はヘッダーの **プレビュー** を選び、同梱曲を開いて再生します。停止対策と初発診断の実機再試験には FW 0.3.1 を使います。現行運用は M1〜M3 有効、M4 は交換まで無効です。[操作マニュアル](docs/PLAYER.md) · [実機再試験と互換表](docs/PHASE4D1_TESTS.md)

**AI採譜・編曲** ではデスクトップ録音、WAV・FLAC 等の採譜と比較試聴、台数別編曲の保存ができます。0.6.1 から更新する場合は新しいフォルダーに展開し、両アプリを閉じてから旧版の `data/` を新版へコピーします。旧フォルダーに残した exe で旧版に戻せます。[Studio の操作](docs/OFFLINE_STUDIO.md) · [従来の AI 遅延演奏](docs/AI_TRANSCRIPTION.md)

ライブラリや運用設定は exe と同じフォルダーの `data/library.json`、モーター設定は `data/motor_profiles.local.json` に保存します。スイープ CSV は `data/exports/` です。別のフォルダーへ更新する場合は `data/` をコピーします。既存設定を移行するには **モーター設定・スイープ → 旧設定を取り込む** で JSON を指定します。

Python、Tcl/Tk、NumPy、Basic Pitch、ONNX Runtime、SciPy、libsndfile と同梱 DLL、PyAudioWPatch、PortAudio などのライセンス情報は `licenses/` にあります。比較用音声は `samples/ai_comparison/` にあります。
