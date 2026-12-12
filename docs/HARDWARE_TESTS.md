# Phase 1 実機試験 T01–T12

旧ファームウェアのユーザー確認結果は [Phase 1 実機試験記録](PHASE1_RESULTS.md) を参照してください。この手順は後続ファームウェアの回帰試験にも使用します。

## 準備と操作

1. [ハードウェア仕様](HARDWARE.md) どおりに配線されていることを確認します。12 V を切った状態で Pico 2 に UF2 を書き込み、T01 を実行します。
2. T02 以降を実行する前に、モーターを固定し、可動部の周囲を空け、すぐに 12 V 電源を切れる状態にします。測定する場合はロジックアナライザーの GND を共通 GND へ、入力を確認対象の STEP・ENABLE・DIR へ接続します。
3. 12 V を投入し、試験 ID を1件指定します。VS Code の `Motor_Sound: CLI` では `T02` のように ID だけを入力できます。

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 ports
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 --log artifacts/T01.log test T01
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 --log artifacts/T02.log test T02
```

実際の COM 番号と試験 ID に置き換えます。中断は Ctrl+C で、CLI が STOP 送信を試みます。安全を確保する必要があるときは 12 V 電源を切ります。

## 判定基準

T02–T11 は終了時に対象チャンネルの STEP が LOW、ENABLE が HIGH に戻ることを確認します。信号を測定する場合は、STEP の周期を STATUS の `actual_hz` と比較し、判定には計測器とクロックの精度を考慮します。音質や音量は別途記録します。

| ID | 操作・期待動作 | 合格基準 |
| --- | --- | --- |
| T01 | 12 V OFF。USB を接続し、機器識別と状態取得 | Motor_Sound v1 の応答があり、両方が `idle`。励磁・発音が始まらない |
| T02 | Motor 1 を 50 Hz、2 秒 | 指定時間内に Motor 1 だけが駆動し、終了後停止。低周波のガタつきがあれば記録 |
| T03 | Motor 2 を 50 Hz、2 秒 | 指定時間内に Motor 2 だけが駆動し、終了後停止。低周波のガタつきがあれば記録 |
| T04 | Motor 1 を 440 Hz、1 秒 | Motor 1 だけが指定時間駆動し、終了後停止 |
| T05 | Motor 2 を 440 Hz、1 秒 | Motor 2 だけが指定時間駆動し、終了後停止 |
| T06 | Motor 1 を MIDI 60・62・64・65・67・69・71・72 の順で各 400 ms | Motor 1 で8音分の出力を順に確認。Motor 2 は待機 |
| T07 | Motor 2 で T06 と同じ音階を演奏 | Motor 2 で8音分の出力を順に確認。Motor 1 は待機 |
| T08 | Motor 1 は 262 Hz、Motor 2 は 330 Hz。SYNC で 1.5 秒発音 | 両方が指定周波数で発音し、停止する。ロジックアナライザーで最初の STEP 立ち上がりを比較し、Phase 1 の試験基準として 10 µs 以内 |
| T09 | Motor 1 が上行、Motor 2 が下行。両方に8音ずつ指令し、切り替え時刻をずらす | 一方の音が切り替わる間、他方の STEP 周期が継続し、両方が最後まで完走する |
| T10 | 両チャンネルを 5 秒で開始。CLI が約 0.4 秒で STOP | 発音中だった両方が指定時間を待たず停止し、STATUS は両方 `idle`、`last_stop=STOP` |
| T11 | 両チャンネルを 5 秒で開始。CLI がハートビートを停止したまま STATUS を確認 | 約 1 秒で両方が停止し、STATUS は両方 `idle`、`last_stop=TIMEOUT` |
| T12 | 両方の発音が始まったら 5 秒以内に Pico 2 の USB を抜く。停止を観察し、再接続後に T01 を実行 | USB 断を検出し、両方が停止。再接続後は両方 `idle` で発音を再開しない。USB 給電の構成では電源断で Pico 2 が再起動する |

T08 のエッジ差、T09 の瞬間的な周期、DIR/STEP の波形など、計測器を使わなかった項目は未計測と記録します。全試験の判定は実行日時、ID、観察結果、ログ、判定を残してください。CLI の完了表示と PC 上のモックテストは、実機の観察結果とあわせて扱います。

## 初回の推奨順

T01 を確認してから T02〜T07 を1台ずつ実施し、T08〜T09 で2台を確認します。T10〜T12 は停止動作の確認です。波形確認では、必要に応じて GP0/GP4 と GP2/GP6 を同時に測り、停止、DIR 更新、周波数変更の前後を観察します。
