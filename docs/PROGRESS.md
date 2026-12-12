# Phase 1 進捗

- 既存の Arduino スケッチを確認し、初回コミットで保存した。作業開始時の GitHub リモートは空だった。
- Pico SDK 2.3.1、ARM GCC、CMake、Ninja、picotool、ネイティブテスト用 LLVM と Python 仮想環境を確認した。Raspberry Pi Pico 公式 VS Code 拡張機能を導入した。
- Pico 2 の2チャンネル制御、USB CDC、停止処理を実装し、Pico 2 向けビルドで UF2・ELF・MAP を生成した。
- PC CLI、T01–T12 の実行モード、CSV スイープを実装した。C++ ネイティブ 12 件、Python モックを含む 27 件が合格した。
- 残作業は VS Code タスク、利用手順、最終検証、push。
- 実機への書き込みと T01–T12 は未実施。
