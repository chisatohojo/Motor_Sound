# USB CDC プロトコル v1

115200 bps、8N1、フロー制御なしのシリアル設定で開き、DTR を有効にします。USB CDC の転送速度はこのボーレート設定に依存しません。ホストは最初に `PING` と `VERSION` の応答を確認し、識別に成功した機器に操作コマンドを送信します。自動選択は USB ID `2E8A:0009` のポートを候補にします。

## フレーム

- コマンドは ASCII 大文字。引数はスペースまたはタブで区切ります。行末は LF または CRLF、応答は LF です。
- 1行のコマンドは行末を除いて最大 96 バイトです。超過時は LF まで読み捨て、`ERR LINE` を返します。
- RX の TinyUSB FIFO は 256 バイト、TX は TinyUSB FIFO 512 バイト＋アプリケーション待ち行列 2048 バイトです。応答行の上限は LF 込み 1535 バイト（FW 0.2.0 は 767 バイト）です。STATUS は4件の JSON を最後まで生成し、容量が不足した応答は送信しません。TX が詰まった場合も停止処理を継続し、`TX_OVERFLOW` を記録します。
- ホストは応答を1件ずつ待ち、通常のコマンドを先行送信しません。非同期イベントは送信しません。

## コマンド一覧

| 書式 | 成功応答 | 動作 |
| --- | --- | --- |
| `PING` | `OK PONG Motor_Sound 1` | 機器識別 |
| `VERSION` | `OK VERSION 0.1.0 1 250 1000` | ファームウェア版、プロトコル版、ハートビート周期 ms、タイムアウト ms |
| `STATUS` | `OK STATUS <JSON>` | チャンネル状態と停止理由・エラー |
| `HEARTBEAT` | `OK HEARTBEAT` | 通信の有効期限を更新 |
| `NOTE <ch> <midi> <ms>` | `OK NOTE` | MIDI ノート番号を周波数に変換して発音 |
| `FREQ <ch> <hz> <ms>` | `OK FREQ` | 指定の STEP 周波数で発音 |
| `SYNC <hz1> <hz2> <ms>` | `OK SYNC` | Motor 1 と 2 を同時起動。同じ発音時間で個別周波数を指定 |
| `DIR <ch> <0\|1>` | `OK DIR` | 対象を停止して方向を変更。発音は別途指示 |
| `STOP` | `OK STOP` | 全 STEP と対応機器の H1 を停止し励磁解除。予約中の発音も取り消す |

`ch` は 1・2、`midi` は 0–127 です。`hz` は符号なし十進数、`ms` は符号なし十進整数です。整数の桁数は最大 9 桁です。初期範囲は 50–1000 Hz と 1–5000 ms です。NOTE も `440 × 2^((midi - 69) / 12)` の変換結果に同じ周波数制限を適用します。

発音の成功応答は受付を示します。`pending` の間は励磁して STEP を LOW に保持し、約 20 ms 後の `playing` 開始から指定時間を数えます。対象チャンネルが発音中なら、新しい発音指令で切り替えます。同期発音がまだ `pending` の段階でいずれかを停止・変更した場合、同期予約全体を取り消します。各チャンネルの停止後は `idle` です。

最初の発音指令からタイムアウトまでの初期猶予は 1000 ms です。連続演奏中に有効期限を延長するのは `HEARTBEAT` だけです。ホストは発音中に 250 ms 間隔を目安に送信します。切断または期限切れ時は発音と予約を消去し、新しい演奏コマンドを待ちます。

## STATUS とエラー

`clock_hz` はシステムクロックです。`last_stop` は最新の停止理由で、`BOOT`、`WATCHDOG`、`COMPLETE`、`STOP`、`TIMEOUT`、`USB_LOST`、`DIR`、`BUFFER` のいずれかです。`last_error` は最新のエラーコードで、初期値は `NONE` です。

`channels` 配列には CAPS が通知する台数のデータがチャンネル順に入ります。

