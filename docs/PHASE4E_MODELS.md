# Phase 4E モデルと処理方式

| 候補 | 要件と配布判断 |
| --- | --- |
| Basic Pitch 0.4.0 | 採用。Spotify の ICASSP 2022 モデル。Apache-2.0 の ONNX を既存版から継承。モデル 230,444 バイト、SHA-256 `2c3c1d144bfa61ad236e92e169c13535c880469a12a047d4e73451f2c059a0ec`。CPU 実行、CUDA 対応 ONNX Runtime がある場合は明示選択可能。 |
| FFT POLY | 実測した比較用。既存 NumPy の FFT、ピークと倍音の解析、発音安定化を活用。高調波の多い音や短音のオンセットで劣った。 |
| MT3 | Apache-2.0 の研究実装。T5X/JAX と公開チェックポイントが必要。Windows ポータブルでの推論と依存の分離を実機環境で確認できていないため見送り。 |
| YourMT3+ | 複数楽器モデル。研究実装の依存と取得する重みごとの利用条件を検証する必要があり、今回の配布・比較には含めていない。 |
| Onsets and Frames／Kong らの高解像度ピアノモデル | ピアノの発音開始・終了を評価する候補。専用の TensorFlow または PyTorch バックエンドと別チェックポイントが必要で、汎用モデルに対する独立評価は未実施。 |
| Demucs／MDX／BS-RoFormer | モデルによってボーカル・ベース・ドラム等を分離できる。弦楽の個々の声部を保証する仕様ではない。推論環境と配布対象チェックポイントの再配布条件を検証できていないため同梱を見送り。 |
| HPSS | 時間方向と周波数方向のメディアンとソフトマスクで倍音成分を分離する比較実装。反復や打撃音にも影響し、追加評価16曲の平均 Note F1 が改善しなかったため通常解析には組み込んでいない。 |

モデルの原典と配布元。[Spotify Basic Pitch](https://github.com/spotify/basic-pitch) · [ICASSP 論文](https://arxiv.org/abs/2203.09893) · [MT3](https://github.com/magenta/mt3) · [YourMT3+](https://arxiv.org/abs/2407.04822) · [Onsets and Frames](https://arxiv.org/abs/1710.11153) · [Kong らのピアノ採譜](https://github.com/bytedance/piano_transcription)

分離の原典。[Demucs](https://github.com/facebookresearch/demucs) · [MDX-Net](https://arxiv.org/abs/2111.12203) · [BS-RoFormer](https://arxiv.org/abs/2309.02612) · [FitzGerald の HPSS](https://librosa.org/doc/main/generated/librosa.decompose.hpss.html)

実測環境は NVIDIA GeForce RTX 3050、6144 MiB、確認時の空きは4292 MiB、ドライバー610.88。標準の ONNX Runtime は CPU と Azure の provider を列挙した。CUDA 推論、VRAM ピーク、GPU による処理時間は未計測。既存プロセスへの変更は行っていない。CUDA を利用できない場合は CPU で実行し、解析結果に切替を表示する。[ONNX Runtime の CUDA 要件](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html)

STUDIO では FFT POLY と照合する候補も比較した。旧17曲で Note F1 が変わらず、Frame F1 はわずかに低下したため現在の STUDIO は HIGH と同じ採譜処理を使う。最大10台の編曲、曲構造の表示、参考 MIDI は両モードで使用できる。
