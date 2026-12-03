# server — リアルタイム測位サーバ ＋ Web ダッシュボード

Tag・基準点（`rpi-tagd/` の uwb-tagd）から UDP で届く生データを受け取り、その場で位置を計算して、
ブラウザのダッシュボードに表示します。計算は `simulator/uwbsim/server.py`（シミュレータで検証済みのもの）をそのまま使います。

![ダッシュボード](docs/dashboard.png)

## PC で起動する（いつもの手順）
**初回だけ**（依存は numpy と PyYAML）:
```bash
pip install numpy pyyaml
./install-launcher.sh        # アプリメニューに「CoRE 測位（設定ページ版）」を入れる（任意。このユーザーだけ・root 不要）。Aggregator の「CoRE 測位」とは別の項目。フォルダを移したあとは、メニューの項目が壊れる（`./install-launcher.sh --check` で見つかる）ので、もう一度実行する。アイコンは `web/app-icon.png`（CoRE のリング＋位置のバッジ。`python3 make_icon.py` で作り直せる）
```

**起動** — デスクトップアプリ（端末もブラウザも使わず、専用のウィンドウで開く）:
- アプリメニュー（Super キー →「CoRE」）の **CoRE 測位** をクリック。サーバが裏で起動して、ダッシュボードのウィンドウが開く。
  右クリックの「机の上の試験の設定で起動」は `fieldtest/desk_server.yaml` を使う
- または端末で `./desktop_app.py`（`-c 設定ファイル`、`-r ログ`（再生）、`-p`/`-u`（ポート）、`-- ` のあとは `live_server.py` にそのまま渡す）
- **止めるのはウィンドウを閉じる**（Ctrl+Q でも可）。アプリが起動したサーバだけ止まる。すでに同じポートで動いているサーバがあれば、
  それにつなぐだけで、閉じても止めない
- ウィンドウは WebKitGTK（Ubuntu なら `python3-gi` と `gir1.2-webkit2-4.1` が入っている）。ない・動かないときは、自動で
  Chrome / Chromium のアプリモード（アドレスバーなしのウィンドウ）で開く（`--browser` で最初からそれにもできる）
- キー操作: F5 / Ctrl+R 再読み込み、Alt+←/→ 戻る・進む（ダッシュボード ⇔ 設定ページ）、Ctrl+プラス/マイナス/0 拡大縮小、F11 全画面、
  Ctrl+Q 終了。CSV などの保存は「ダウンロード」フォルダに入り、ウィンドウのタイトルに保存先が出る
- 端末がないので、サーバの出力は `logs/desktop_server.log` に残る。起動できないときは、理由がダイアログに出る
- **審判システムへの橋渡しも一緒に起動する**（`--aref-mqtt HOST[:PORT]`。下の「審判システムへ位置を送る」）: サーバへ `--pub-udp 127.0.0.1:47101` を渡し、`aref_bridge.py` を別のプロセスで起動して、ウィンドウを閉じると一緒に止める。
  メニューの項目に入れるには `./install-launcher.sh --aref-mqtt localhost:21883`（付けずに入れ直すと橋渡しなしに戻る）。橋渡しの出力は `logs/desktop_bridge.log`。
  橋渡しが起動できない・審判システムのブローカーにつながらない・使用中のポートがあるときは、測位は止めず、理由を警告のダイアログで知らせる
