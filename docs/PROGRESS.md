# Phase 1 進捗

## 2026-12-12 ソフトウェア準備完了

- 既存の Arduino スケッチは初回コミット `eaeff89` に保存した。作業開始時の GitHub リモートにはブランチがなかった。
- Pico 2 の2チャンネル制御、USB CDC、停止処理を `3357f4f` から実装した。Windows ツール、PC CLI、試験モード、スイープと自動テストを `ba8a425` にまとめた。
- Pico SDK 2.3.1 の ARM Release ビルドに成功。picotool が UF2 のボード `pico2`、ファミリー `rp2350-arm-s` を確認した。ローカル成果物は `artifacts/Motor_Sound.uf2`、`artifacts/Motor_Sound.elf`、`artifacts/Motor_Sound.map`。
- 自動テストは C++ ネイティブ 12/12 件、Python 27/27 件。Python は T01–T12 の CLI 操作をモック通信で検証した。
- VS Code タスク、[開発環境](DEVELOPMENT.md)、[ハードウェア](HARDWARE.md)、[通信仕様](PROTOCOL.md)、[実機試験手順](HARDWARE_TESTS.md)、[スイープ手順](SWEEP.md)、[ロードマップ](ROADMAP.md) を整備した。
- 公開先は GitHub の `origin/main`。最新のコミットは `git log -1 --oneline`、公開先の参照先は `git ls-remote origin refs/heads/main` で確認できる。

## 残作業

- 実機への書き込み、モーターの励磁・演奏、T01–T12 は未実施。書き込み後は 12 V を切った状態で T01 から確認する。
- USB 切断時の実信号、STEP/DIR のタイミング、2台の同期開始は実機で確認する。
- 音量、音響周波数、共振、脱調限界、長時間の温度特性、実用音域は未評価。実機試験後に Phase 2 の比較スイープを行う。