| キー | 値 |
| --- | --- |
| `channel`、`state` | 1 または 2、`idle`・`pending`・`playing` |
| `direction` | 現在設定している DIR、0 または 1 |
| `duration_ms` | 最後に受け付けた発音指令の時間 |
| `requested_hz`、`actual_hz`、`error_hz` | 指令周波数、PWM 設定値、両者の差（設定値 − 指令） |
| `div16`、`top` | RP2350 PWM の分周レジスタ値と TOP |

発音の設定値は停止後も残ります。起動直後の未設定値は 0 です。

| `ERR <code>` | 条件 |
| --- | --- |
| `COMMAND` | 未知のコマンド |
| `SYNTAX` | 引数個数・数値形式・文字・改行形式の不正 |
| `CHANNEL` | チャンネル番号の範囲外 |
| `RANGE` | 周波数、発音時間、ノート、DIR が範囲外 |
| `LINE` | 最大行長超過 |
| `PWM` | システムクロックと指定周波数から有効な PWM 設定を作成できない |
| `TX_OVERFLOW` | 応答待ち行列の上限超過。STATUS の `last_error` で報告 |

## FW 0.5.0 の H1 有限バースト v2

`OK VERSION 0.5.0 1 250 1000`。USB CDC のプロトコルは v1、STEP の CAPS は 4 台・128 件、DIAG と BSTAT は従来どおりです。H1 の能力だけを拡張しました。Player 0.9.0 は 0.2.0 / 0.3.x の従来版には H1 指令を送らず、0.4.0 と VCAPS v1 機器では単発のみです。VTONE には下記の v2 能力が必要です。

| 書式 | 応答 |
| --- | --- |
| `VCAPS` | `OK VCAPS 2 H1 PULSE 5 1000 2000 TONE 250 1000 10 50 8 20000 5000` |
| `VTONE <key> <hz> <duty> <cycles>` | `OK VTONE` は受付のみ。キーは VARM が返した 1 回分 |
| `VSTATUS` | `OK VSTATUS <key> <state> <dir> <ms> <rest> <reason> <hz> <duty> <cycles> <half_ticks>` |

TONE の順序は周波数最小・最大 Hz、Duty 最小・最大 %、最大周期数、最大発音時間 µs、最大指令通電時間 µs。周波数 250～1000、Duty 10～50、周期数 1～8 の十進整数。指定時間と丸め後の時間が共に 20 ms 以下、正負合計 HIGH が 5 ms 以下でなければ ERR RANGE。補正・再送・自動再有効化は行いません。単発との同時実行、STEP 演奏との併用は禁止です。

状態は idle → armed → waking → burst → idle。idle で rest > 0 は休止中（残り ms）。完了は COMPLETE。先頭 6 欄は v1 と共通。dir と ms は単発用、末尾 4 欄はバースト用で単発受付時にゼロクリアします。停止時の値は設定履歴であり、完走や電流実測を意味しません。VSTOP、VDISARM、STOP、期限切れ・異常の解除条件は v1 と同じで、停止時に追加の正負補償は行いません。

2 MHz の PIO で半周期 H = round(1,000,000 / hz) tick、設定換算周波数は 1,000,000 / H Hz。各半周期の先頭から N = floor(H / 100) − 1 個の 100 tick 枠で、各枠の先頭 duty tick を HIGH にします。残り H − 100N tick（50～99.5 µs）は両入力 LOW。発音時間は H × cycles µs、合計 HIGH 時間は N × duty × cycles µs。PWM 枠は正負とも同位相で開始します。[照合表と実機試験](PHASE6B_TESTS.md)

## FW 0.4.0 の H1 単発診断 v1

`VERSION` は `OK VERSION 0.4.0 1 250 1000`。従来の STATUS、CAPS、BSTAT、DIAG の形式は維持。STEP は CH1～4 のままです。Player 0.8.0 は FW 0.4.0 にだけ VCAPS を送り、能力が一致しないときは H1 を無効にします。