- **会場シミュレータとの連携**（隣のフォルダ `CoRE-Venue-Sim`）: 設定ページの Anchor の画面の「会場シミュレータを開く」（ダッシュボードの **VENUE SIM**）で、いまの設定が読み込まれた状態で起動する。
  3D で置き方を考えて「案としてサーバに送る」と、設定ページの Anchor の画面に案が出る。**案は測位に使われない**。「Anchor を編集欄に読み込む」→ 差を確かめて「適用」を押したとき、はじめて変わる。
  フォルダが別の場所なら、サーバを起動する前に環境変数 `CORE_VENUE_SIM` で指定する。形は `../docs/VENUE_LINK.md`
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
| 起動時に `ERROR: UDP port … is used by something else`（TCP のこともある） | 前のサーバが残っている。`ps aux \| grep live_server` で探して止める |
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
python3 live_server.py --league core-1     # 起動時のリーグ（CoRE-1 / CoRE-2。ダッシュボードのボタンでも切り替えられる）
```
- 受け取った生データは `logs/raw_YYYYmmdd_HHMMSS.log` に自動で保存します（`--log-dir ""` で保存しない）。
  `simulator/run_sim.py --replay` / `--calibrate` でそのまま使えます。
- 設定（Anchor 座標・Tag の高さとロボット名・基準点）は `simulator/config/server.yaml` と同じ形式です。
  ロボット名に `RED` / `BLUE`（または 赤 / 青）を含めると、チームの色で表示します。
- 依存は numpy と PyYAML だけ（Web サーバは Python 標準ライブラリ）。外部への通信はしません。

## ダッシュボード（見るだけ。設定・校正は `SETUP` から設定ページへ）
いま何が起きているかを見る画面。主役はフィールド図と Tag。細かい受信状況・通信量・補助の操作は畳んである（2026-12-02 に整理）。
| 場所 | 内容 |
|---|---|
| ヘッダ | CoRE のロゴ、再生／ライブの表示、**リーグの切り替え（CORE-2 / CORE-1）**、**`SETUP` ボタン**（設定ページへ）、**全体の状態を 1 つのピル**。正常は `ALL OK`、問題があると `WARNING · A5 offline` や `ERROR · T2 silent for 9 s`（黄・赤。残りの件数は `+n`）。ピルを押すと、問題の一覧と、`ANCHORS`・`TAGS`・`RECEIVERS`・`REFERENCE`・`RECORDING` の状態が開く。ヘッダ下のラインも同じ判定の色で光る |
| FIELD | フィールド図に Anchor（受信レートで色分け、マスターはオレンジの輪、動いたら赤の点線）、基準点、Tag（チーム色、直近3秒の軌跡、誤差の目安の円）を表示。`3D` で 3D 表示。大きさ（`CoRE-2 12 x 8 m`）は表示だけ（変えるのは設定ページ） |
| TAGS | Tag ごとのロボット名、X / Y [m]、推定誤差（±cm）、出力レート、状態（TRACKING / STALE / ACQUIRING） |
| SYSTEM | Anchor と RPi（受信ノード）の状態。正常なときは 1 行（`ANCHORS 6/6 · RECEIVERS 11/11 · REF ONLINE …`）に畳まれ、問題があると自動で開いて、問題の項目が先頭に来る。Anchor は設定した台数すべてを数え、聞こえない Anchor は `OFFLINE`（問題）。`MASTER`・`NO SYNC`・`CFG`（設定バージョン不一致）・`MOVED` も出る。受信ノードが 1 秒より長く黙ると `ERROR` |
| DETAILS | 記録中のログ名、通信量、Anchor ペア数と動いたペア数、TDOA / REJECT のレート、時刻 |
| TOOLS | 実機試験の区切り（`MARK`）と、基準の取り直し（`MOVE`） |

## リーグ（CoRE-1 / CoRE-2）の切り替え
ヘッダの `CORE-2` / `CORE-1` のボタンで切り替えます（確認のあとに `POST /api/league {"league": "core-1"}`。`Content-Type: application/json` が必要）。
切り替わるもの: フィールドの形（大きさ・ゾーン・構造物）、Anchor と基準点の座標、Tag の一覧、校正した Anchor 座標・基準点バイアスの保存先。
測位の状態は作り直します（Anchor の座標が変わるので、学習した値は使えません）。受信は止めません。

| | CoRE-2（既定） | CoRE-1 |
|---|---|---|
| フィールド | 12 × 8 m（`simulator/config/field.yaml`） | 27.6 × 18.4 m（`field_core1.yaml`。戦闘エリア 24 × 15 m） |
| Anchor | 四隅＋長辺の中央（`server.yaml`） | 四隅＋長辺の中央（`leagues.yaml`。27.9 × 18.6 m の外側） |
| Tag | 10 台（赤 5・青 5） | 14 台（赤 7・青 7。同盟 1 つで最大 7 台） |
| 3D 表示 | CAD の部品（`web/field3d.json`） | CAD の部品（`web/field3d_core1.json`） |
| 校正・バイアスのファイル | `calibration.json` / `bias.json` | `calibration.core-1.json` / `bias.core-1.json` |

- 起動時のリーグは `--league`、なければ `server.yaml` の `league:`、なければ `simulator/config/leagues.yaml` の `default`（`core-2`）です。
  ダッシュボードで切り替えた分は、サーバを起動し直すと起動時のリーグに戻ります。
- リーグごとの違い（Anchor・基準点・Tag）は `leagues.yaml` の `override` に書きます（`server.yaml` の同じキーを置き換えます）。
- CoRE-1 のフィールドの形は、実行委員会の CAD（`CoRE-1-2027-field.STEP`、ルールブック V27.1.2）から読んだ値です。CAD の全体は 27.6 × 18.4 m で、
  ルールブック本文の 18.3 m より 0.1 m 大きいため、CAD の値を使っています。CAD になかったスタートゾーン（3m × 4m）の位置だけは、補給ゾーンとの位置関係からの仮定です。
  動かせるもの（ブロック・RP コンテナなど）と、高さが低い（0.35m 未満）ものは入れていません（`field_core1.yaml` の冒頭）。
- CAD を取り替えたときは、`python3 simulator/tools/step_boxes.py CoRE-1-2027-field.STEP --league core-1 --out server/web/field3d_core1.json` で 3D の部品を作り直し、
  `python3 simulator/test_step_boxes.py` が `field_core1.yaml` とのずれを教えます（CAD は約 278MB、数秒で変換できます）。
- CoRE-1 の `antenna_z`（Tag のアンテナ高さ）は仮の値です。実際の取り付け高さを巻尺で測って `leagues.yaml` に入れます。

## API（ほかのツールから使う）
| | |
|---|---|
| `GET /api/state` | いまの状態（JSON）。Tag の位置・Anchor の状態など。自動審判などから取得できる |
| `GET /events` | 同じ内容を 5Hz で流す（Server-Sent Events） |
| `POST /api/calib/autocal_run`・`autocal_apply`・`autocal_clear` | 自動校正（測量なし。校正ページの Anchor タブ）。計算 → 提案 → 使い始める。`docs/UPPER_LAYER.md` |
| `GET /ws`・`GET /api/robots`・UDP（`--pub-udp`） | **外部ツール向けの配信**（全ロボットの位置・品質。形式は `docs/API.md`）。`/api/state` は画面用の内部向け |
| `POST /api/reset_baseline` | Anchor 移動検知の基準を取り直す（Anchor を置き直したあとに使う） |
| `POST /api/reset_bias` | 基準点補正の値を消す（Anchor か基準点を置き直したあとに使う） |
| `GET /setup`（`/calibration` も同じ） | 設定ページ（管理者画面。設定・校正）。下の「設定ページ」を見る |
| `GET /api/calib` | 校正の状態（Anchor 間の DS-TWR・アンテナ遅延と座標の解・基準点バイアス・静止点の結果・保存した測定点） |
| `GET /api/tags` | Tag・基準点ノードの台帳（取得元の IP・ポート・初めて見た時刻・報告の数と Hz・UDP 損失・NLOS・高さと、その高さの出どころ `config` / `entered` / `none`・状態）。設定にない Tag は `registered: false`・`status: UNREGISTERED` で出る。`/api/state` の `nodes[].ip` にも取得元が出る。配信 API（`/api/robots` など）には IP は出さない |
| `GET /api/debug` | デバッグ用の内部状態（カウンタ・Anchor・ノード・EKF・リンク・設定・イベント） |
| `POST /api/calib/<操作>` | 校正ページの操作（`reset_samples` `apply_positions` `set_positions` `revert_positions` `antenna_current` `reference_correction` `reset_bias` `save_bias` `points` `tags` `tags_revert` `static_start` `static_cancel` `static_clear`）。`Content-Type: application/json` が必要（別のサイトのページからの POST を断るため）。本体は `live_server.py` の `calib_action()` |
| `POST /api/dummy` | `{"on": true}` ダミー（動くロボットの偽の位置）を入れる・切る。**何も接続されていないとき（報告が 3 秒ない）だけ**入れられる（本物が来ているときは 409。ダミーの途中で本物が来たら自動で切れる）。`mode` は `DUMMY` になり、配信にも出る。ダッシュボードのフッタの `DUMMY` ボタン。`docs/API.md` |
| `POST /api/field` | `{"w": 2.0, "h": 1.3}` ダッシュボードの図の大きさ [m] を変える。画面から変えるのは設定ページの「フィールドと測位」（保存されて次の起動でも使う。`POST /api/calib/field`）。表示だけで測位には影響しない。サーバを起動し直すと設定の `field` に戻る |

## 設定ページで変えられるもの（Anchor の台数など。`/setup`、`/calibration` も同じページ）
設定ファイル（`simulator/config/server.yaml`・`leagues.yaml`）を書き換えずに、画面から変えて `calibration.json`（リーグごと）に保存し、次の起動でも使う。
API の形は `../docs/SETUP_API.md`（内部向け。予告なく変えてよい）。「戻す」で設定ファイルの値に戻る。

| 何を | 操作（`POST /api/calib/…`） | 反映 |
|---|---|---|
| **Anchor の台数・ID・座標・高さ** | `set_anchors`（組をまるごと置き換える。3〜12 台、ID は 0〜11、どの 2 台も 5 cm 以上、z は 0〜10 m）、`revert_positions` | 測位をやり直す。基準点バイアスは消す（座標が変わるので学習し直し） |
| 測位の設定（出力の周期・なめらかさ・雑音・外れ値・加速度・補正） | `set_solver`（一部だけでよい。範囲・型は `setup.solver` が返す）、`revert_solver` | 測位をやり直す。**学習した基準点バイアスは残す**（リンク補正を変えたときだけ、学習した条件が変わるので消える） |
| フィールドの大きさ | `field`、`revert_field` | 図の大きさだけ（測位には使わない） |
| 基準点・Tag | `references`、`tags`（以前からある） | 以前のとおり |

- **Tag・基準点の取得元 IP の予定**（2026-12-02）: 設定ページの Tag の表の「予定の IP」に、RPi の IP を報告が来る前に登録して保存しておける（`calibration.json`、リーグごと。「Tag を追加」でも入れられる）。
  報告が来ると、実際の取得元と照らして「一致」「予定と違う」を出し、違う IP から来たときはデバッグのイベントとライブ画面の WARNING にも出る。測位には使わない（違う IP の報告も、そのまま使う）。
  RPi をつないだあとは「いまの取得元をすべて予定にする」（`POST /api/calib/adopt_ips`）でまとめて保存できる。基準点ノードも同じ。試験: `python3 test_ip_presets.py ../simulator/out/raw.log`
- **Tag を使う／使わない**: 設定ページの Tag の表の「使う」のチェックで、登録（高さ・IP の予定）は残したまま、その Tag を測位・ダッシュボード・配信から外せる（状態は「使わない」）。台数を増やしておいて、その日使う分だけ選ぶ使い方。
  **IP フィルタ**（表の上のスイッチ。既定は OFF）: ON にすると、IP の予定を登録した Tag のうち、その IP から来た報告だけを追跡する（予定のない Tag・違う IP の報告は使わず、台帳に残して「IP で除外」と出す。基準点は対象外）。
  RPi の取り違え・別の機器の紛れ込みを防ぐ。予定を入れていない Tag は位置が出なくなるので注意。試験: `python3 test_tag_enable.py ../simulator/out/raw.log`
- **ダミー**（動くロボットの偽の位置）: Aggregator にあったものを、2026-12-02 にこちらへ移した。ダッシュボードのフッタの `DUMMY`。試験: `python3 test_dummy.py ../simulator/out/raw.log`
- Anchor の台数を減らしても、減らした Anchor の電波は届き続ける（電源を切らなければ）。サーバは設定にない Anchor を測位にも、ダッシュボードの Anchor・ペアにも使わない
- ダッシュボードの `ANCHORS n/N` の N は、設定の Anchor の台数。配信の `min_anchors`（degraded の判定）は、台数より多く指定されていても台数でおさえる（4 台で `min_anchors` が 5 でも、4 台とも届いていれば `ok`）
- 試験: `python3 test_setup.py ../simulator/out/raw.log`（6 台 → 4 台 → 6 台、保存・リーグごとのファイル、おかしな指定、4 台での精度 RMS 5.8 cm、測位の設定、HTTP）

## 設定ページ（管理者画面。校正もここ）
ダッシュボード右上の `SETUP`（または `http://<サーバのIP>:8080/setup`。`/calibration` も同じページ）。設定と校正に関することを 1 か所にまとめた画面で、左のサイドバーで節を切り替える（`#anchors` などで直接開ける）。
- **セットアップ**: 概要（いまの設定のカードと、確認が必要なこと）／ Anchor（台数・ID・座標・高さ）／ 基準点 ／ Tag ／ フィールドと測位
- **校正**: アンテナ遅延（DS-TWR からの遅延と座標の解）／ 自動校正（測量なし）／ 精度の確認（静止点）
- **診断**: デバッグ

