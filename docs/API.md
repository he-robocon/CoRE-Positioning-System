# 配信 API（全ロボットの位置・スキーマ v1）

審判システム・観客用の画面・自動審判などの別のツールが、全ロボットの位置を受け取るための決まり。
実装は `server/publish.py`、サンプルは `server/examples/robots_client.py`、スキーマは `server/robots_frame.schema.json`。
内部の状態を見るための `/api/state`（ダッシュボード用）とは別で、**こちらを外部ツールの入口にする**。

## 経路
| 経路 | 使い方 | 向いている相手 |
|---|---|---|
| WebSocket | `ws://<サーバ>:8080/ws` につなぐと、新しいフレームが出るたび（既定 20Hz）にサーバが JSON を 1 つ送る | 観客用の画面、審判ツール |
| UDP | サーバを `--pub-udp host:port` で起動すると、その宛先へ同じ周期で送る（何個でも指定できる）。ブロードキャスト（例 `192.168.0.255:47101`）・マルチキャスト（例 `239.255.47.101:47101`）も可 | 審判システム（つなぐ手間がなく、受け手が増えても送信側は変わらない） |
| HTTP | `GET /api/robots` で最新の 1 フレーム | 確認、周期の遅いツール |

どれも **同じ内容の JSON（UTF-8）**。サーバが `--no-pub` のときは `/ws`・`/api/robots` は 503。
UDP は届く保証がなく、再送もしない（次のフレームが 0.2 秒後に来る）。欠けても `seq` で分かる。
配信の失敗（宛先に届かない、クライアントが切れた）で測位は止まらない。

## フレーム
```json
{"schema":1,"seq":1234,"t":1764300000.123,"mode":"LIVE",
 "field":{"w":12.0,"h":8.0},
 "system":{"anchors_fresh":4,"anchors_total":4,"reference_online":true,"output_lag_s":0.3},
 "robots":[{"id":1,"name":"RED 1","team":"red","x":2.29,"y":5.73,
            "quality":"ok","age_ms":340,"sigma_m":0.04,"rate_hz":20.0,
            "vx":0.52,"vy":-0.31,"speed_mps":0.61,"heading_deg":-30.8,"heading_sigma_deg":3.1,"heading_quality":"moving"}]}
```
| 項目 | 型 | 意味 |
|---|---|---|
| `schema` | int | 形式の版。今は 1 |
| `seq` | int | フレームの番号（サーバを起動してから 0 から 1 ずつ増える）。欠けの検出に使う |
| `t` | number | フレームを作った時刻（Unix 秒、サーバの時計） |
| `mode` | string | `LIVE`（実機）、`REPLAY xN`（ログの再生）、`DUMMY`（ダッシュボードのダミー。偽の位置）など。本番の判定にこれを使ってもよい |
| `field.w` / `field.h` | number | フィールドの大きさ [m]（x 方向 / y 方向） |
| `system.anchors_fresh` / `anchors_total` | int | 直近 1 秒に受信できた Anchor の数 / 設定にある数 |
| `system.reference_online` | bool | 基準点が動いているか（補正の学習が続いているか） |
| `system.output_lag_s` | number | 位置を意図的に遅らせている時間 [s]（なめらかにするため。`age_ms` に含まれる） |
| `robots[].id` | int | Tag の ID |
| `robots[].name` | string | ロボット名（設定の `robot`。例 `RED 1`） |
| `robots[].team` | `red` / `blue` / `neutral` | 名前から決めたチーム |
| `robots[].x`, `y` | number / null | 位置 [m]。**座標系: 原点はフィールドの左下（赤サイド側）、x = 長辺方向、y = 短辺方向**。位置がまだ 1 回も出ていない（`acquiring`）ときは null |
| `robots[].quality` | string | 下の表 |
| `robots[].age_ms` | int / null | その位置が出てから何 ms たったか。まだ出ていなければ null |
| `robots[].sigma_m` | number / null | 位置の不確かさ（推定の標準偏差）[m]。目安であり、実際の誤差の保証ではない |
| `robots[].rate_hz` | number / null | 位置が更新されているレート [Hz] |
| `robots[].vx`, `vy` | number / null | 速度 [m/s]（座標系は位置と同じ）。直近 1 秒の位置に直線を当てて求める。`lost` / `acquiring` のときは null |
| `robots[].speed_mps` | number / null | 速さ [m/s] |
| `robots[].heading_deg` | number / null | **進行方向** [度]。x 軸（赤サイドから青サイドの向き）が 0°、反時計回りが正（−180〜180）。分からなければ null。**機体が向いている方向ではない**（下） |
| `robots[].heading_sigma_deg` | number / null | 進行方向の不確かさ（標準偏差の目安）[度]。速いほど小さい（1 m/s で約 3°、0.4 m/s で約 9°）。`heading_quality` が `moving` のときだけ |
| `robots[].heading_quality` | string | `moving`（動いていて、向きが出ている）/ `held`（止まったので、止まる直前の向きを 2 秒だけ保っている）/ `unknown`（遅い・止まっている・位置がない） |
| `part`, `parts` | int | UDP で、フレームが大きくて分けて送られたときだけ付く（下） |

