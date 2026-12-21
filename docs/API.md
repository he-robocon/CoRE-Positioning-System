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

## 配信するロボットを指定する
既定は全ロボット。指定したロボットだけにすると、UDP・WebSocket（`/ws`）・HTTP（`/api/robots`）のすべてで、`robots` にそのロボットだけが入る（指定のないロボットは出ない。合うものがなければ `robots` は空で、全ロボットには戻らない）。
Tag の「使わない」（測位・画面からも外れる）とは別で、**配信だけ**を絞る。

- 指定のしかた: ロボット名（`RKGR`）、チームコード（`TKG` と書くと `TKG/Attacker`・`TKG/Builder` など `/` の前が同じ全ロボット）、Tag の ID（`3`）。大文字小文字・前後の空白は無視
- 起動時: 設定の `distribution.robots: [RKGR, FLBR]` か、`live_server.py --pub-robots RKGR,FLBR,3`（こちらが優先）
- 実行中: `POST /api/distribution/robots` に `{"robots": ["RKGR", "TKG", 3]}`（`null` で全ロボットに戻る）。`GET` で、いまの指定（`null` は全ロボット）
- 次のフレームから効く。`seq` は続く。`schema` は変わらない（`robots` の数が減るだけ）
- 審判システムへの橋渡し（`aref_bridge.py`）は配信の UDP を読むので、絞ると橋渡しにも絞ったものだけが届く

## ダミー（動くロボットの偽の位置。本番では使わない）
何も接続されていないとき（Anchor・Tag・基準点からの報告が 3 秒ない）、ダッシュボードの **DUMMY** ボタン（`POST /api/dummy {"on": true}` でも同じ）で、
設定の Tag（`robot` の名前が RED 1〜・BLUE 1〜 なら名前どおりの動き、チームコードなどそれ以外の名前の Tag にも別の動きを 1 つずつ。使わない Tag は出ない）が動くダミーのロボットを出せる。画面・配信 API（`/ws`・`/api/robots`・UDP）にそのまま出て、**`mode` は `DUMMY`**。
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

## 審判システムへの橋渡し（`server/aref_bridge.py`）
審判システム（`CoRE_AutoRefereeSystem`）は、位置を MQTT の `position/raw` で受け取る（その README の「4.11 位置情報」）。
操縦者（選手）画面は `position/red` / `position/blue` のうち自分の同盟のトピックだけを購読して、フィールドマップに自機と味方を出す（審判の俯瞰は `position/all`）。
この配信 API の UDP を受けて、**審判システムには手を入れずに**そのトピックへ直接出す別プロセスが `server/aref_bridge.py`。測位サーバにも手を入れていない。
```bash
python3 server/live_server.py --pub-udp 127.0.0.1:47101                      # 測位サーバ（実機）
python3 server/aref_bridge.py --udp 47101 --mqtt 192.168.3.100 --live-only    # 審判 PC のブローカー（既定ポート 1883。**審判システムの `.env` の `MQTT_REF_PORT` が違えば `192.168.3.100:21883` のように**）へ。出撃したロボットだけ、セッティング開始から試合終了まで送る
server/desktop_app.py --aref-mqtt 192.168.3.100:21883                         # 上の 2 つをデスクトップアプリがまとめて起動する（閉じると一緒に止まる。メニューの項目は `server/install-launcher.sh --aref-mqtt ...`）
python3 server/aref_bridge.py --udp 47101 --dry-run                           # 送る内容を見るだけ（ブローカー不要。出撃の絞り込みなし）
./scripts/run_system.py demo --aref-mqtt 192.168.3.100                        # 実機なしの全体を動かして、橋渡しも起動する
```
- **出撃したロボットだけ送る**（既定。`--select sortie`）: 審判システムの `game/playerView`（試合の状態。審判システムが 1 秒に 1 回以上出している）を**読むだけ**で、
  出撃枠（`robotStatus[]` の `allianceId` と `teamName`）を知り、その枠に入っているロボットの位置だけを `position/raw` へ送る。審判システムの設定・コードは変えない。
  - どの Tag がどの枠か: Tag のロボット名（校正ページの Tag タブ）が `teamName`（チームコード）と同じか（`--match team`。大文字小文字・前後の空白は無視）。
    CoRE-1 で同じチームが複数台出るときは、ロボット名を `TKG/Attacker`（チームコード/ノード種別）にする。チームコードだけでは枠が決まらないときは送らない。陣地（`RedBase` など）はチームコードでは決めない
  - 出撃が変わったら（`teamsetting` の登録し直し）、次の `game/playerView` から自動で追従する。ログに `sortie: Red1=TKG/Attacker, …` と出る
  - **出撃の情報がまだ来ない・5 秒（`--sortie-stale`）途切れたら、何も送らない**（審判システムが止まった・つながっていないときに、古い出撃で送り続けない）。出撃が 0 件でも何も送らない
  - `--id-map 12=Red5`（Tag の ID → 枠）で決めた Tag も、その枠が出撃しているときだけ送る
  - `--select all` で出撃に関係なく全部送る（試験用。ロボット名 `RED 1` → `Red1` の対応は `--match slot`、`--select all` の既定）。`--dry-run` は購読しないので `--select all` になる