計算は `calibration.py`（HTTP なしでテストできる部分）、画面は `web/calibration.html`。画面の文字は日本語（ダッシュボードは英語）。認証はない（ダッシュボードの `/api/reset_bias` などと同じ。信頼できる LAN だけで使う）。
下の表は、以前の 5 つのタブごとの説明（Anchor タブの中身は、いまは「Anchor」「アンテナ遅延」「自動校正」の 3 つの節に分かれている）。

| 以前のタブ | できること |
|---|---|
| Anchor | **Anchor の位置を指定**（ページの先頭）。地図の Anchor をドラッグするか、表に X・Y・Z [m] を入れて「位置を適用」。ドラッグは 1 cm 刻み、適用するまでは測位に使わない（点線が今の位置）。ほかの Anchor と 5 cm 未満に近い置き方は断る。使い始めるときは「解の座標」と同じく、測位の状態と基準点バイアスを作り直し、`calibration.json` に保存（「設定ファイルの座標に戻す」で戻す）。<br>**手順 1: アンテナ遅延**。Anchor 同士の DS-TWR とメジャーで測った距離との差から、Anchor ごとの遅延のずれ δ を出し、Tab5 に入れる新しい設定値（`set tx_ant` / `set rx_ant` / `save` のコマンド）を作る（`fieldtest/calib_antenna.py` と同じ計算）。今の設定値はサーバが知る手段がないので、欄に入れて 「今の値を保存」で覚えさせる。ペアごとの標本数が足りれば（既定 200 回）解く。「標本を捨てる」で数え直し。<br>**手順 2: Anchor 座標**（任意。遅延を直したあとで）。座標と遅延を一緒に解いた結果を表示し、「解の座標を使い始める」で使い始める。設定ファイルは書き換えず、`calibration.json` に保存して次の起動でも使う（「設定ファイルの座標に戻す」で戻す）。使い始めると測位の状態と基準点バイアスは作り直し |
| 基準点 | **基準点の位置の変更・追加・削除**（複数置ける。ID は基準点ノードの node_id、1〜255、最大 8 個）。基準点ごとにバイアスを学習し、標本数で重みを付けて合わせて（1 つの上限 200）Tag の補正に使う。位置を変えた基準点の学習済みの値だけ消え、測位は止まらない。変更は設定ファイルを書き換えず `calibration.json` に保存（「設定ファイルの基準点に戻す」で戻す）。バイアス b_ij の一覧（合わせた値・基準点ごとの値・**食い違い** = 使える基準点どうしの最大差。大きければ位置の測り間違いか NLOS）、基準点補正の ON/OFF（比べるための一時的な切り替え）、「今すぐ保存」、バイアスを消す（基準点ごと／すべて） |
| Tag | **Tag の取得元と高さ**。Tag（RPi）の報告を受けるたびに、UDP の送り元の IP・ポート、初めて見た時刻、最後の報告、報告 Hz、UDP 損失、NLOS の割合を台帳に集める（同じ id が 2 つの IP から同時に来ていたら「重複」）。**高さ**（床からアンテナまで [m]、0〜3）とロボット名を表に入れて「適用」。設定ファイルにない Tag は「未登録」で出て（高さが分からないので位置は出さない）、高さを入れて「登録」するとその場で測位が始まる（報告のまだない Tag を先に登録する欄もある）。高さを変えた Tag は推定をやり直す（同じ高さなら何もしない）。入力は `calibration.json` の `tags` に保存してリーグごとに使い、「戻す」で設定ファイルの値（設定になかった Tag は登録を消す）に戻る。下に基準点ノードの取得元。台帳（取得元）はメモリ上だけで、サーバを起動し直すと報告が来るまで空になる |
| 静止点 | 既知の点に Tag を置いて精度を測る（`fieldtest/evaluate_points.py` のライブ版）。地図をクリックして点を指定 →「開始」。最初の待ち時間を捨て、次の測定時間の出力を真の位置と比べて、偏り・ばらつき・RMS・p95・最大を出す。測定点は保存でき、結果は CSV に出せる。測定の開始と終わりにログのマーカー（点のラベルと `MOVE`）を入れ、結果は `<ログ名>.points.jsonl` にも追記するので、あとから `evaluate_points.py` でも評価できる |
| デバッグ | カウンタ・Anchor パケットの状態・受信ノード・Tag の EKF・Anchor 間リンク（設計上の距離との差 = リンク補正が引く量）・いま使っている設定・校正の操作のイベント |

