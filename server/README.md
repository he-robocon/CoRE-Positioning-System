# server — リアルタイム測位サーバ ＋ Web ダッシュボード

Tag・基準点（`rpi-tagd/` の uwb-tagd）から UDP で届く生データを受け取り、その場で位置を計算して、
ブラウザのダッシュボードに表示します。計算は `simulator/uwbsim/server.py`（シミュレータで検証済みのもの）をそのまま使います。

![ダッシュボード](docs/dashboard.png)

## 使い方
```bash
pip install numpy pyyaml
python3 live_server.py                     # UDP 47100 で受信 → http://<サーバのIP>:8080/
python3 live_server.py --replay ../simulator/out/raw.log            # 保存したログを実時間で再生
python3 live_server.py --replay raw.log --speed 2 --loop            # 2倍速で繰り返し
python3 live_server.py --config my_server.yaml --log-dir /data/uwb  # 設定と保存先を指定
```
- 受け取った生データは `logs/raw_YYYYmmdd_HHMMSS.log` に自動で保存します（`--log-dir ""` で保存しない）。
  `simulator/run_sim.py --replay` / `--calibrate` でそのまま使えます。
- 設定（Anchor 座標・Tag の高さとロボット名・基準点）は `simulator/config/server.yaml` と同じ形式です。
  ロボット名に `RED` / `BLUE`（または 赤 / 青）を含めると、チームの色で表示します。
- 依存は numpy と PyYAML だけ（Web サーバは Python 標準ライブラリ）。外部への通信はしません。

## ダッシュボード
| 場所 | 内容 |
|---|---|
| ヘッダ | 再生／ライブの表示と、`ANCHORS 6/6`・`TAGS 10/10`・`REF ONLINE`・`REC`（記録中）の状態チップ。下のラインが全体の状態色で光る |
| FIELD | フィールド図に Anchor（受信レートで色分け、マスターはオレンジの輪、動いたら赤の点線）、基準点、Tag（チーム色、直近3秒の軌跡、誤差の目安の円）を表示 |
| TAGS | Tag ごとのロボット名、X / Y [m]、推定誤差（±cm）、出力レート、状態（TRACKING / STALE / ACQUIRING） |
| ANCHORS | Anchor ごとの受信レート、`MASTER`・`NO SYNC`・`CFG`（設定バージョン不一致）・`MOVED`・`OFFLINE` |
| RECEIVERS | RPi ごとの報告レート、UDP の欠落率、NLOS の疑いがある受信の割合 |
| フッタ | 記録中のログ名、通信量、Anchor ペア数と動いたペア数、時刻 |

## API（ほかのツールから使う）
| | |
|---|---|
| `GET /api/state` | いまの状態（JSON）。Tag の位置・Anchor の状態など。自動審判などから取得できる |
| `GET /events` | 同じ内容を 5Hz で流す（Server-Sent Events） |
| `POST /api/reset_baseline` | Anchor 移動検知の基準を取り直す（Anchor を置き直したあとに使う） |
| `POST /api/reset_bias` | 基準点補正の値を消す（Anchor か基準点を置き直したあとに使う） |
| `GET /calibration` | 校正ページ（管理者画面）。下の「校正ページ」を見る |
| `GET /api/calib` | 校正の状態（Anchor 間の DS-TWR・アンテナ遅延と座標の解・基準点バイアス・静止点の結果・保存した測定点） |
| `GET /api/debug` | デバッグ用の内部状態（カウンタ・Anchor・ノード・EKF・リンク・設定・イベント） |
| `POST /api/calib/<操作>` | 校正ページの操作（`reset_samples` `apply_positions` `revert_positions` `antenna_current` `reference_correction` `reset_bias` `save_bias` `points` `static_start` `static_cancel` `static_clear`）。`Content-Type: application/json` が必要（別のサイトのページからの POST を断るため）。本体は `live_server.py` の `calib_action()` |
| `POST /api/field` | `{"w": 2.0, "h": 1.3}` ダッシュボードの図の大きさ [m] を変える。画面の FIELD の横の大きさ（`12 x 8 m`）を押しても変えられる。表示だけで測位には影響しない。サーバを起動し直すと設定の `field` に戻る |

## 校正ページ（管理者画面）
ダッシュボード右上の `CALIBRATION`（または `http://<サーバのIP>:8080/calibration`）。校正に関することを 1 か所にまとめた画面で、4 つのタブがある。
計算は `calibration.py`（HTTP なしでテストできる部分）、画面は `web/calibration.html`。認証はない（ダッシュボードの `/api/reset_bias` などと同じ。信頼できる LAN だけで使う）。

