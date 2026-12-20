# Motor_Sound 進捗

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
- [GUI 操作マニュアル](PLAYER.md)、[P01〜P16](PLAYER_TESTS.md)、[USB バッファ通信仕様](PROTOCOL.md) を整備した。旧 T01〜T12 の手順も維持した。

## 2026-12-12 Phase 2・3・4A ソフトウェア準備完了

- Pico SDK 2.3.1 で Pico 2（RP2350 ARM）向け Release ビルドに成功した。picotool で UF2 のイメージファミリー `rp2350-arm-s` と版 0.2.0 を確認した。
- C++ 20/20 件、Python 63/63 件が合格した。Phase 1 の C++ 12 件・Python 27 件、Tkinter 3 件、共有 C++ コマンド処理を使う統合試験と8サンプルの検証を含む。
- ローカル成果物は `artifacts/Motor_Sound.uf2`、`artifacts/Motor_Sound.elf`、`artifacts/Motor_Sound.map`。UF2 の SHA-256 は `dad692d8b143854fd078ff155db6ed83f08de3cb75f9785ceb9d94e35a58cb65`。
- 画面記録は `artifacts/gui-preview.png`、`artifacts/gui-motors.png`、`artifacts/gui-diagnostics.png`。サンプル MIDI は `samples/` に保存した。

## 2026-12-13 Phase 4A.1