校正の設定（今のアンテナ遅延・校正した Anchor 座標・測定点・Tag の高さ）は `--calib-file`（既定 `logs/calibration.json`）に保存する。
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

## 審判システムへ位置を送る（操縦者画面に出す）
`aref_bridge.py` は、配信の UDP（`--pub-udp`）を受けて、審判システムの MQTT（`position/raw`）へ**一方的に送る**だけの別プロセス。
測位サーバとは独立していて、審判システムが止まっていても測位は変わらない。使い方・送る内容・決まりごとは `docs/API.md` の「審判システムへの橋渡し」。
```bash
python3 server/live_server.py --pub-udp 127.0.0.1:47101
python3 server/aref_bridge.py --udp 47101 --mqtt <審判 PC の IP> --live-only
```
- 送り先は、操縦者画面が読む `position/red`・`position/blue`・`position/all`（retain 付き）。**審判システムには何も足さなくてよい**（`--publish raw` なら `position/raw` へ）。
- **審判システムで出撃したロボットの位置だけ**を送る（審判システムの `game/playerView` を読むだけ。審判システムは変えない）。
  Tag のロボット名（校正ページの Tag タブ）を、出撃登録のチームコード（例 `TKG`。CoRE-1 で同じチームが複数台なら `TKG/Attacker`）に合わせておく。
  出撃の情報が来ないあいだは何も送らない