- **試合の状態で送る・送らない**（既定。`--phases Setting,Ready,Running,Paused`。2026-12-03）: 同じ `game/playerView` の `gamePhase` を読んで、
  **セッティング開始（`Setting`）から送り始め、試合終了（`Finished`）で送るのをやめる**。購読を足さず、審判システムへ何も返さない（出撃枠を読むのと同じ 1 つの購読）
  - 審判システムの状態は `Standby → Setting → Ready → Running → Finished →`（次のラウンドの）`Standby` と進む（審判システムの README「Game Phase 詳細定義」）。
    ラウンドごとに `Setting` で再開し、`Finished` で止まる。`Standby`（セッティングの前）も送らない
  - 一時停止は `isPaused`（状態は `Running` のまま）なので、止めずに送る
  - `gamePhase` がない・空・`game/playerView` が 5 秒途切れたときは、状態がわからないので送らない
  - `views`（既定）は、送らない状態になった最初のフレームで、出していた `position/red`・`blue`・`all` を**1 回だけ空にする**（retain された最後の位置が残って、後から開いた画面に終わった試合の位置が出ないように）。
    そのあとは何も出さない。出す前（Standby など）に空は出さない。`raw` は retain がないので止めるだけ（審判システムが 3 秒で表示から外す）
  - 状態が変わるたびにログへ `game phase: Setting (sending positions)` のように出る。`--stats-every` の行にも `game phase …` が出る
  - `--phases any` で状態を見ずに送る（リハーサル用。`desktop_app.py --aref-dummy` は既定のままなので、審判システムが Standby のあいだ画面に出したいときは、橋渡しを直接起動して `--phases any`）。
    送る状態を変えるなら `--phases Running` のように（`Standby,Setting,Ready,Running,Paused,Finished` から。大文字小文字は審判システムと同じく区別する）。`--select all`・`--dry-run` は `game/playerView` を読まないので、状態では絞らない
- **送り先（`--publish`）**:
  - `views`（既定）: `position/red`・`position/blue`・`position/all` へ直接出す（retain 付き・QoS 0。操縦者画面が後から開いても最新が見える）。
    中身は `{"field":{"width":12.0,"height":8.0},"positions":[{"id":"Red1","x":2.291,"y":5.731}],"updatedAt":"…Z"}`（審判システムの README「4.11」の形）。
    赤のトピックには ID が `Red…` の位置だけ、青には `Blue…` だけ（相手の位置が自分の同盟のトピックに入らない）。出撃が変わって空になったトピックも、空で出して地図から消す。
    見失った・来なくなったときは出さなくなり、画面は `updatedAt` が 5 秒古くなると「途絶」を出す。`field` は測位サーバのフレームの大きさ（`--field 24,15` で上書き）
  - `raw`: `position/raw` だけへ出す（`{"positions":[…],"timestamp":"…"}`。retain なし）。審判システムの集計サーバが `position/raw` から `position/red|blue|all` を出す処理を持っているときは、
    **二重になるので `--publish raw` にする**（2026-12-02 時点では、手元の `CoRE_AutoRefereeSystem` の `main` にその処理は見当たらない）
  - 購読するのは `game/playerView` の 1 つだけ（QoS 0 で頼む）で、読んだ内容を審判システムへ返すことはない。審判システムの設定・状態には触らない
