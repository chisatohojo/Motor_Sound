# Motor_Sound

Pico 2 と A4988 2台でステッピングモーターを駆動する、Floppotron 風の機械式楽器です。Phase 1 では Windows の CLI から USB CDC で発音を指示し、Pico 2 の独立した PWM スライスで STEP を生成します。

Phase 1 の実機試験はユーザー確認で **12/12 PASS** でした。低音域のガタつきと初回 COM 自動検出の失敗が報告されています。[実機試験記録](docs/PHASE1_RESULTS.md)

## セットアップ・ビルド・テスト

Windows x64、Git、Python 3.10 以降が必要です。リポジトリ直下の PowerShell から実行します。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/setup.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1
```

VS Code では **Terminal → Run Task** から `Motor_Sound: Setup`、`Motor_Sound: Build Pico 2`、`Motor_Sound: Test` を実行できます。ビルド成果物 `Motor_Sound.uf2`、`Motor_Sound.elf`、`Motor_Sound.map` は `artifacts/` に出力します。環境のバージョンと再構築手順は [開発環境](docs/DEVELOPMENT.md) を参照してください。

## 書き込みと初回確認

1. モーター用 12 V 電源を切り、Pico 2 の USB を外します。
2. BOOTSEL を押したまま USB を接続し、Windows に `RP2350` ドライブが現れたらボタンを放します。
3. `artifacts/Motor_Sound.uf2` を `RP2350` ドライブにコピーします。Pico 2 は自動で再起動します。[Raspberry Pi の書き込み手順](https://www.raspberrypi.com/documentation/microcontrollers/c_sdk.html)
4. 12 V を切ったまま `ports` で COM ポートを確認し、`test T01` で USB 通信と両チャンネルの `idle` を確認します。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 ports
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 test T01
```

`COM5` は実際のポートに置き換えます。対応する機器が1台なら `--port` を省略できます。電源を入れて発音する試験は [実機試験手順](docs/HARDWARE_TESTS.md) に従い、試験 ID を1件ずつ指定します。ファームウェアの停止機能は、物理的な電源遮断の代替ではありません。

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
| `host/` | Python CLI、試験・スイープ操作、pytest |
| `config/` | ファームウェアの試験範囲と通信・駆動設定 |
| `scripts/`、`.vscode/` | Windows 環境構築、ビルド、テスト、CLI 起動 |
| `Step_test/`、`Lchika/` | 既存の Arduino 診断スケッチ |
| `artifacts/` | ローカルの UF2・ELF・MAP、試験 CSV とログ |
| `docs/` | 仕様・試験手順・進捗 |

[ハードウェア仕様](docs/HARDWARE.md) · [実施状況](docs/PROGRESS.md) · [ロードマップ](docs/ROADMAP.md)