### quality
| 値 | 意味 | 受け取る側の使い方の目安 |
|---|---|---|
| `ok` | 追跡中。不確かさが小さく、更新も十分 | そのまま使う |
| `degraded` | 位置は出ているが、不確かさが大きい（0.30 m 以上）、更新が遅い（3Hz 未満）、受信できる Anchor が 3 台未満のどれか | 使えるが、表示を変える（色を薄くする等） |
| `lost` | 受信がない、または最後の更新から 1 秒以上たった。`x`, `y` は**最後の位置**のまま | 古い位置として扱う（`age_ms` を見る） |
| `acquiring` | 受信は始まっているが、位置がまだ出ていない。`x`, `y` は null | 表示しない |
### 向き（進行方向）について
UWB が測るのは位置だけなので、向きは**最近の動きの方向**から求めている。メカナム・オムニのように横にも動ける足回りでは、
機体の向きと動く方向が違う。機体の向きが必要なら、ロボットの IMU の値をもらう設計変更が要る（`CLAUDE.md` の「ロボットは位置を使わない」の見直し）。
速さが 0.3 m/s 未満のときは、位置の雑音（数 cm）で向きがばらばらになるので出さない（`held` か `unknown`）。
速度・向きは、位置と同じく `output_lag_s`（0.3 秒）遅れた出力から求めている。

閾値はサーバの設定 `distribution`（`simulator/config/server.yaml`）で変えられる。

### UDP のとき
- 1 つのデータグラムは約 1400 byte 以下（ロボット 10 台なら 2 つに分かれる。速度・向きの項目を足したため）。大きいときは `robots` を分けて、同じ `seq` で `part`（0 から）と `parts`（全部の数）を付けて送る。分けないときは `part`・`parts` は付かない
- 受け取る側は、同じ `seq` の `part` を集めて 1 つにする（`examples/robots_client.py` の `iter_udp`）。一部が欠けたら、そのフレームは捨ててよい
- マルチキャストで受けるときは、宛先のグループに参加する（`IP_ADD_MEMBERSHIP`）

## ダミー（動くロボットの偽の位置。本番では使わない）
何も接続されていないとき（Anchor・Tag・基準点からの報告が 3 秒ない）、ダッシュボードの **DUMMY** ボタン（`POST /api/dummy {"on": true}` でも同じ）で、
設定の Tag（RED 1〜・BLUE 1〜）が動くダミーのロボットを出せる。画面・配信 API（`/ws`・`/api/robots`・UDP）にそのまま出て、**`mode` は `DUMMY`**。
本物のデータが来ているときは入れられず（409）、ダミーの途中で本物が来たら自動で切れる（偽の位置が本物と混ざらない）。リーグを切り替えてもダミーは続く。
ダミーの間の Tag の取得元（設定ページの Tag）は、登録した予定の IP（なければ `10.42.1.<id>`）。

## 互換性の約束
- 項目を**増やす**のは版を上げずに行う。受け取る側は知らない項目を無視すること
- 項目の削除・型や意味の変更・単位の変更は `schema` を上げる（古い版も、しばらくは並べて出す）
- `robots` の並びは Tag の ID の順（設定の順）。順序に意味を持たせない

## 使ってみる
```bash
python3 server/live_server.py --replay simulator/out/raw.log --pub-udp 127.0.0.1:47101   # 実機なしで
python3 server/examples/robots_client.py ws   localhost:8080
python3 server/examples/robots_client.py http localhost:8080
python3 server/examples/robots_client.py udp  47101
```
テスト: `python3 server/test_publish.py simulator/out/raw.log`（スキーマ・品質・速度と向き・UDP・WebSocket・HTTP。実機なし）。

## ほかの API（ダッシュボード・校正用）
`GET /api/state`（`api_version: 1`）・`GET /events`（SSE）・`GET /api/calib` などは、画面と校正のための内部向け。
外部ツールは上の配信 API を使う（内部向けは予告なく項目が変わる）。