- **セッティング開始から試合終了まで**送る（審判システムの `game/playerView` の `gamePhase` を読む。同じ購読で、審判システムへは何も返さない）:
  `Setting`・`Ready`・`Running`（一時停止中も）で送り、`Standby`（セッティングの前）・`Finished`（試合終了）・状態がわからないときは送らない。
  `Finished` になったら、出していた `position/red|blue|all` を 1 回だけ空にして止まる（retain された最後の位置が残らない）。次のラウンドの `Setting` でまた送る。
  状態の変化はログ（`game phase: Setting (sending positions)`）に出る。リハーサルで状態を見ずに送るときは、橋渡しを直接起動して `--phases any`
- **ブローカーのポートに注意**: 既定は `localhost:1883` だが、審判システムのブローカーは `.env` の `MQTT_REF_PORT` で決まる（この PC は 21883。1883 は別の mosquitto が使っている）。
  違うブローカーへ出しても、エラーは出ない（操縦者画面が読むブローカーには何も届かない）。`logs/desktop_bridge.log`（または橋渡しの標準エラー）の `sortie: Red1=…` が出ていれば、審判システムのブローカーを読めている
- **デスクトップアプリで起動するとき**: `desktop_app.py --aref-mqtt localhost:21883`（サーバへの `--pub-udp` も橋渡しの起動もアプリがやる。ダッシュボードの DUMMY ボタンの偽の位置まで送るリハーサルは `--aref-dummy` を足す。付けなければ LIVE の位置だけ）。
  `start-server.sh` で起動しているときは、サーバへ `-- --pub-udp 127.0.0.1:47101` を渡して、橋渡しは別に起動する
