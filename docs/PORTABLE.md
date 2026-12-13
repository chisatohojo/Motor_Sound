# Motor_Sound Player 0.5.0 Portable for Windows x64

ZIP を書き込み可能なフォルダーに展開し、Motor_Sound_Player.exe を起動します。_internal と samples は exe と同じフォルダーに置きます。Python、VS Code、Pico SDK のインストールは不要です。

Pico をつながず試す場合はヘッダーの **プレビュー** を選び、同梱曲を開いて再生します。実機では FW 0.3.0 のまま接続します。現行運用の初期選択は M1〜M3 で、M4 は交換まで無効です。[操作マニュアル](docs/PLAYER.md) · [実機確認手順](docs/PHASE4B_TESTS.md)

**リアルタイム音声 → 音声取得開始** で選択中の Windows 再生デバイスを解析します。プレビューで波形、FFT、推定音、モーターの割り当て先を確認できます。0.4.0 から更新する場合は新しいフォルダーに展開し、両アプリを閉じてから旧版の `data/` を新版へコピーします。[リアルタイム音声操作](docs/REALTIME_AUDIO.md) · [Phase 4C 実機確認手順](docs/PHASE4C_TESTS.md)

ライブラリや運用設定は exe と同じフォルダーの `data/library.json`、モーター設定は `data/motor_profiles.local.json` に保存します。スイープ CSV は `data/exports/` です。別のフォルダーへ更新する場合は `data/` をコピーします。既存設定を移行するには **モーター設定・スイープ → 旧設定を取り込む** で JSON を指定します。

Python、Tcl/Tk、NumPy と同梱 DLL、PyAudioWPatch、PyAudio、PortAudio などのライセンス情報は `licenses/` にあります。
