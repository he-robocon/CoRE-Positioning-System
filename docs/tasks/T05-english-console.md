# T05 コンソール・ログの英語化

## 目的
人が画面で読む出力をすべて英語にそろえる（Tab5 の画面とダッシュボード、`uwb-probe check` はすでに英語）。

## 対象
- Tab5: `tab5-anchor/main/console_cmds.c`（show / stats / set / save の出力とヘルプ）、`main.c`・`settings.c` の `ESP_LOG*`、`dw3k_strerror()`（`uwbdrv/dw3k.c`）
- RPi: `rpi-tagd/src/*.c` の printf / fprintf（uwb-probe の id / init / rx / tx、uwb-tagd の統計とエラー、設定の読み込み）
- Python: `server/live_server.py`、`fieldtest/*.py`、`simulator/run_sim.py` のコンソール出力と argparse のヘルプ

## 方針
- **コメント・ドキュメント・コミットメッセージは日本語のまま**（変えない）
- 文体: 短く。状態は `OK` / `ERROR: ...`、助言は `-> check ...` の形（`check_eval.c` に合わせる）
- 数値と単位の書き方を統一（`20.0 Hz`、`-61.8 dBm`、`+3.2 mm`）
- テストが出力の文字列を見ている所（例: `scripts/test_all.sh` の `OK: 0 failed`、Python テストの判定）は合わせて直す

## 完了条件
- `grep -P '[\p{Han}\p{Hiragana}\p{Katakana}]'` で、上の対象の **文字列リテラル** に日本語が残っていない（コメントは除く）。確認用のスクリプトを `scripts/check_english.py` に置き、`test_all.sh` から呼ぶ
- README の出力例を更新
- `./scripts/test_all.sh` が通る、C のビルドで警告なし