| タブ | できること |
|---|---|
| ANCHORS | **手順 1: アンテナ遅延**。Anchor 同士の DS-TWR とメジャーで測った距離との差から、Anchor ごとの遅延のずれ δ を出し、Tab5 に入れる新しい設定値（`set tx_ant` / `set rx_ant` / `save` のコマンド）を作る（`fieldtest/calib_antenna.py` と同じ計算）。今の設定値はサーバが知る手段がないので、欄に入れて `SAVE CURRENT` で覚えさせる。ペアごとの標本数が足りれば（既定 200 回）解く。`RESET SAMPLES` で数え直し。<br>**手順 2: Anchor 座標**（任意。遅延を直したあとで）。座標と遅延を一緒に解いた結果を表示し、`APPLY SOLVED POSITIONS` で使い始める。設定ファイルは書き換えず、`calibration.json` に保存して次の起動でも使う（`REVERT TO CONFIG FILE` で戻す）。使い始めると測位の状態と基準点バイアスは作り直し |
| REFERENCE | 基準点バイアス b_ij の一覧（ペアごとの値・標本数・使用中／学習中）、基準点補正の ON/OFF（比べるための一時的な切り替え）、`SAVE NOW`、`RESET BIAS` |
| STATIC POINTS | 既知の点に Tag を置いて精度を測る（`fieldtest/evaluate_points.py` のライブ版）。地図をクリックして点を指定 → `START`。最初の SETTLE 秒を捨て、次の DURATION 秒の出力を真の位置と比べて、偏り・ばらつき・RMS・p95・最大を出す。測定点は保存でき、結果は CSV に出せる。測定の開始と終わりにログのマーカー（点のラベルと `MOVE`）を入れ、結果は `<ログ名>.points.jsonl` にも追記するので、あとから `evaluate_points.py` でも評価できる |
| DEBUG | カウンタ・Anchor パケットの状態・受信ノード・Tag の EKF・Anchor 間リンク（設計上の距離との差 = リンク補正が引く量）・いま使っている設定・校正の操作のイベント |

校正の設定（今のアンテナ遅延・校正した Anchor 座標・測定点）は `--calib-file`（既定 `logs/calibration.json`）に保存する。
再生（`--replay`）では保存せず、`--calib-file` を指定したときだけ読み込む。

## 基準点補正の値の保存
基準点の RPi から学習したペアごとのバイアスを、`--bias-file`（既定 `logs/bias.json`）に 5 秒ごとに保存し、
起動時に読み込みます。基準点の RPi が止まっても、サーバを起動し直しても、学習した値で補正を続けます
（ヘッダの表示は `REF OFFLINE · BIAS n SAVED`）。保存したときの Anchor 座標・基準点の位置が設定と 1mm でも
違えば読み込みません。RPi 1台を「基準点 → Tag」と順番に使う手順は `../fieldtest/PROCEDURE.md` の E2。

## Anchor の移動検知
Anchor パケットから Anchor 同士の DS-TWR 距離を常に計算し、ペアごとに「起動後に最初の 200 回の中央値」を基準にします。
直近 200 回（約 10 秒）の中央値が基準から `calibration.move_alert_m`（既定 5cm）以上ずれ、
それが同じ Anchor を含む 2 ペア以上で起きたら、その Anchor を `MOVED` と表示します。

## テスト
```bash
python3 test_live.py ../simulator/out/raw.log    # 先に simulator/run_sim.py でログを作っておく
python3 test_bias.py ../simulator/out/raw.log    # 基準点補正の値の保存・読み込み・消去
python3 test_calib.py                            # 校正ページ（シミュレーションの試験日を流し込む。HTTP も確かめる）
```
シミュレータのログを流し込み、Anchor 6台・Tag 10台・基準点の状態、出力レート、移動検知（8cm ずらす → 警告、基準の取り直し → 解除）を確認します。

## ファイル
```
live_server.py    受信・計算・記録と HTTP サーバ
web/index.html    ダッシュボード（1ファイル、外部の読み込みなし）
web/calibration.html  校正ページ（同じ作り）
calibration.py    校正ページの計算と保存（DS-TWR からの遅延・座標、静止点の集計、calibration.json）
web/fonts/        Montserrat（SIL OFL）
test_live.py      テスト
```

## マーカー（実機試験の区切り）
フッターの MARK（ラベル付き）と MOVE で区切りを入れる。`POST /api/marker {"label": "P1"}` でも同じ。
ログと同じ時刻で `<ログ名>.markers.jsonl` に保存され、`fieldtest/evaluate_points.py` が区間分けに使う。手順は `fieldtest/PROCEDURE.md`。