| 書式 | 成功応答 | 意味 |
| --- | --- | --- |
| `VCAPS` | `OK VCAPS 1 H1 PULSE 5 1000 2000` | 版、対象、単発限定、最大幅 ms、最低休止 ms、復帰待ち µs |
| `VSTATUS` | `OK VSTATUS <key> <state> <dir> <ms> <rest> <reason>` | 現在のキー、状態、前回受付方向・幅（初期 0・1）、残休止 ms、理由 |
| `VARM <key>` | `OK VARM <new-key>` | idle かつ休止終了後に 1 回だけ許可。端子はすべて LOW のまま |
| `VPULSE <new-key> <dir> <ms>` | `OK VPULSE` | 0 正方向、1 逆方向。幅は整数 1～5 ms、Duty 100%。応答は受付のみ |
| `VDISARM` | `OK VDISARM` | H1 だけを直ちに停止・解除 |
| `VSTOP` | `OK VSTOP` | H1 だけを直ちに停止・解除 |

キーは 1～999999999 の十進整数。MIDI の sid とは独立し、起動時にシードから設定、有効化・受付・停止時に更新します。古いキーは ERR SESSION。再送や自動再有効化は行いません。認証用ではありません。STEP の予約・駆動と H1 は排他で、競合は ERR BUSY。方向・幅の範囲外は ERR RANGE。VTONE は予約名で、引数が整数 3 個でも ERR COMMAND。交互駆動、連続音、スイープは PC 模擬専用です。

状態は idle → armed → waking → pulse → idle。起動とパルス終了・中断から最低 1000 ms は有効化できません。waking では GP20 のみ HIGH。2000 µs 以上経過し、受信待ちがなくなれば PIO が 1 回だけ出力します。復帰予定を 10 ms 超過すると LATE で破棄。PIO が独立して 3 本を LOW にし、完了確認で COMPLETE、完了確認期限超過は OUTPUT。状態取得間隔によって途中の状態は観測できません。

VARM から HEARTBEAT（目安 250 ms）で期限を更新します。1000 ms 失効、USB 断、STOP、コマンドエラー、送信待ち行列の異常では H1 を解除し、復帰待ちと FIFO も破棄します。理由は TIMEOUT、USB_LOST、STOP、DISARM、VSTOP、エラー名などで、起動時は BOOT または WATCHDOG。VSTATUS の理由は直近の処理で更新されるので、経緯は通信ログを参照します。[配線と試験](PHASE6A_TESTS.md)

## FW 0.2.0 / 0.3.0 / 0.3.1 / 0.4.0 / 0.5.0 の演奏バッファ拡張 v1

`PING` のプロトコル番号は v1 のままです。MIDI プレーヤーは `VERSION` と `CAPS` を確認します。0.1.0 の `ERR COMMAND` や未対応バッファ版は接続エラーとして扱います。FW 0.3.0 の `FREQ`・`NOTE`・`DIR`・`ADD` は CH1〜4、FW 0.2.0 は CH1・2 に対応します。旧 `SYNC` は両版とも CH1・2、`STOP` は接続機器の全 CH に作用します。

| 書式 | 成功応答 | 動作 |
| --- | --- | --- |
| `CAPS` | `OK CAPS 1 4 128 50000 1000000 5000 50 100 86400000` | 拡張版、チャンネル数（0.2.0 は2）、容量、最小・最大 mHz、単音上限 ms、起動待ち ms、最小先行 ms、最大セッション ms |
| `BEGIN` | `OK BEGIN <id>` | 現在のモーターが停止中なら、新しいセッションを発行 |
| `ADD <id> <at> <ch> <millihz> <duration>` | `OK ADD` | 相対開始時刻 ms、チャンネル、周波数 mHz、発音長 ms のイベントを追加 |
| `ADV <id> <until>` | `OK ADV` | 指定 ms 未満のイベントがすべて登録済みと通知。休符のみの区間にも使用 |
| `END <id> <length>` | `OK END` | 最終データと、休符を含む総演奏時間 ms を確定 |
| `BSTAT` | `OK BSTAT <id> <state> <pos> <until> <free>` | セッション、状態、相対位置 ms、確定済み境界 ms、空きスロット数 |
| `START <id>` | `OK START` | Pico の時計で、受付から 50 ms 後を相対時刻 0 に設定 |
| `CLEAR <id>` | `OK CLEAR` | 指定セッションを停止・消去 |
| `DIAG` | `OK DIAG <JSON>` | FW 0.3.1 の停止診断と最大処理時間 |
| `STOP` | `OK STOP` | ID に関係なく即時停止・バッファ消去 |

