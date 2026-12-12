# Phase 1 ハードウェア

Windows PC は USB CDC 経由で Pico 2（RP2350 ARM Cortex-M33）に指令を送ります。Pico 2 の PWM と GPIO が 2台の A4988 を制御します。STEP の周期は各 PWM スライスが決めます。

## ピン割り当て

| 信号 | Motor 1 GPIO（物理ピン） | Motor 2 GPIO（物理ピン） |
| --- | --- | --- |
| STEP | GP0（1） | GP4（6） |
| DIR | GP1（2） | GP5（7） |
| ENABLE | GP2（4） | GP6（9） |
| PWM スライス | 0 A | 2 A |

各 PWM スライスの A/B 出力はカウンタと分周を共有します。独立した発音周波数が必要なチャンネルは別スライスに割り当てます。[Pico 2 ピン配置](https://pip-assets.raspberrypi.com/categories/1005-raspberry-pi-pico-2/documents/RP-008301-DS-1-Pico-2-Pinout.pdf) · [Pico SDK PWM API](https://www.raspberrypi.com/documentation/pico-sdk/hardware.html#hardware_pwm)

## 電源・ドライバ

- Pico 2 は USB 給電。A4988 の VDD は 3.3 V、VMOT は 12 V、GND は共通。各 VMOT の直近に 100 µF 電解コンデンサを接続します。
- ENABLE は LOW で励磁し、外部 10 kΩ でプルアップ。STEP と DIR は外部 10 kΩ でプルダウン。RESET と SLEEP は HIGH、MS1・MS2・MS3 は LOW（フルステップ）です。
- 2台とも R100（0.1 Ω）、VREF 0.560 V に調整済みです。仕様の計算式 `ITripMAX = VREF / (8 × Rs)` から電流制限設定値は 0.7 A。フルステップ駆動時の相電流は設定値の約 70.7%（約 0.495 A）です。[Allegro A4988 データシート](https://www.allegromicro.com/-/media/files/datasheets/a4988-datasheet.pdf)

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
