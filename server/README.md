# server — リアルタイム測位サーバ ＋ Web ダッシュボード

Tag・基準点（`rpi-tagd/` の uwb-tagd）から UDP で届く生データを受け取り、その場で位置を計算して、
ブラウザのダッシュボードに表示します。計算は `simulator/uwbsim/server.py`（シミュレータで検証済みのもの）をそのまま使います。

![ダッシュボード](docs/dashboard.png)

## PC で起動する（いつもの手順）
**初回だけ**（依存は numpy と PyYAML）:
```bash
pip install numpy pyyaml
./install-launcher.sh        # アプリメニューに「CoRE 測位」を入れる（任意。このユーザーだけ・root 不要）
```

**起動** — デスクトップアプリ（端末もブラウザも使わず、専用のウィンドウで開く）:
- アプリメニュー（Super キー →「CoRE」）の **CoRE 測位** をクリック。サーバが裏で起動して、ダッシュボードのウィンドウが開く。
  右クリックの「机の上の試験の設定で起動」は `fieldtest/desk_server.yaml` を使う
- または端末で `./desktop_app.py`（`-c 設定ファイル`、`-r ログ`（再生）、`-p`/`-u`（ポート）、`-- ` のあとは `live_server.py` にそのまま渡す）
- **止めるのはウィンドウを閉じる**（Ctrl+Q でも可）。アプリが起動したサーバだけ止まる。すでに同じポートで動いているサーバがあれば、
  それにつなぐだけで、閉じても止めない
- ウィンドウは WebKitGTK（Ubuntu なら `python3-gi` と `gir1.2-webkit2-4.1` が入っている）。ない・動かないときは、自動で
  Chrome / Chromium のアプリモード（アドレスバーなしのウィンドウ）で開く（`--browser` で最初からそれにもできる）
- キー操作: F5 / Ctrl+R 再読み込み、Alt+←/→ 戻る・進む（ダッシュボード ⇔ 校正ページ）、Ctrl+プラス/マイナス/0 拡大縮小、F11 全画面、
  Ctrl+Q 終了。CSV などの保存は「ダウンロード」フォルダに入り、ウィンドウのタイトルに保存先が出る
- 端末がないので、サーバの出力は `logs/desktop_server.log` に残る。起動できないときは、理由がダイアログに出る
- `./desktop_app.py --check` は、ウィンドウを出さずに「起動して答えるか」だけ確かめて終わる（試験用）

**端末で動かす（従来のやり方）**: `./start-server.sh`（`-c 設定ファイル`、`-r ログ`（再生）、`-n`（ブラウザを開かない）、`-p`/`-u`（ポート））。
起動時に、ダッシュボードの場所と、RPi に書くべきこの PC のアドレスを表示する。すでに同じポートで動いているときは、
二重に起動せず場所を教えるだけ。**止めるのは Ctrl+C（または端末を閉じる）**。
RPi に書くアドレスは、デスクトップアプリでは表示されない。`./start-server.sh` の表示か、端末で `ip -4 -br addr` で確かめる。

**RPi をつなぐ**: RPi の `/etc/uwb-tagd.conf` の `server_host` に、上で表示された PC のアドレス（`server_port = 47100`）を書く。
変えたら RPi で `sudo systemctl restart uwb-tagd`。RPi は起動すると自動で `uwb-tagd` を動かす（`../rpi-tagd/README.md`）ので、
**サーバを先に起動しておけば、RPi を起動するだけでデータが届く**（サーバが後でも、UDP なので届き始めた時点から使える）。

**動いているか**: ダッシュボードのヘッダが `ANCHORS n/n`・`TAGS n/n`、FIELD に Tag が出ていればよい。出ないときは:
| 症状 | 確認 |
|---|---|
| どれも 0（何も届かない） | RPi の `journalctl -u uwb-tagd -n 5` の `send_err` が 0 か。PC のアドレスが変わっていないか（Wi-Fi の DHCP で変わる。`./start-server.sh` の表示と `server_host` を比べる）。PC のファイアウォール（`sudo ufw status` が active なら `sudo ufw allow 47100/udp`） |
| 起動時に「…は別のものが使っています」 | 前のサーバが残っている。`ps aux \| grep live_server` で探して止める |
| ダッシュボードの図の大きさが実際と違う | 設定ファイルの `field`（既定は 12 x 8 m。机の上は 2 x 1 m。`-c ../fieldtest/desk_server.yaml`） |