- 実機なしの全体の試験: `./scripts/run_system.py demo --aref-mqtt <ブローカー>`（サーバと橋渡しを一緒に起動する。疑似の Tag は `RED 1` などの名前なので、枠の名前で対応づける。全部送るなら `--aref-all`）
- 動くロボットの偽の位置（本番では使わない）: 橋渡しの `--dummy`、またはダッシュボードの DUMMY ボタン（`--live-only` の橋渡しはダミーを送らない。
  DUMMY ボタンの偽の位置を審判システムの操縦者画面まで通して試すときは、`--live-only` の代わりに `--with-dummy`。Tag の名前がチームコードでも、ダミーは出撃の枠に対応づく）

## テスト
```bash
python3 test_live.py ../simulator/out/raw.log    # 先に simulator/run_sim.py でログを作っておく
python3 test_bias.py ../simulator/out/raw.log    # 基準点補正の値の保存・読み込み・消去
python3 test_calib.py                            # 校正ページ（シミュレーションの試験日を流し込む。HTTP も確かめる）
python3 test_refs.py ../simulator/out/raw.log    # 複数の基準点（学習・合成・位置の変更・保存）
python3 test_tags.py ../simulator/out/raw.log    # Tag の台帳（取得元の IP・衝突）・高さの入力（未登録 → 登録・変更・保存・戻す・リーグごと）・本物の UDP ソケット
python3 test_league.py ../simulator/out/raw.log  # リーグ（CoRE-1 / CoRE-2）の切り替え・リーグごとの校正ファイル・ロゴ・3D の部品
```
シミュレータのログを流し込み、Anchor 6台・Tag 10台・基準点の状態、出力レート、移動検知（8cm ずらす → 警告、基準の取り直し → 解除）を確認します。