- FW 0.2.0 のユーザー確認で P01〜P13・P15〜P16 が PASS、P14 は部分合格（15/16 PASS）。P05 を含む後続の MIDI 演奏の合格を記録した。
- P14 の旧実装は評価キューを待つ間にシリアル状態を確認せず、評価や待機通知を個々の音と結び付けていなかった。実機で停止した際の操作・通信ログがないため、その場での直接の引き金は未特定。Python 側で待機中の STATUS、音ごとの評価受付、古い通知の破棄、状態表示を追加した。
- GUI と模擬シリアルで評価 ON/OFF の3音、CSV、模擬時計で11秒待った後の再開、各段階の停止、切断、GUI 終了、再実行を確認した。C++ 20/20、Python 73/73。FW 0.2.0 と既存 UF2 を使用する。
- 残作業は [P14 の実機再試験](PLAYER_TESTS.md#p14-の再試験)。STEP 波形、同期精度、音響特性、温度などの定量評価は未実施。

## Phase 4A.1 実機完了

- ユーザーが P14 の再試験8項目すべてに合格し、FW 0.2.0 の機能試験は 16/16 PASS。評価 CSV 3件をローカルに保全した。[実機完了記録](PHASE4A1_RESULTS.md)

## Phase 5A

- FW 0.3.0 の4 PWM チャンネルと拡張 STATUS を実装し、Pico 2 Release ビルドに成功。旧 SYNC は CH1・2、バッファは128件。旧版は `artifacts/fw-0.2.0-15840b7/` にハッシュ付きで退避した。
- 既存2台プロファイルを保持し、新規の M3・M4 を未評価・無効として補完。4声では発音可能な音符とモーターの組み合わせを検索し、継続音と用途を優先する。
- GUI は CAPS で台数を選び、プレビューで4台、実機では接続機器の台数を表示する。単音・音階・評価付きスイープを個別に実行できる。5曲を追加した。
- C++ 22件、Python 91件が合格（従来の20件・73件を含む）。4声ストレス曲は模擬シリアル往復 2 ms を加え、約30秒・3,072イベントを128件リングで完走した。旧2ch 相当の統合試験も合格した。
- 4ch STATUS の実例は LF 込み751バイト。1535バイトの上限と、出力バッファが1バイト不足する場合の拒否を検証した。Windows ネイティブで PWM 計算10,000件の平均は約19 µs/件。Pico での計算・USB の実時間は未測定のため、リングを128件のままとした。
- FW 0.3.0 の Release 成果物は `artifacts/Motor_Sound.uf2`、`Motor_Sound.elf`、`Motor_Sound.map`。旧成果物と SHA-256 一覧は `artifacts/fw-0.2.0-15840b7/`、GUI 画像は `artifacts/gui-phase5a-four-voice.png`。
- [Phase 5B 試験手順](PHASE5B_TESTS.md) と [GPIO 配線表](HARDWARE.md) を整備した。4台実機試験、M3・M4 の電流定格・VREF・相配線・発音評価、波形・同期差・USB 転送余裕・温度は未確認。

## 2026-12-13 Phase 5B 暫定完了・Phase 4B ソフトウェア検証完了

- ユーザー実機試験は 19/20 PASS、Q08 は FAIL。M4 は交換待ちで、現行運用は M1〜M3。[Phase 5B 実機結果](PHASE5B_RESULTS.md)
- 5画面の GUI、ローカルライブラリ、明示開始の連続演奏、曲別設定、仮想1〜4台の比較と CSV、ピアノロールの元音符比較を実装した。元プロファイルは保全し、運用選択はライブラリに保存する。[操作マニュアル](PLAYER.md)
- `scripts/test.ps1` は C++ 22/22、Python 102/102 PASS。Tk の2つのウィンドウサイズ（1300×685、1790×970）、無出力プレビュー、模擬切断・STOP、連続演奏キャンセル、設定移行と旧2ch 互換を含む。Pico 2 Release ビルドを確認した。FW 0.3.0 の UF2 は従来と同じ SHA-256 `46896f4cc66016925b3a97a26ffa3cc983748912bfa4a5c44d493752903d07c7` で、再書き込みは不要。
- Windows x64 版 0.4.0 の exe と ZIP を `dist/releases/v0.4.0/` に生成し、ZIP は `dist/latest/` にも配置した。ZIP は 9,970,131 バイト、SHA-256 `a4dd0199ad1ca9b58a65697da47e0c643b2f9fd809cfefcb6fc1573879944614`。日本語パスへの展開、同梱13曲、外部 Python を PATH から外した状態での起動・3声プレビュー、メモ再読み込み、COM 一覧と模擬接続エラーを確認した。[配布手順](PORTABLE.md)
- 画面記録は `artifacts/gui-phase4b-player.png` と `artifacts/gui-phase4b-arrangement.png`。Windows 配布物、画面記録、試験ログはローカルに保管する。
- ユーザーによる [Phase 4B 実機確認](PHASE4B_TESTS.md) は B01〜B11 の11/11 PASS。この範囲の不合格・部分確認・未確認は0件。M4 交換後の Q08 と4台演奏の再確認、STEP 波形、同期差、転送余裕、温度、音響周波数の定量測定は残件。

## Phase 4C

- WASAPI Loopback、FFT と音程安定化、4種類の演奏モード、リアルタイム音声タブを実装。FW 0.3.0 の個別発音を使い、連続発音上限、STOP・ハートビート・異常時停止を模擬通信で検証した。[実装・操作](REALTIME_AUDIO.md)
- C++ 22/22、Python 136/136 PASS。Pico 2 Release ビルドは既存 UF2 と同じ SHA-256 `46896f4cc66016925b3a97a26ffa3cc983748912bfa4a5c44d493752903d07c7`。ローカルのモータープロファイルを保全した。
- Windows の既定再生先で合成和音262・440・660 Hz を44.1 kHz・ステレオで取得し、75フレームで3音をすべて認識した。入力ブロック欠落は0。画面記録は `artifacts/gui-phase4c-realtime.png`。[ソフトウェア計測](PHASE4C_METRICS.md)
- Windows x64 版 0.5.0 を `dist/releases/v0.5.0/` と `dist/latest/` に生成。ZIP は20,751,416バイト、SHA-256 `9ec2885adfab808a9a380d26f8827db0001cbd2075f03d4318806587114cbf9c`。日本語パスで外部 Python を PATH から外し、MIDI・音声プレビュー、WASAPI デバイス一覧、0.4.0 の `data/` からの移行を検証した。[ポータブル版](PORTABLE.md)
- ユーザー実機試験 C01〜C08 は **8/8 PASS**。実曲は弦楽三重奏を含め聴き取ることが難しかった。演奏開始時の一時的な異常終了は追試で再現せず、直接原因は未特定。STEP 出力・機械音の定量評価は未実施。Phase 5B は19/20 PASS、M4 は交換まで無効。[Phase 4C 実機確認](PHASE4C_TESTS.md)

## Phase 4D

- 音楽としての再現品質を優先。元の MIDI・FFT 機能を保全し、採譜エンジンと異なる編成での評価から開始する。
- Basic Pitch 0.4.0 の配布 ONNX を CPU で実行し、ローカル音声の採譜と MIDI 出力を実装。自作 MIDI・SoundFont による22ケースで FFT と比較。基本モデルは再現精度を改善したが、重なりが多い編成と長音に課題があり、時間補正と声部の評価を継続する。
- 連続採譜と FW 0.3.0 のバッファ転送を統合。ネイティブ模擬で30分を単一セッションで転送し、1分ごとの照合点で時刻差0 ms。WASAPI プレビューで MUSIC の推定遅延を約5秒と表示した。Phase 4D の実機演奏は未実施。
- 公式推論と同条件で3曲の活性と音符が一致。三重奏 Note F1 は標準0.364、MUSIC 0.598、QUALITY 0.659。声部追跡後の連続演奏比較、CPU とメモリを記録した。[評価記録](PHASE4D_METRICS.md)
- 前回中断時の30分推論試験は、他の検証を並行実行中に FFT の一時配列を確保できず停止した。ピッチ帯域処理を単精度化して作業単位を32フレームに縮小し、5素材の30分加速リプレイで3,000回の MUSIC 推論・編曲・イベント確定を完走した。P95 は146.4 ms、最大ワーキングセット129.6 MiB。[評価記録](PHASE4D_METRICS.md) · [聴き比べの手順](PHASE4D_TESTS.md)
- FFT 作業領域縮小後に5素材の MUSIC・QUALITY のオフライン Note F1 が変更前と一致することを確認。全回帰は C++ 22/22、Python 157/157 PASS。
- 2026-12-15 に Windows x64 0.6.0 を生成。ZIP は73,210,811バイト、SHA-256 `a8418f1ae49a84c77b9a68697f78432d4935c1cf76e9de4b80ec8ea54bbf1d2a`。日本語パスで展開し、外部 Python なしの起動、MIDI・FFT プレビュー、同梱モデルでのローカル採譜、0.5.0 からの `data/` 移行を検証した。配布物は `dist/releases/v0.6.0/` と `dist/latest/`、無出力プレビューの画面は `artifacts/gui-phase4d-ai.png`。[配布版](PORTABLE.md)
- FW 0.3.0、既存 UF2、ローカルプロファイル、0.4.0・0.5.0 配布物のハッシュは前回と一致。残件は Phase 4D の実機演奏・聴感評価、実録音での評価、別の Windows PC での起動。[Phase 4D 実機確認](PHASE4D_TESTS.md)

## 2026-12-19 Phase 4D.1 MIDI・AI遅延演奏の停止対策

- 既存FW・Player 0.6.0の成果物は `artifacts/phase4d1-baseline-9cdc672/` に SHA-256 付きで退避。ローカル設定とユーザーの追加MIDIを保持した。
- 旧FWの再現では、開始遅延10,001 µs、先行枯渇、ハートビート失効が、後続の拒否・STOP後に同じ STATUS を返した。FW 0.3.1 は発生時のキューと初発理由を `DIAG` で取得できる。実機での直接原因は未確定。
- PWM探索の整数化と固定32件のキャッシュ、USBのコマンド処理量の制限、ホストのハートビートと照会間隔の調整を実装。停止期限・出力制限・旧セッション失効を維持した。
- C++ 23/23、Python 188/188 PASS。サンプル12は旧・新とも3台と仮想4台を各10回完走。新版は意図しない停止・採用音の欠落・重複・旧セッション混入が各0件。FAST・MUSIC・QUALITY の合成音源試験と MUSIC 設定の30分連続模擬転送を完走した。
- Pico 2 Release の UF2・ELF・MAP と SHA-256 は `artifacts/fw-0.3.1/`。Windows x64 ZIP は `dist/releases/v0.6.1/` と `dist/latest/` に配置。73,216,701バイト、SHA-256 `94396f4d064ea21dcd5c360b945bc9ee4d3ed229e96dade2fc36502a2572d671`。日本語パスの展開版で MIDI・FFT プレビュー、合成 WAV の AI 採譜、0.6.0 設定移行、模擬エラーのログ出力を確認した。残件はユーザー実機再試験。[再試験・互換性・測定結果](PHASE4D1_TESTS.md)

## Phase 4D.1 実機試験

- ユーザー確認の D101〜D109 は9/9 PASS。今回は `ERR SESSION` の再発なし。過去の初発原因は未確定。[実機結果とカノンの聴感所見](PHASE4D1_RESULTS.md)

## Phase 4E オフライン採譜・編曲

- 録音基盤を追加。WASAPI の float32 を WAV に保存する。欠落、過負荷、切断、容量不足、キャンセルを模擬試験5件で検証。
- 次は採譜方式の比較、構造解析、自動編曲、GUI 統合と配布検証。

- 採譜チェックポイント、構造候補・参考 MIDI 照合、1〜10MG 編曲、専用 MIDI、Studio GUI と比較試聴を個別にコミット。3MG の再読込照合と10MGのトラック保持を確認した。
- 旧17曲の HIGH は旧 QUALITY と同じ Note F1 0.673。FFT 照合と HPSS は標準処理への採用を見送った。Pico 2 Release は既存 FW 0.3.1 で確認。旧版 UF2・ELF・MAP、0.6.1 ZIP と SHA-256 は `artifacts/phase4e-baseline-40eff76/` に保存した。
- 残りは全回帰の再実行、Windows ZIP の展開検証、計測記録、GitHub の SHA 照合。

- 最終検証は C++ 23/23、Python 208/208 PASS。サンプル12は3MGで採用2,304音、仮想4MGで3,072音を各10回完走し、意図しない停止・採用音の欠落・重複・別セッション混入はいずれも0件。
- 0.7.0 Windows x64 を生成し、日本語パスの展開・外部 Python なしの起動・0.6.1 の設定移行・旧 OFFLINE・Studio 採譜および試聴 WAV 生成を確認。ZIP 73,507,676 バイト、SHA-256 `526f60528dd35307999b085889d4b467e225f331241349892115799d90e4c3db`。v0.7.0 と latest に配置した。
- FW 0.3.1 Release の UF2・ELF・MAP は退避した基準版と SHA-256 が一致。比較用の自作カノンは `samples/studio_comparison/`。GUI 画像は `artifacts/gui-phase4e-studio.png`。[計測と未達項目](PHASE4E_METRICS.md) · [操作](OFFLINE_STUDIO.md) · [実機比較手順](PHASE4E_TESTS.md)
- 未実施は実機聴感、実デスクトップ録音、CUDA 推論と VRAM ピーク、M4 交換後の確認。旧評価17曲では採譜精度は旧 QUALITY と同じで、3MG のベース再現率は要改善。

## 2026-12-20 Phase 6A ｜ H1 単発診断・PC 波形プレビュー

- 基準 `81a9ef8` の FW 0.3.1 UF2・ELF・MAP と Player 0.7.0 ZIP を `artifacts/phase6a-baseline-81a9ef8/` に退避し、SHA-256 を照合した。復旧時は H1 を回路から外してから旧 FW に戻す。[配線表・操作・試験・復旧](PHASE6A_TESTS.md)
- FW 0.4.0 は GP18/19/20 に PIO0 を使用。STEP の 4 スライス、ピン、CAPS、128 件の予約を維持。H1 は初期無効、単発ごとに明示許可、2 ms 復帰待ち、1～5 ms の片方向出力、終了から最低 1000 ms 休止。手動操作のみで、STEP 演奏中は排他。STOP、切断、期限切れ、異常で予約と許可を破棄。[プロトコル](PROTOCOL.md)
- Player 0.8.0 の「HDD制御」に単発診断、状態と理由、通信ログ、PC 専用の正負波形・試聴・評価 CSV を追加。画像は `artifacts/gui-phase6a-hdd.png` と `artifacts/gui-phase6a-small.png`。旧 FW では H1 の実機操作のみ無効。
- `scripts/test.ps1` は C++ 29/29、Python 227/227 合格（追加 6 件・19 件、スキップなし）。模擬時計・GPIO で起動、復帰中断、方向、幅と休止境界、旧キー、重複、異常停止、GUI 終了、周期・正負対称性を確認。サンプル12の模擬転送は3台 2,304 音、仮想4台 3,072 音を各10回完走し、採用音の転送欠落・重複・旧セッション混入・意図しない停止は各0件。AI 採譜と編曲の回帰も合格。
- `scripts/build.ps1` で Pico 2 Release を生成。`artifacts/fw-0.4.0/` の UF2（108,032 バイト）の SHA-256 は `a7dec73e0fbf923f9dc7c6683d72a3922839e2253512dec1ad1c41243c3ef2b3`。ELF・MAP を含む一覧は同じ場所の SHA256SUMS.txt。
- `scripts/build_portable.ps1` で Windows x64 ZIP（73,533,486 バイト）を生成。v0.8.0 と latest の SHA-256 は共に `0d354ea38d5d29078c8737e40e9d92ab66bd4ecbb603c5cce4510da14a361a25`。PyInstaller に pycparser と SciPy の hidden import 警告あり。日本語パスに展開し、外部 Python なしでの起動、同梱13曲、H1 模擬スイープ12段、合成音 FFT・AI・Studio、ログ出力、0.7.0 からの設定コピーを確認した。検証記録は `artifacts/phase6a-portable-smoke.json`。
- 6A 配布時点では実機未実施。後日のユーザー確認結果は以下を参照。

## 2026-12-20 Phase 6B ｜ 有限バースト・手動評価

- [Phase 6A ユーザー実機結果](PHASE6A_TESTS.md) は H01～H03 確認済み、H04 部分確認。STBY 後約 2 ms、両方向約 1 ms、終了時 LOW。100 Ω 両端の差動電圧から約 ±10 mA と推定。目視できる変位なし、無音。以前の手動電源操作で移動した際の電流・時間は不明。VM 3.3 V、巻線約 8.6 Ω、直列 100 Ω × 3、負荷全体実測 299 Ω、HDD 切り離し時 2 MΩ 以上。150 Ω には変更していない。
- 基準 `412cb50` の Player 0.8.0 ZIP と FW 0.4.0 UF2・ELF・MAP は `artifacts/phase6b-baseline-412cb50/` に SHA-256 付きで退避・照合済み。
- FW 0.5.0 に [VCAPS v2・VTONE・VSTATUS](PROTOCOL.md) を追加。2 MHz PIO、20 kHz キャリア、正負対称、半周期末尾 LOW 50 µs 以上。設定を事前ロードし、FIFO 補充・DMA・USB に依存せず終了。停止時は出力を LOW に固定し、中断分の補償なし。単発、明示許可、自動解除、最低 1 秒休止、通信監視、STEP 排他を維持。
- Player 0.9.0 で周波数・音名・Duty・周期数、指令時間、波形、手動発音、CSV 評価を追加。0.4.0 は単発のみ。連続スイープは PC 専用。画像は `artifacts/gui-phase6b-hdd.png` と `artifacts/gui-phase6b-small.png`。
- `scripts/test.ps1` は C++ 34/34、Python 263/263 合格、スキップなし。範囲内の整数 246,328 通りのうち 219,337 通りが時間制限を満たし、残り 26,991 通りは拒否。ネイティブと Release の pioasm 出力の SHA-256 が一致。命令テストは空の TX FIFO で 1～5 ms 両方向、250・262・440・500・880・1000 Hz の複数 Duty と周期数を照合。250～1000 Hz の全整数で丸め誤差の最大は約 0.474 Hz。初期値 440 Hz・20%・2 周期は 439.947 Hz、発音 4.546 ms、合計 HIGH 0.840 ms。いずれも実測前の指令値。
- 通信断、STOP、GUI 終了、再起動、旧キー、重複、不正値、過大入力、旧 FW、プレビュー無出力、CSV の記録条件を検証。サンプル12は3台・仮想4台とも各10回完走、意図しない停止・採用音の転送欠落・重複・旧セッション混入は各0件。FFT・AI 採譜・編曲の回帰も合格。
- `scripts/build.ps1` で Pico 2 ARM Release を作成。picotool のファイル検査で 0.5.0 を確認。`artifacts/fw-0.5.0/` に UF2・ELF・MAP と SHA256SUMS.txt。UF2 は 109,568 バイト、SHA-256 `f69c6c22f57a6a874938f516c066fc491bfb64b2838b491b0e299a5afec92067`。
- `scripts/build_portable.ps1` で v0.9.0 と latest の ZIP を生成。73,543,750 バイト、SHA-256 `335607bbcd09644381b071fddbb4870b318088b0f29c423da603379b928e7a13`。PyInstaller の pycparser・SciPy の hidden import 警告あり。日本語パスでの展開、外部 Python なしの起動、音声合成入力による FFT・AI と Studio、13 曲、H1 初期計算・出力禁止・12 段プレビュー、ログ、旧設定移行を確認。記録は `artifacts/phase6b-portable-smoke.json`。
- [H11～H18](PHASE6B_TESTS.md) は未実施。実 COM、書き込み、励磁、演奏、電源操作なし。安全性未確認なら H15 で中止。実電流・温度・干渉・振動・音響周波数・実機停止時間は未確認。スピンドルは停止中、M4 は交換・再試験まで無効。
