# Windows 開発環境の再構築

## 確認済みバージョン

| ツール | バージョン |
| --- | --- |
| VS Code | 1.150.0 |
| Raspberry Pi Pico 拡張機能 | 0.23.0 |
| Pico SDK | 2.3.1 |
| ARM GCC | Arm GNU Toolchain 15.2.Rel1、GCC 15.2.1 |
| CMake / Ninja | 4.3.4 / 1.13.2 |
| picotool | 2.3.1 |
| ネイティブ C++ | LLVM MinGW 20261202、Clang 23.1.7 |
| Python | 3.10.6 |
| pyserial / pytest | 3.5 / 8.4.2 |
| mido / Tkinter | 1.3.3 / Tcl/Tk 8.6.12 |

Pico SDK は公式の安定版 2.3.1 を使用し、Windows x64 用 ARM GCC などは Raspberry Pi の対応表に従って固定しています。ビルドプロファイルは `Release`、ボードは `pico2`、プラットフォームは `rp2350-arm-s`、言語は C++17 です。[Pico SDK 2.3.1](https://github.com/raspberrypi/pico-sdk/releases/tag/2.3.1) · [公式インストーラー](https://github.com/raspberrypi/pico-sdk-tools) · [Raspberry Pi Pico 拡張機能](https://github.com/raspberrypi/pico-vscode)

## 手順

1. Windows x64 に Git for Windows、Python 3.10 以降、VS Code を用意します。`git` と `python` が PowerShell から使えることを確認します。
2. リポジトリを開き、VS Code の拡張機能で **Raspberry Pi Pico**（`raspberry-pi.raspberry-pi-pico`）をインストールします。記録と同じ版を導入する場合は VS Code の CLI で `code --install-extension raspberry-pi.raspberry-pi-pico@0.23.0` を実行します。
3. 下記のセットアップ、ビルド、テストを実行します。セットアップは導入済みのプロジェクト内ツールを再利用し、`.tools/` と `.venv/` を使います。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/setup.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/build.ps1
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/test.ps1
```

`build/pico2/` は ARM クロスコンパイル、`build/native/` は Windows ネイティブテスト用です。ファームウェアの依存グラフには Pico SDK が指定する TinyUSB サブモジュールが含まれます。PC CLI は `scripts/host.ps1` から直接起動できます。コンソールスクリプトとしてインストールする場合は `./.venv/Scripts/python.exe -m pip install -e .` を実行します。

GUI は Python 標準の Tkinter を使用します。動作は `scripts/gui.ps1 --preview` で確認できます。 `scripts/test.ps1` はネイティブのプロトコルシミュレーターを作成してから pytest を実行します。GUI のテストには Tk が表示できる Windows セッションを用意します。

同梱 MIDI は `./.venv/Scripts/python.exe scripts/generate_samples.py` で再生成できます。[mido 1.3.3](https://pypi.org/project/mido/1.3.3/)

H1 のネイティブ試験は `scripts/test.ps1` から SDK の tools/pioasm をビルドし、実際の `vcm.pio` をアセンブルして命令を検証します。`build/native/vcm.pio.h` と `build/pico2/vcm.pio.h` は Get-FileHash で照合できます。SDK パスを渡さず CMake を直接実行した場合は命令試験が含まれません。

## Windows ポータブル版

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/build_portable.ps1
./.venv/Scripts/python.exe scripts/verify_portable.py dist/releases/v0.9.0/Motor_Sound_Player_Portable_win-x64.zip artifacts/phase6b-portable-smoke.json dist/releases/v0.8.0/Motor_Sound_Player_Portable_win-x64.zip
```

PyInstaller 6.22.3 の one-directory ビルドを使用します。Tcl/Tk、Python と実行時依存を同梱し、登録済みのサンプル13曲と明示した文書だけをステージへ追加します。検証スクリプトは日本語の一時フォルダーに展開し、Python を含まない PATH で2回起動します。[PyInstaller の配布形式](https://www.pyinstaller.org/en/latest/usage.html)

Studio の採譜キャッシュは `config/studio/` またはポータブル版の `data/studio/` に作られます。原音声、モデルの追加資産、実測ログは含めず、同梱する比較素材はリポジトリの承認済みサンプルだけです。[評価方法](PHASE4E_METRICS.md)

## 音声の検証

```powershell
$env:PYTHONPATH = 'host'
./.venv/Scripts/python.exe scripts/measure_realtime.py artifacts/phase4c-metrics.json
./.venv/Scripts/python.exe scripts/verify_loopback.py artifacts/phase4c-wasapi.json
```

`measure_realtime.py` は合成信号と模擬 USB 応答で計測します。`verify_loopback.py` は Windows の既定再生デバイスへ短い合成和音を再生し、WASAPI で取得します。どちらも Pico への指令は送信しません。[音声の処理と通信方式](REALTIME_AUDIO.md)

ライブラリは依存を追加せず既存プロファイルと同じ JSON 系の保存手順を使えるため、バージョン付き JSON を選びました。書き換えは同一フォルダーの一時ファイルから置換し、直前の版を `.bak` に保持します。開発版は `config/library.json`、配布版は exe 隣の `data/library.json`。配布版では既存の開発プロファイルを自動取得せず、GUI の **旧設定を取り込む** で明示的に移行します。

SDK やコンパイラを更新する場合は `scripts/paths.ps1`、`scripts/setup.ps1`、この版一覧を揃え、新しいビルドディレクトリでビルドとテストを実行します。SDK のビルド日時などは環境に応じて成果物へ記録されます。

## AI の入力資産と Windows x64 推論依存

Basic Pitch は 0.4.0 の PyPI wheel に含まれる `saved_models/icassp_2022/nmp.onnx` を改変せず同梱します。ライセンスは Apache-2.0。`basic_pitch_decoder.py` は同版の復号に基づき、依存の置換と無音のゼロ除算ガードを追加しています。以下の SHA-256 はモデル本体と CPython 3.10 Windows x64 配布 wheel のハッシュです。

| 資産 | SHA-256 | 主なライセンス |
| --- | --- | --- |
| Basic Pitch 0.4.0 ONNX | `2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec` | Apache-2.0 |
| ONNX Runtime 1.23.2 | `0be6a37a45e6719db5120e9986fcd30ea205ac8103fd1fb74b6c33348327a0cc` | MIT と第三者通知 |
| NumPy 2.2.6 | `f0fd6321b839904e15c46e0d257fdd101dd7f530fe03fd6359c1ea63738703f3` | BSD-3-Clause と同梱通知 |
| SciPy 1.15.3 | `9d61e97b186a57350f6d6fd72640f9e99d5a4a2b8fbf4b9ee9a841eab327dc13` | BSD-3-Clause と同梱通知 |
| SoundFile 0.13.1 Windows wheel | `1e70a05a0626524a69e9f0f4dd2ec174b4e9567f4d8b6c11d38b5c289be36ee9` | BSD-3-Clause、同梱 libsndfile の LGPL-2.1 |

libsndfile は SoundFile の wheel に付属する動的ライブラリです。[libsndfile のソース](https://github.com/libsndfile/libsndfile/tree/1.2.2) · [SoundFile](https://pypi.org/project/soundfile/0.13.1/)