**保存されるもの**（`logs/`。`.gitignore` 済み）: `raw_日時.log`（受け取った生データ。毎回新しく作る）、`bias.json`（基準点補正の値）、
`calibration.json`（校正ページの設定）。設定は起動のたびに読み直すので、設定ファイルを直したら起動し直す。

## 使い方（オプションの詳細）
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
| `POST /api/calib/autocal_run`・`autocal_apply`・`autocal_clear` | 自動校正（測量なし。校正ページの Anchor タブ）。計算 → 提案 → 使い始める。`docs/UPPER_LAYER.md` |
| `GET /ws`・`GET /api/robots`・UDP（`--pub-udp`） | **外部ツール向けの配信**（全ロボットの位置・品質。形式は `docs/API.md`）。`/api/state` は画面用の内部向け |
| `POST /api/reset_baseline` | Anchor 移動検知の基準を取り直す（Anchor を置き直したあとに使う） |
| `POST /api/reset_bias` | 基準点補正の値を消す（Anchor か基準点を置き直したあとに使う） |
| `GET /calibration` | 校正ページ（管理者画面）。下の「校正ページ」を見る |
| `GET /api/calib` | 校正の状態（Anchor 間の DS-TWR・アンテナ遅延と座標の解・基準点バイアス・静止点の結果・保存した測定点） |
| `GET /api/debug` | デバッグ用の内部状態（カウンタ・Anchor・ノード・EKF・リンク・設定・イベント） |
| `POST /api/calib/<操作>` | 校正ページの操作（`reset_samples` `apply_positions` `set_positions` `revert_positions` `antenna_current` `reference_correction` `reset_bias` `save_bias` `points` `static_start` `static_cancel` `static_clear`）。`Content-Type: application/json` が必要（別のサイトのページからの POST を断るため）。本体は `live_server.py` の `calib_action()` |
| `POST /api/field` | `{"w": 2.0, "h": 1.3}` ダッシュボードの図の大きさ [m] を変える。画面の FIELD の横の大きさ（`12 x 8 m`）を押しても変えられる。表示だけで測位には影響しない。サーバを起動し直すと設定の `field` に戻る |

## 校正ページ（管理者画面）
ダッシュボード右上の `CALIBRATION`（または `http://<サーバのIP>:8080/calibration`）。校正に関することを 1 か所にまとめた画面で、4 つのタブがある。
計算は `calibration.py`（HTTP なしでテストできる部分）、画面は `web/calibration.html`。画面の文字は日本語（ダッシュボードは英語）。認証はない（ダッシュボードの `/api/reset_bias` などと同じ。信頼できる LAN だけで使う）。

