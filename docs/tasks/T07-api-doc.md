# T07 外部ツール向け API 仕様書とサンプル

## 目的
自動審判などの別のツールが、測位サーバから位置を取れるようにする。

## 対象（すでにある）
`server/live_server.py`: `GET /api/state`（JSON）、`GET /events`（SSE、5Hz）、`POST /api/marker`、`POST /api/reset_baseline`

## やること
1. `server/API.md`: 各エンドポイント、JSON の全フィールド（型・単位・意味・null になる条件）、例。座標系（原点はフィールド左下の赤側、x = 長辺、単位 m）を明記
2. JSON Schema `server/api_state.schema.json` を作り、`server/test_live.py` で `snapshot()` の出力がスキーマに合うことを確かめる（`jsonschema` がなければ簡単な自前チェックでよい。依存を増やすなら requirements に書く）
3. サンプルクライアント `server/examples/client.py`（標準ライブラリだけで SSE を読み、Tag の位置を表示）
4. 互換性の約束を書く: フィールドの追加はしてよい、削除・意味の変更は `api_version` を上げる（`snapshot()` に `api_version: 1` を追加）

## 完了条件
- スキーマのテストが `test_live.py` に入って通る
- `python3 server/live_server.py --replay simulator/out/raw.log` を動かした状態で、サンプルクライアントが位置を表示する
- `./scripts/test_all.sh` が通る
