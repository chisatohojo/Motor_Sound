# Motor_Sound

**Motor_Sound Player 0.9.0 / Pico 2 FW 0.5.0** の「HDD制御」で H1 の有限バーストを実行できます。初期値は A4（440 Hz）、Duty 20%、2 周期です。音名や周波数の変更だけでは出力しません。初期状態は無効で、単発もバーストも毎回「H1 有効化」が必要です。自動スイープは PC 専用です。FW 0.4.0 では引き続き単発だけを使用できます。

**Phase 6B の実機試験は未実施です。** [H11～H18 の手順・照合波形・復旧](docs/PHASE6B_TESTS.md) を確認し、機械的な安全性を判断できない場合は VCM を接続しないでください。[Phase 6A](docs/PHASE6A_TESTS.md) は H01～H03 確認済み、H04 部分確認。単発時の電気信号は確認されましたが、目視変位と音は確認されていません。

Pico 2 と A4988 最大4台でステッピングモーターを駆動する機械式楽器です。Windows x64 版は FW 0.2.0 の2ch、0.3.0／0.3.1／0.4.0／0.5.0 の4ch に対応し、MIDI、FFT、AI 遅延演奏、デスクトップ音声の可逆録音、オフライン採譜と編曲・比較試聴が使えます。初発停止診断は 0.3.1／0.4.0／0.5.0 に対応します。[配布版の使い方](docs/PORTABLE.md) · [AI採譜・編曲](docs/OFFLINE_STUDIO.md) · [Phase 4D.1 実機結果](docs/PHASE4D1_RESULTS.md)

Phase 1 は **12/12 PASS**、FW 0.2.0 は **16/16 PASS**。Phase 4B の B01〜B11 は **11/11 PASS** です。Phase 5B の4台試験は **19/20 PASS** で、M4 の異音による Q08 を再確認予定です。現行運用は M1〜M3 の3台です。[Phase 4B 実機結果](docs/PHASE4B_TESTS.md) · [Phase 5B 実機結果](docs/PHASE5B_RESULTS.md)

## セットアップ・ビルド・テスト

Windows x64、Git、Python 3.10 以降が必要です。リポジトリ直下の PowerShell から実行します。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/setup.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1
```

VS Code では **Terminal → Run Task** から `Motor_Sound: Setup`、`Motor_Sound: Build Pico 2`、`Motor_Sound: Test` を実行できます。ビルド成果物 `Motor_Sound.uf2`、`Motor_Sound.elf`、`Motor_Sound.map` は `artifacts/` に出力します。環境のバージョンと再構築手順は [開発環境](docs/DEVELOPMENT.md) を参照してください。

## MIDI プレビュー

VS Code の **Motor_Sound: GUI Preview** を開き、**サンプルを選択 → 04 オリジナル曲 → 再生** を選びます。プレビューでは COM ポートを開かず、音符と再生位置を画面で確認できます。実機接続用タスクは **Motor_Sound: GUI** です。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/gui.ps1 --preview --midi samples/04_original.mid
```

同梱13曲のうち **09 四重奏** で3声をプレビューできます。4声を試す場合はプレビューの M4 の **有効** をオンにします。ほかに4音和音、5〜8音の和音、高密度4声、モーター別音域などを収録しています。[サンプル MIDI](samples/) · [GUI 操作マニュアル](docs/PLAYER.md)

## 書き込みと初回確認

1. モーター用 12 V 電源を切り、Pico 2 の USB を外します。
2. BOOTSEL を押したまま USB を接続し、Windows に `RP2350` ドライブが現れたらボタンを放します。
3. `artifacts/Motor_Sound.uf2` を `RP2350` ドライブにコピーします。Pico 2 は自動で再起動します。[Raspberry Pi の書き込み手順](https://www.raspberrypi.com/documentation/microcontrollers/c_sdk.html)
4. 12 V を切ったまま `ports` で COM ポートを確認し、`test T01` で USB 通信と両チャンネルの `idle` を確認します。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 ports
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 test T01
```

`COM5` は実際のポートに置き換えます。対応する機器が1台なら `--port` を省略できます。自動検出が失敗したら一覧を再検索し、COM 番号を手動で指定します。書き込み後は **Motor_Sound: GUI** で版と台数を確認します。ファームウェアの停止機能は、物理的な電源遮断の代替ではありません。[4台試験 Q01〜Q20](docs/PHASE5B_TESTS.md) · [Phase 1 回帰試験 T01〜T12](docs/HARDWARE_TESTS.md)

## CLI

`Motor_Sound: CLI` は接続先を自動識別して対話モードを開きます。対話モードからは `status`、`version`、`stop`、`T01` などを入力できます。コマンド実行中の中断は Ctrl+C です。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 version
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 freq 1 440 1000
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 note 1 69 1000
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 sync 262 330 1000
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 dir 2 1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 stop
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 --log artifacts/serial.log sweep 1 --rate
```

DIR の値は接続中に保持されます。複数コマンドで同じ方向を維持するには対話モードが便利です。発音コマンドは初期設定の 50–1000 Hz、1–5000 ms の範囲を使用します。[通信仕様](docs/PROTOCOL.md) · [発音特性調査](docs/SWEEP.md)

## 構成

| パス | 内容 |
| --- | --- |
| `firmware/` | Pico SDK ファームウェアと C++ ネイティブテスト |
| `host/` | Windows GUI、CLI、MIDI 解析、演奏バッファ供給、pytest |
| `config/` | ファームウェアの設定と、GUI が保存するローカルプロファイル |
| `scripts/`、`.vscode/` | Windows 環境構築、ビルド、テスト、CLI・GUI 起動 |
| `samples/` | 自作 MIDI ファイル |
| `Step_test/`、`Lchika/` | 既存の Arduino 診断スケッチ |
| `artifacts/` | ローカルの UF2・ELF・MAP、旧ファームウェアの退避、画面記録、試験 CSV とログ |
| `docs/` | 仕様・試験手順・進捗 |

[ハードウェア仕様](docs/HARDWARE.md) · [実施状況](docs/PROGRESS.md) · [ロードマップ](docs/ROADMAP.md)
