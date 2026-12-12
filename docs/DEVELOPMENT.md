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

SDK やコンパイラを更新する場合は `scripts/paths.ps1`、`scripts/setup.ps1`、この版一覧を揃え、新しいビルドディレクトリでビルドとテストを実行します。SDK のビルド日時などは環境に応じて成果物へ記録されます。