- **独立**: 別プロセス。審判システムが止まっていても・遅くても測位サーバは変わらない。つながらない間の分は捨てて溜めず、つながったら最新から送る。
  新しいフレームが来なくなったら送るのもやめる（審判システムが 3 秒で表示から外す）
- **送る内容**: 位置は mm まで（`theta` なし）。10Hz まで（`--rate`。審判システムは 200ms ごとにまとめ直す）
  - `--match slot` のとき: ロボット名 `RED 1` → `Red1`、`BLUE 3` → `Blue3`、`RED BASE` → `RedBase`。ほかの対応は `--id-map 12=Red5`（Tag の ID → AllianceID）
  - 送るのは `ok`・`degraded` だけ（`--no-degraded` で `ok` だけ）。`lost`（古い位置）・`acquiring`（位置がまだ）・名前の対応がないものは送らない
  - **`theta`（機体の向き）は送らない**。`heading_deg` は進行方向で、機体の向きではないため（上の「向き」）
  - 座標は変換しない。配信 API の座標系（原点は左下の赤サイド側・x が長辺・y が短辺・m）は、審判システムの「原点は左下・x が右・y が上」と同じ
- **PC が別のとき（本番はこの構成）**: 橋渡しは**測位サーバの PC で動かす**（サーバとは `127.0.0.1` の UDP でつなぐ）。審判 PC には何も入れず、その MQTT ブローカー（TCP 1883）へ LAN 越しにつなぐ（`--mqtt <審判 PC の IP>`）。
  - **ポートは審判システムの `.env` の `MQTT_REF_PORT`**（既定 1883。同じ PC で別の mosquitto が 1883 を使っていると 21883 などにする）。違うブローカーへ出しても橋渡しはエラーを出さず、操縦者画面には何も届かない
    （審判システムのブローカーは `game/playerView` が流れているので、`mosquitto_sub -h <IP> -p <ポート> -t game/playerView -C 1` で見えるかで合っているか分かる。橋渡しのログに `sortie: Red1=…` が出ても分かる）
  - 審判 PC のブローカーが LAN から 1883 で受けられること（ファイアウォール・ブローカーの listen の設定）を、先に `mosquitto_sub -h <審判 PC の IP> -t 'game/playerView' -C 1` で確かめる。つながらない間は橋渡しが「cannot connect」を出して捨て、つながったら自動で始める
  - **両方の PC の時計をそろえる**（NTP。`chronyc tracking` などで確認）。操縦者画面は `updatedAt`（測位サーバ PC の時計）を、画面の PC の時計と比べて「途絶」を判定する（5 秒）。ずれが大きいと、動いていても途絶に見える・止まっても途絶に見えない
- `--live-only`: `mode` が `LIVE` のフレームだけ送る。ログの再生・ダミーを本番の審判システムへ流さないために、本番では付ける（`views` は retain されるので特に）
- **測位サーバのダミー（DUMMY ボタン）を審判システムまで通す**（`--with-dummy`）: `--live-only` は `DUMMY` のフレームを送らない。ダッシュボードの DUMMY ボタンで出したダミーを、操縦者画面まで通して試すときは、
  `--live-only` の代わりに `--with-dummy` を付ける（`LIVE` と `DUMMY` を送る。ログの再生は送らない。`--live-only` とは一緒に指定できない）。**本番では付けない**。
  ダミーのフレームは、Tag の名前がチームコードでも `RED 1` でも出撃の枠に対応づける（本物の `LIVE` のフレームはチームコードだけ。`RED 1` という名前だけでは枠にしない）。出撃の絞り込みは本物と同じに効く。
  ダミーを切ると、次のフレームから空になり、操縦者画面の地図から消える