| タブ | できること |
|---|---|
| Anchor | **Anchor の位置を指定**（ページの先頭）。地図の Anchor をドラッグするか、表に X・Y・Z [m] を入れて「位置を適用」。ドラッグは 1 cm 刻み、適用するまでは測位に使わない（点線が今の位置）。ほかの Anchor と 5 cm 未満に近い置き方は断る。使い始めるときは「解の座標」と同じく、測位の状態と基準点バイアスを作り直し、`calibration.json` に保存（「設定ファイルの座標に戻す」で戻す）。<br>**手順 1: アンテナ遅延**。Anchor 同士の DS-TWR とメジャーで測った距離との差から、Anchor ごとの遅延のずれ δ を出し、Tab5 に入れる新しい設定値（`set tx_ant` / `set rx_ant` / `save` のコマンド）を作る（`fieldtest/calib_antenna.py` と同じ計算）。今の設定値はサーバが知る手段がないので、欄に入れて 「今の値を保存」で覚えさせる。ペアごとの標本数が足りれば（既定 200 回）解く。「標本を捨てる」で数え直し。<br>**手順 2: Anchor 座標**（任意。遅延を直したあとで）。座標と遅延を一緒に解いた結果を表示し、「解の座標を使い始める」で使い始める。設定ファイルは書き換えず、`calibration.json` に保存して次の起動でも使う（「設定ファイルの座標に戻す」で戻す）。使い始めると測位の状態と基準点バイアスは作り直し |
| 基準点 | **基準点の位置の変更・追加・削除**（複数置ける。ID は基準点ノードの node_id、1〜255、最大 8 個）。基準点ごとにバイアスを学習し、標本数で重みを付けて合わせて（1 つの上限 200）Tag の補正に使う。位置を変えた基準点の学習済みの値だけ消え、測位は止まらない。変更は設定ファイルを書き換えず `calibration.json` に保存（「設定ファイルの基準点に戻す」で戻す）。バイアス b_ij の一覧（合わせた値・基準点ごとの値・**食い違い** = 使える基準点どうしの最大差。大きければ位置の測り間違いか NLOS）、基準点補正の ON/OFF（比べるための一時的な切り替え）、「今すぐ保存」、バイアスを消す（基準点ごと／すべて） |
| 静止点 | 既知の点に Tag を置いて精度を測る（`fieldtest/evaluate_points.py` のライブ版）。地図をクリックして点を指定 →「開始」。最初の待ち時間を捨て、次の測定時間の出力を真の位置と比べて、偏り・ばらつき・RMS・p95・最大を出す。測定点は保存でき、結果は CSV に出せる。測定の開始と終わりにログのマーカー（点のラベルと `MOVE`）を入れ、結果は `<ログ名>.points.jsonl` にも追記するので、あとから `evaluate_points.py` でも評価できる |
| デバッグ | カウンタ・Anchor パケットの状態・受信ノード・Tag の EKF・Anchor 間リンク（設計上の距離との差 = リンク補正が引く量）・いま使っている設定・校正の操作のイベント |

校正の設定（今のアンテナ遅延・校正した Anchor 座標・測定点）は `--calib-file`（既定 `logs/calibration.json`）に保存する。
再生（`--replay`）では保存せず、`--calib-file` を指定したときだけ読み込む。

## 基準点補正の値の保存
基準点の RPi から学習したペアごとのバイアスを、`--bias-file`（既定 `logs/bias.json`）に 5 秒ごとに保存し、
起動時に読み込みます。基準点が複数なら基準点ごとに保存し、位置が今の設定と違う基準点の分だけ読み込みません。基準点の RPi が止まっても、サーバを起動し直しても、学習した値で補正を続けます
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
python3 test_refs.py ../simulator/out/raw.log    # 複数の基準点（学習・合成・位置の変更・保存）
```
シミュレータのログを流し込み、Anchor 6台・Tag 10台・基準点の状態、出力レート、移動検知（8cm ずらす → 警告、基準の取り直し → 解除）を確認します。

## ファイル
```
live_server.py    受信・計算・記録と HTTP サーバ
desktop_app.py    デスクトップアプリ（サーバを裏で起動し、専用ウィンドウでダッシュボードを開く）
web/index.html    ダッシュボード（1ファイル、外部の読み込みなし）
web/calibration.html  校正ページ（同じ作り）
calibration.py    校正ページの計算と保存（DS-TWR からの遅延・座標、静止点の集計、calibration.json）
web/fonts/        Montserrat（SIL OFL）
test_live.py      テスト
test_desktop.sh   デスクトップアプリの試験（画面があれば実ウィンドウも）
```

## マーカー（実機試験の区切り）
フッターの MARK（ラベル付き）と MOVE で区切りを入れる。`POST /api/marker {"label": "P1"}` でも同じ。
ログと同じ時刻で `<ログ名>.markers.jsonl` に保存され、`fieldtest/evaluate_points.py` が区間分けに使う。手順は `fieldtest/PROCEDURE.md`。