### システム全体の試験（`test_system.py`）
```bash
python3 test_system.py ../simulator/out/raw.log    # 約 20 秒。電波だけをシミュレータにして、本物の uwb-tagd × 11 とサーバをつなぐ
```
シミュレータのログをノードごとの受信フレームに分解し、ログの時刻どおり（2 倍速）に 11 個の `uwb-tagd`（`radio = fake`）へ流す。`uwb-tagd` が UDP の報告を組み立ててサーバへ送る。
確かめること: ダッシュボードの状態（Anchor 6・マスター 1・Tag 10 の追跡・受信ノード 11・基準点）、配信 API、`uwb-tagd` を通しても**受信記録が 1 件も欠けない**こと、
サーバが保存したログを測位し直した誤差が、元のログを直接処理した結果と同じこと（2026-12-02: RMS 4.3 cm どうし）。
同じ部品を `../scripts/run_system.py demo` が 1 本の起動口で動かす（デモ。`../docs/OPERATION.md`）。
**倍速は 2 まで**: Anchor パケットの通し番号（seq）は 8bit で、ログの時間で 12.8 秒ごとに一周する。サーバは「5 秒以内に同じ番号」を重複とみなすので、3 倍速以上だと正しいパケットが重複と判定される（実機の実時間では起きない）。