- **ダミー（橋渡しのコマンド）**（`--dummy`）: 測位サーバも UDP もなしで、動くダミーのロボット（赤・青 各 5 台。`--dummy-robots` で 1〜7）の位置を送る。審判システム側の画面・マップ表示・配信の試験用。
  `--dummy-dropout 5` で RED 1 が周期的に lost になり（送られなくなる）、審判システムの 3 秒失効を確かめられる。
  ダミーのロボット名は `RED 1` なので枠の名前で対応づける（`--match slot`）。出撃の絞り込みは効く（審判システムで出撃した枠だけ動く）。`--select all` なら全部動く。
  **本番では使わない**: 起動時に大きく警告を出し、`--live-only` とは一緒に指定できない
- 依存は標準ライブラリだけ（MQTT は QoS 0 の送信だけを自前で持つ）。テスト: `python3 server/test_aref_bridge.py simulator/out/raw.log`（偽ブローカーと、入っていれば本物の mosquitto。実機・審判システムなし）

**確かめたこと（2026-12-02）**: `scripts/run_system.py demo --aref-mqtt` で、疑似の電波 → `uwb-tagd` × 11 → サーバ → 橋渡し → 本物の mosquitto の `position/raw` まで、
赤・青 各 5 台の位置が流れる。出撃の絞り込みは、本物の mosquitto に `game/playerView` を出して、出撃した枠（2 台）の位置だけが流れることを確かめた。
`position/red`・`position/blue` は、後から購読した相手に retain された最新の自同盟の位置だけが届くことまで、本物の mosquitto で確かめた（`test_aref_bridge.py`）。
（審判システムの実物の `game/playerView` では未確認。形は審判システムの README「4.6」・`robotStatus[]` による。）
試合の状態（2026-12-03）: 偽ブローカーと本物の mosquitto に `game/playerView` を出して、`Standby` は送らない → `Setting` から送る → `Ready`・`Running`・一時停止中も送る →
`Finished` で 1 回だけ空にして止まる（後から購読した画面にも空が届く）→ 次のラウンドの `Setting` でまた送る、までを確かめた（`test_aref_bridge.py`）。状態の名前・遷移は審判システムのソース（`GamePhase`・`aggregator_server/src/states`）で読んだ。審判システムの実機では未確認。

**まだ確かめていないこと**:
- 審判システムの実物の画面（`shogun_console` の `/player_view/red|blue`、`pilot_monitor`）で、実際に地図に出るか（購読する側のコードは読んで、形を合わせてある）。
  審判システムの集計サーバに `position/raw` → `position/red|blue|all` の振り分けが入ったら、同じトピックを二重に出さないよう `--publish raw` に切り替える
- **CoRE-1 のフィールドの大きさ**: こちらは CAD の 27.6 × 18.4 m、審判システムのルール設定（`CORE1_FIELD_DIMENSIONS`）は 24 × 15 m。`field` と座標がそろわないと、地図の位置がずれる。CoRE-1 で使う前に決める（`--field` で `field` だけは変えられる）
- 審判システムの画面で、赤が左・青が右になるか（こちらは赤サイドが x = 0）。フィールド寸法はこちらから送らず、審判システムが自分のリーグ設定から決める（CoRE-2 は 12 × 8 m のはず）
- `AllianceID`（`Red1` など）は審判システムでは「出撃枠」。試合ごとにどのロボットがどの枠に入るかは、こちらはロボット名から決めている

## ほかの API（ダッシュボード・校正用）
`GET /api/state`（`api_version: 1`）・`GET /events`（SSE）・`GET /api/calib` などは、画面と校正のための内部向け。
外部ツールは上の配信 API を使う（内部向けは予告なく項目が変わる）。
