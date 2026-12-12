# Motor_Sound

- Phase 2・3・4A は Pico 2（RP2350 ARM）と A4988 2台の PWM を維持し、モータープロファイル、MIDI 演奏と Windows GUI を対象とする。
- ファームウェアは C++17 と Pico SDK、PC ツールは Python の `motor_sound` パッケージを使用する。
- ピン割り当てと通信仕様の変更はコード・テスト・該当文書に反映する。
- シリアルアクセスは GUI ワーカーに集約する。STOP でセッションを失効させ、プレビューで COM を開かない。
- 書き込み、励磁、実機試験はユーザーが明示的に指示したときだけ行う。
- `scripts/build.ps1` と `scripts/test.ps1` でビルドと自動テストを確認する。
- SDK、ツールチェーン、仮想環境、ローカル成果物と試験ログは Git に含めない。
