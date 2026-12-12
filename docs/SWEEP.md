# 発音特性調査

周波数ごとに発音を観察し、モーター別の実用音域を決めるための記録を取ります。先に [T01～T05 の実機試験](HARDWARE_TESTS.md) で結線と動作を確認します。

## GUI

1. 実機モードで Pico を接続し、**モーター設定・スイープ** タブで対象のモーター ID を選択します。
2. 開始・終了 Hz と刻み Hz を指定するか、**半音刻み** を選択します。半音刻みは開始 Hz から周波数比 `2^(1/12)` で進みます。発音と休止をミリ秒で指定します。
3. **単音試聴** は「単音 Hz」を1回発音します。**スイープ開始** は CSV を作成して範囲を順に試します。評価を有効にした場合は各発音の後に分類と備考を入力し、**評価を記録して次へ** を押します。中止は STOP です。
4. **評価 CSV を開く** で対象モーターの記録を読み込み、**推奨音域に反映** で保存します。連続した正常発音の点が2点以上ある場合、点数が最大の区間を候補にします。点数が同じ場合は幅の広い区間を選びます。中間周波数の未試験部分は測定済みとして扱いません。

## CLI

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 sweep 1 --rate
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 sweep 2 --frequencies 50 55 60 65 82 --ms 800 --rest-ms 1200 --direction 1 --rate
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts/host.ps1 --port COM5 sweep 1 --semitones 36 72 --output artifacts/motor1_halfsteps.csv
```

既定値は発音 1000 ms、休止 1000 ms。既定の 17 点は 50、65、82、100、131、165、196、220、262、330、392、440、523、659、784、880、1000 Hz です。`--frequencies` は任意の試験点、`--semitones` は MIDI ノート番号の両端を含む半音列を指定します。試験周波数はファームウェアの設定範囲内に収めます。方向省略時は現在の設定を使います。

`--rate` を指定すると、各発音の終了後に分類と備考を入力できます。分類は正常発音、音量不足、ガタつき、共振、脱調の疑い、発音不可、未評価です。評価の省略時は「未評価」として保存します。

出力は Excel で開ける UTF-8 BOM 付き CSV です。既定で `artifacts/sweep_m<ch>_<日時>.csv` に新規作成し、発音が完了するたびに行を保存します。同名のファイルがあれば別名を指定します。記録項目は試験日時（タイムゾーン付き）、チャンネル、指令周波数、PWM 設定上の実周波数、誤差、指定時間、方向、ユーザー評価、備考です。

`actual_hz` は STEP 周波数の設定から算出した値です。実際の音響周波数、音圧、脱調の有無は、対応する測定手段を使ったときに測定条件とともに記録します。低音のガタつきや共振は備考に観察条件を書き、Phase 2 でモーター別に比較します。