イベントは `(at, ch)` の昇順で登録します。同一チャンネルで時間の重複はできません。`ADV` の境界以降は未確定で、境界と同じ時刻のイベントは後で送信できます。`START` には 100 ms 以上を確定するか、`END` で短い曲を含む全区間を確定します。Windows 側は通常 750 ms 先を目指し、`BSTAT` と送信済み件数から空きスロットを管理します。無音区間も確定境界で表します。

Pico 側は 128 件の固定長リングと単調増加時計を使います。開始と終了はセッションの基準時刻からの絶対差で管理します。同じ時刻の最大4チャンネルは単一の PWM 有効化レジスタ書き込みで開始します。再生中の音切り替えでは既存 PWM の停止・LOW 保持を使い、手動発音の 20 ms 待機を各音に追加しません。実機の波形と USB 転送余裕は測定対象です。

状態は `idle`、`filling`、`armed`、`running`、`done`、`stopped`、`fault`。境界を越える前に先の区間が来なかった場合や、イベントの開始が予定から 10 ms を超えて遅れた場合は `UNDERRUN` により停止します。セッションの受付からハートビートを監視します。STOP、タイムアウト、USB 断、再起動、バッファ異常で予約を破棄し、失効した ID は `ERR SESSION` で拒否します。セッション中の手動 `FREQ`・`NOTE`・`SYNC`・`DIR` や二重 `BEGIN` は `ERR BUSY` です。時刻順序違反は `ERR ORDER`、上限超過登録は `ERR BUFFER_FULL` です。

プレーヤーは発音を遠隔で再試行しません。シーク、再開、テンポ変更では STOP 後、指定位置を基準に新しいセッションを作ります。長い音符の STEP 出力はプロファイル上限（最大 5000 ms）で打ち切り、曲の残り時間は維持します。上限で終了した音符は、その区間へのシークで再発音しません。

## FW 0.3.1 / 0.4.0 / 0.5.0 の停止診断

| フィールド | 内容 |
| --- | --- |
| `boot`、`boot_id` | 起動理由と起動ごとの識別値。再起動で RAM の記録を失う |
| `sid`、`state` | 現在のセッション番号と状態。`done` は正常完了 |
| `fault` | 直近のセッションの初発異常。未記録なら `null` |
| `tick_us`、`ready_us` | tick 間隔、発音開始が可能な tick 間隔の最大値 |
| `add_us`、`pwm_us`、`status_us` | ADD 実行、PWM キャッシュミス時の探索、STATUS 整形の最大所要時間 |
| `start_late_us` | スケジューラーが評価した開始遅れの最大値。期限を越えて拒否した値を含む |
| `rx_peak`、`tx_peak`、`tx_stalls` | 受信 FIFO と送信キューのピークバイト数、送信 FIFO に書けなかった回数 |
| `cache_hits`、`cache_misses` | mHz をキーにした固定32件の PWM キャッシュの命中・ミス |

`fault` は `sid`、`cause`、`error`、`time_us`（起動からの時刻）、`position_ms`、`horizon_ms`、`queued`、`next_ms`（空なら -1）、`late_us`、`heartbeat_age_us` を持ちます。最初のハートビート受信前の経過は BEGIN が起点です。`cause` は `HORIZON`（先行境界枯渇）、`LATE`（開始期限超過）、`EVENT`（開始時に既に期限切れ等）、`REJECTED`（キュー破棄を伴う拒否・送信詰まり）、`TIMEOUT`、`USB_LOST` です。

初発時にキュー消去前の状態を保存します。無効 sid の拒否、後続の STOP・DIR は記録に影響しません。BEGIN は時間とトラフィックの計測をリセットし、初発記録は次のセッションが異常停止するまで参照できます。正常完了で初発記録は生成されません。ホストは起動識別値と sid がそろった場合に初発理由を表示します。DIAG はハートビートを更新しません。計測値は FW のマイクロ秒時計によるもので、GPIO 波形は実機で測定します。