### 負荷試験（`bench.py`）
```bash
python3 bench.py                    # direct（Live.feed に最高速で）と udp（別プロセスから 1・3・5 倍速で）を測って表にする
python3 bench.py --mode udp --speeds 1,3,6,10
python3 bench.py --profile          # cProfile で重い関数を表示
python3 bench.py --dump a.npz       # 位置の出力を保存（計算を変えていないことの確認）
python3 bench.py --check a.npz      # 保存した出力と 1e-9 m 以内で一致するか
```
本番相当（Anchor 6・Tag 10・基準点 1 → 11 ノード × 20 Hz、60 秒、13079 パケット）。direct はダッシュボード 1 人（snapshot 5 Hz）と配信 API 1 人（20 Hz）ぶんも含む。
遅れは、カーネルが UDP を受け取った時刻 → `Live.feed()` が終わった時刻（受信の待ち行列も入る）。合格の目安: 3 倍速以上、遅れの p99 が 50 ms 以下、取りこぼし 0。

結果（2026-12-02）。PC: Intel Core Ultra 7 265K ×20 / Linux 7.0.0-44 / Python 3.12.3 / numpy 1.26.4
| | 結果 |
|---|---|
| direct | **12.2 倍速**（60 秒を 4.9 秒）。1 報告あたり 平均 0.36 ms・p99 1.0 ms。snapshot 0.39 ms、実時間での CPU は 1 コアの約 8 % |
| udp 1 倍速 | 取りこぼし 0、遅れ p50 0.6 ms / p99 2.0 ms、CPU 12 % |
| udp 3 倍速 | 取りこぼし 0、遅れ p50 1.3 ms / p99 3.0 ms、CPU 28 % |
| udp 5 倍速 | 取りこぼし 0、遅れ p50 2.1 ms / p99 4.0 ms、CPU 47 % |
| udp 10 倍速 | 取りこぼし 0、遅れ p50 1.9 ms / p99 3.7 ms、CPU 66 % |

仕様書（T02）の合格（3 倍速以上、p99 50 ms 以下）を大きく超えているので、**高速化はしていない**（測位のコードは変えていない）。
遅いノート PC では、倍速の余裕が小さくなる。`bench.py` はその PC で測り直せる（`test_all.sh` にも短い版が入っている）。

## ファイル
```
live_server.py    受信・計算・記録と HTTP サーバ
desktop_app.py    デスクトップアプリ（サーバを裏で起動し、専用ウィンドウでダッシュボードを開く）
web/index.html    ダッシュボード（1ファイル、外部の読み込みなし）
web/core-logo.png CoRE のロゴ（公式サイトの横長ロゴ。ヘッダーとブラウザのタブのアイコン）
web/calibration.html  校正ページ（同じ作り）
calibration.py    校正ページの計算と保存（DS-TWR からの遅延・座標、静止点の集計、Tag の高さの検査、calibration.json）
registry.py       ノードの台帳（Tag・基準点の RPi の取得元 IP・ポート、初めて見た時刻、IP の変化・重複）
web/fonts/        Montserrat（SIL OFL）
test_live.py      テスト
test_desktop.sh   デスクトップアプリの試験（画面があれば実ウィンドウも）
test_desktop_aref.py  デスクトップアプリの橋渡しの起動（--aref-mqtt。mosquitto があれば DUMMY ボタンの位置が position/red に届くまで通しで）
```

## マーカー（実機試験の区切り）
フッターの MARK（ラベル付き）と MOVE で区切りを入れる。`POST /api/marker {"label": "P1"}` でも同じ。
ログと同じ時刻で `<ログ名>.markers.jsonl` に保存され、`fieldtest/evaluate_points.py` が区間分けに使う。手順は `fieldtest/PROCEDURE.md`。
