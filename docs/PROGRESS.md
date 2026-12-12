# Phase 1 進捗

## 2026-12-12 ソフトウェア準備完了

- 既存の Arduino スケッチは初回コミット `eaeff89` に保存した。作業開始時の GitHub リモートにはブランチがなかった。
- Pico 2 の2チャンネル制御、USB CDC、停止処理を `3357f4f` から実装した。Windows ツール、PC CLI、試験モード、スイープと自動テストを `ba8a425` にまとめた。
- Pico SDK 2.3.1 の ARM Release ビルドに成功。picotool が UF2 のボード `pico2`、ファミリー `rp2350-arm-s` を確認した。ローカル成果物は `artifacts/Motor_Sound.uf2`、`artifacts/Motor_Sound.elf`、`artifacts/Motor_Sound.map`。
- 自動テストは C++ ネイティブ 12/12 件、Python 27/27 件。Python は T01–T12 の CLI 操作をモック通信で検証した。
- VS Code タスク、[開発環境](DEVELOPMENT.md)、[ハードウェア](HARDWARE.md)、[通信仕様](PROTOCOL.md)、[実機試験手順](HARDWARE_TESTS.md)、[スイープ手順](SWEEP.md)、[ロードマップ](ROADMAP.md) を整備した。
- 公開先は GitHub の `origin/main`。最新のコミットは `git log -1 --oneline`、公開先の参照先は `git ls-remote origin refs/heads/main` で確認できる。

## Phase 1 実機試験完了

- ユーザーがファームウェア `985ed232f8765c60e8357ef52acd6f316b88469b` で T01–T12 の全項目を確認した。実機 12/12 PASS。再開時の自動テストも C++ 12/12、Python 27/27 PASS。[実機試験記録](PHASE1_RESULTS.md)
- STEP 波形、同期開始の時間差、音響周波数、音圧、脱調限界、長時間の温度特性は未計測または未評価。初回 COM 自動検出失敗の原因・解消操作も未確認。
- 既存の UF2・ELF・MAP を `artifacts/phase1-985ed23/` に退避した。

## Phase 2・3・4A

- モータープロファイルと C4–B5 の暫定音域、オクターブ補正、スイープ観察データの取り込みを追加した。初期プロファイルに評価済みデータはない。
- MIDI Type 0/1、テンポ変更、元トラック・チャンネル・ Program Change を保持する解析と、AUTO / TRACK / HIGH・LOW / SOLO の割り当てを追加した。
- Pico 用ファームウェア 0.2.0 に、128 イベントの先行バッファ、確定した時刻までのスケジューリング、セッション失効とバッファ異常時の停止を追加した。Pico 2 ビルドに成功し、C++ 20 件・Python 36 件が合格した。
- PC にバッファ供給、再生位置、テンポ、ループ、STOP 優先の通信ワーカーを追加した。PC 側の新規模擬テスト 8 件が合格した。
- Windows GUI のプレーヤー、モーター設定・スイープ、診断、実機出力のないプレビューを実装した。Tk 上でサンプル読み込みと再生制御、COM 未検出と手動接続エラー、通信待ち中の STOP 操作を確認した。
- Python とファームウェア共通のコマンド処理を接続した試験で、128 件を先行登録し、384 イベントを継続転送した。アンダーラン・タイムアウト・通信断・STOP で予約消去、再開やシーク後に旧セッション拒否を確認した。
- GUI のプレーヤー、設定・スイープ、診断の画面をプレビューで記録した。短い画面ではピアノロールとログを横並びにする。
- 残作業は操作手順・P01–P16 の整備、最終 Release ビルド、全テストと公開。
