# Motor_Sound ハードウェア

Windows PC は USB CDC 経由で Pico 2（RP2350 ARM Cortex-M33）に指令を送ります。FW 0.3.0 の PWM と GPIO は A4988 を4台まで制御します。

## ピン割り当て

| 信号 | M1 GPIO（物理ピン） | M2 GPIO（物理ピン） | M3 GPIO（物理ピン） | M4 GPIO（物理ピン） |
| --- | --- | --- | --- | --- |
| STEP | GP0（1） | GP4（6） | GP8（11） | GP12（16） |
| DIR | GP1（2） | GP5（7） | GP9（12） | GP13（17） |
| ENABLE | GP2（4） | GP6（9） | GP10（14） | GP14（19） |
| PWM スライス | 0 A | 2 A | 4 A | 6 A |

各 PWM スライスの A/B 出力はカウンタと分周を共有します。独立した発音周波数が必要なチャンネルは別スライスに割り当てます。[Pico 2 ピン配置](https://pip-assets.raspberrypi.com/categories/1005-raspberry-pi-pico-2/documents/RP-008301-DS-1-Pico-2-Pinout.pdf) · [Pico SDK PWM API](https://www.raspberrypi.com/documentation/pico-sdk/hardware.html#hardware_pwm)

## H1 ボイスコイル（FW 0.4.0 単発、0.5.0 単発・有限バースト）

TOSHIBA DT01ACA050 は純正基板を取り外し、プラッタ、ヘッド、アーム、ストッパー、磁石を保持。スピンドルは停止中。VM は外部 3.3 V、巻線約 8.6 Ω、直列 100 Ω × 3。負荷全体実測 299 Ω は公称直列値に巻線を加えた 308.6 Ω と一致しないため、測定点と各抵抗を確認してください。150 Ω は検討中です。[H11～H18 実機試験](PHASE6B_TESTS.md)

FW 0.5.0 は [RP2350 データシート第11章](https://datasheets.raspberrypi.com/rp2350/rp2350-datasheet.pdf#page=792) の PIO v1 を使用。TXGET モードで RX FIFO の 4 語を設定レジスタとして扱い、停止中に全設定を書き込みます。2 MHz の 1 SM で GP18～20 を同時更新し、出力中は PULL・WAIT・DMA・CPU 補充なしで有限回だけ実行します。停止時は GP20 と A 入力の出力を LOW に固定してから SM を停止し、レジスタを消去します。CPU だけが停止しても PIO クロックが動いていれば波形は終了します。クロック停止やドライバ故障への物理保護は保証できません。

[TI DRV8833 表1・2、スリープ動作](https://www.ti.com/lit/ds/symlink/drv8833.pdf) に従い、nSLEEP 解除から 2 ms 以上待機し、正方向 10 と逆方向 01 のそれぞれに PWM を適用します。OFF 区間は 00 で開放、11 は使用しません。終了時は全端子 LOW。入力 HIGH の合計は巻線電流の持続時間と異なります。

[配線表と試験順序](PHASE6A_TESTS.md) を先に確認してください。GP18/19/20 は DRV8833 AIN1/AIN2/nSLEEP 専用で、PIO0 の 1 ステートマシンで同期更新します。PWM スライスを割り当てないため、上記の STEP 4 系統とは競合しません。起動時は nSLEEP を先に LOW にし、両 A 入力と PIO 出力も LOW に初期化してから端子機能を切り替えます。リセット中のスリープには外部プルダウンが必要です。

H1 は STEP のチャンネル数やプロファイルに含めません。将来の複数 HDD、S1、STEP 8 台、複数 Pico 同期や MIDI / AI 打楽器割り当ては未実装です。S1 候補は三相 Y 結線（各相 1 Ω、相間 2 Ω、中性点特定済み、DRV8311H 到着待ち）で、今回は接続しません。

## 電源・ドライバ

- Pico 2 は USB 給電。A4988 の VDD は 3.3 V、VMOT は 12 V、GND は共通。各 VMOT の直近に 100 µF 電解コンデンサを接続します。
- ENABLE は LOW で励磁し、外部 10 kΩ でプルアップ。STEP と DIR は外部 10 kΩ でプルダウン。RESET と SLEEP は HIGH、MS1・MS2・MS3 は LOW（フルステップ）です。
- M1・M2 は R100（0.1 Ω）、VREF 0.560 V に調整済みです。仕様の計算式 `ITripMAX = VREF / (8 × Rs)` から電流制限設定値は 0.7 A。フルステップ駆動時の相電流は設定値の約 70.7%（約 0.495 A）です。[Allegro A4988 データシート](https://www.allegromicro.com/-/media/files/datasheets/a4988-datasheet.pdf)
- M3・M4 は OUKEDA 8HY2001-10（20 mm 角、NEMA8）。0.320 V は R100 を仮定した VREF の暫定案です。定格、相配線、実際の検出抵抗・VREF を給電前に確認してください。[Phase 5B 実機試験](PHASE5B_TESTS.md)

| NEMA17 モーター仕様 | 値 |
| --- | --- |
| 外形 | 42 × 42 × 23 mm |
| 定格電圧・相電流 | 3.6 V・1 A |
| 相抵抗・相インダクタンス | 3.6 Ω・5.8 mH |
| ステップ角・1回転 | 1.8°・200 ステップ |
| 保持トルク | 130 mN·m |

## PWM と停止

PWM はフリーランのアップカウント、約 50% のデューティ比を使用します。SDK から取得した `clk_sys` と 8.4 ビット分周値を使用し、`actual_hz = 16 × clk_sys / (div16 × (TOP + 1))` で設定上の周波数を求めます。2台同期では両スライスを同じレジスタ書き込みで起動します。PWM は分周値ごとにカウントを進めるため、実機上の初回エッジの差は T08 で測定します。

A4988 の STEP HIGH/LOW 最小値は各 1 µs、DIR のセットアップ／ホールドは各 200 ns です。起動時は外付け抵抗と出力ラッチの初期化で安全側に保持します。切り替えや停止時はカウンタを先に止め、2 µs 待ってから STEP を LOW、ENABLE を HIGH にします。次の発音の準備では GPIO の STEP 出力を LOW に保持して PWM を設定し、励磁から 20 ms 経って発音します。[Allegro A4988 データシート](https://www.allegromicro.com/-/media/files/datasheets/a4988-datasheet.pdf) · [RP2350 データシート](https://pip.raspberrypi.com/categories/1214-rp2350)

USB 切断、STOP、タイムアウトで全チャンネルの発音を解除します。250 ms のウォッチドッグで異常時に再起動し、待機状態へ戻ります。ファームウェアの停止機能は、物理的な電源遮断の代替ではありません。モーターを差し替える作業や異常発熱・機械的な異常への対応は 12 V 電源を切って行います。

## Arduino による切り分け

Phase 0 の既存コードは [Step_test](../Step_test/Step_test.ino) と [Lchika](../Lchika/Lchika.ino) に保存しています。Arduino IDE で同じ配線を診断できます。`Lchika` は両ドライバを解除した状態で LED と USB を確認します。`Step_test` のシリアル設定は 115200 bps、`1`/`2` はそれぞれの 50 Hz、`3`/`4` は 440 Hz、`5`/`6` は音階です。この Arduino 版の発音中にはシリアル入力を処理しません。
