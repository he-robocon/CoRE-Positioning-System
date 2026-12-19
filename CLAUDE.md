# CLAUDE.md — CoRE-Positioning-System

CoRE（ロボット競技）用の UWB 位置測位システム。ダウンリンク TDoA ＋ 基準点補正、位置の計算は測位サーバ。
設計の要点は `docs/ARCHITECTURE.md`、作業の仕様書は `docs/tasks/`、実機の状況は `fieldtest/BRINGUP_CHECKLIST.md`。

## このフォルダの位置づけ（2026-12-02）
このフォルダ（CoRE-Positioning-System）は、リポジトリを 3 つに分ける**前**の、一体のリポジトリ。隣に分割後の
`CoRE-Positioning-Aggregator`（集約部門: server・simulator・fieldtest）・`CoRE-Positioning-RPi`・`CoRE-Positioning-Anchor` がある。
2 つは別々に進んでいる。**設定ページ（Anchor の台数などの変更。`docs/SETUP_API.md`）・取得元 IP の事前登録・全体の試験（`scripts/run_system.py`）・英語化・負荷試験・ダミー（`server/dummy.py`。Aggregator から移した）はこのフォルダ**にあり、
**審判システムへの橋渡し（`server/aref_bridge.py`、MQTT）は 2026-12-02 に Aggregator から移した**（両方にある。`index.html`・`calibration.html`・`live_server.py` は 500〜1000 行ほど違う）。
アプリメニューの「CoRE 測位」は、このフォルダの `server/install-launcher.sh` が入れる項目（`core-positioning-setup.desktop`。ウィンドウの識別名は `core-positioning-setup`）。
Aggregator の項目（`core-positioning-aggregator.desktop`）は、2026-12-02 にこの PC のメニューから外した（Aggregator のフォルダは残してある。戻すなら Aggregator の `server/install-launcher.sh`。両方入れると同じ名前が 2 つ並ぶ）。
どちらを今後の本流にするかは未定（変更を Aggregator に移すときは、両側の画面・`live_server.py` の差を合わせる必要がある）。

## 構成
| ディレクトリ | 言語 | 内容 |
|---|---|---|
| `uwbdrv/` | C | Stamp UWB（QM33120W = DW3720 系）と DW3000 の自作ドライバ。DEV_ID でレジスタの場所を切り替える。RPi と Tab5 で共通。`test/` にモックチップ |
| `rpi-tagd/` | C | RPi のデーモン `uwb-tagd`（受信 → UDP 報告）と試験ツール `uwb-probe`（id / init / check / rx / tx） |
| `tab5-anchor/` | C (ESP-IDF 5.4.4, esp32p4) | Anchor ファーム。`main/anchor_core.c` がハード非依存の中核。`components/anchor_ui/` は LVGL 9.2 の画面 |
| `simulator/` | Python | 物理シミュレータ（`uwbsim/sim.py`）と測位計算（`uwbsim/server.py`）、パケット（`uwbsim/protocol.py`）、校正（`uwbsim/calib.py`）、フィールドの形（`config/field.yaml` ＝ ルールブック図3-1 と実行委員会の CAD の寸法。`uwbsim/field.py`。3D 表示の部品は `tools/step_boxes.py` が CAD から作る `server/web/field3d.json`）、進行方向の推定（`uwbsim/heading.py`） |
| `server/` | Python | リアルタイム測位サーバ（リーグ切り替え CoRE-1 / CoRE-2 つき。UDP 47100 → 計算 → HTTP 8080 のダッシュボード・SSE・ログ・配信 API `publish.py`）。`/calibration` は校正ページ（アンテナ遅延・Anchor 座標・基準点バイアス・静止点の精度・デバッグ。計算は `calibration.py`） |
| `server/aref_bridge.py` | Python | 審判システム（CoRE_AutoRefereeSystem）への橋渡し（配信 API の UDP → MQTT `position/raw`。一方的に送るだけ。操縦者画面のマップに出る） |
| `fieldtest/` | Python | 実機試験の手順書とツール（アンテナ遅延の校正、静止点の評価、マーカー） |
| `scripts/test_all.sh` | bash | 実機なしで回せるテストを全部実行（約4分） |

## コマンド
```bash
./scripts/test_all.sh                     # 全テスト。作業の最後に必ず通す
make -C rpi-tagd all test                 # ドライバのモックテスト＋uwb-probe check の判定テスト
make -C tab5-anchor/test run              # Anchor 4台をホストで同時に動かす
(cd simulator && python3 run_sim.py)      # 60秒のシミュレーション → simulator/out/
python3 server/test_live.py simulator/out/raw.log
python3 server/test_calib.py               # 校正ページ（実機なし）
python3 server/test_setup.py simulator/out/raw.log   # 設定ページで変えられるもの（Anchor の台数・ID・座標、測位の設定、フィールドの大きさ）
python3 server/test_tags.py simulator/out/raw.log   # Tag の台帳（取得元の IP）と高さの入力（校正ページの Tag タブ）
python3 server/test_venue_link.py                 # 会場シミュレータとの連携（シナリオ・案の検査・起動。相手側の試験は ../CoRE-Venue-Sim/tests/test_link.py）
python3 server/test_settings_io.py simulator/out/raw.log   # 設定の保存・読み出し（名前をつけた保存・ファイルの書き出しと読み込み。設定ページの「設定の保存・読み出し」タブ）
python3 simulator/test_layers.py          # 層の分離の回帰テスト（出力が golden と一致・観測だけで動く・測定が作れる）
python3 simulator/tools/step_boxes.py フィールドCAD.STEP --out server/web/field3d.json   # CAD（STEP）→ 3D 表示用の部品の箱。CAD を取り替えたときに作り直す
python3 simulator/tools/step_boxes.py CoRE-1-2027-field.STEP --league core-1 --out server/web/field3d_core1.json   # CoRE-1 の CAD（278MB、数秒）
python3 simulator/test_selfcal.py          # Anchor の自己校正の計算（測量なし。MDS・バンドル調整）
python3 server/test_autocal.py            # 自己校正をサーバ・校正ページに組み込んだところ
python3 simulator/test_league.py          # リーグ（CoRE-1 / CoRE-2）の設定と CoRE-1 のフィールドの形（ルールブックの寸法）
python3 server/test_league.py simulator/out/raw.log   # リーグの切り替え（サーバ・校正ファイル・ロゴ・3D の部品）
python3 server/test_publish.py simulator/out/raw.log   # 配信 API（UDP・WebSocket・HTTP。形式は docs/API.md）
python3 server/test_aref_bridge.py simulator/out/raw.log   # 審判システムへの橋渡し（偽ブローカー・mosquitto。審判システムなし）
python3 server/test_desktop_aref.py                # デスクトップアプリが橋渡しも起動する（--aref-mqtt。mosquitto があれば DUMMY ボタンの位置が position/red に届くまで通しで）
python3 server/test_aref_status.py               # 審判システムの生存表示（橋渡しの状態ファイル → ダッシュボード）
python3 server/test_signal_map.py                # 受信電波強度のマップ（オーバーレイ・保存・CSV）
python3 server/test_matches.py                   # 試合の区間の記録・切り出し・レポート・再生（UDP で流し込んで通しで）
./scripts/run_system.py demo --aref-mqtt <ブローカー>   # 実機なしの全体を動かして、審判システムの MQTT へ位置も送る
python3 fieldtest/test_fieldtest.py
./scripts/run_system.py demo --open        # 実機なしで全体（疑似の電波 → uwb-tagd × 11 → サーバ → 画面・API）を動かす。手順は docs/OPERATION.md
python3 server/test_system.py simulator/out/raw.log   # 上の全体を自動で確かめる（受信記録が欠けない・精度が直接処理と同じ）
python3 server/bench.py                    # 負荷試験（11 ノード × 20Hz。実時間の何倍まで追いつくか・遅れ・取りこぼし）
python3 simulator/tune.py --check          # 測位計算の精度を 5 seed で測る（4 台 RMS < 10cm、6 台 ≤ 7.7cm）
python3 scripts/check_english.py           # 端末に出る文字列に日本語が残っていないか（校正ページに出す文は行末に `# ja: 理由`）
bash rpi-tagd/setup/test_setup.sh          # RPi のセットアップスクリプト（setup.sh / set-role.sh）。実機・root 不要
python3 server/live_server.py --replay simulator/out/raw.log   # ダッシュボードを実機なしで見る
server/desktop_app.py                      # PC のデスクトップアプリ（サーバを裏で起動し、専用ウィンドウでダッシュボード。閉じると止まる）。手順は server/README.md
server/install-launcher.sh                 # アプリメニューに「CoRE 測位（設定ページ版）」を入れる（desktop_app.py を端末なしで起動）
server/start-server.sh                     # 端末でサーバを起動（依存・ポート確認、ブラウザを開く）
(cd tab5-anchor && idf.py set-target esp32p4 && idf.py build)  # ESP-IDF v5.4.4 環境で（v5.4.2 では画面ありが通らない）
```
Python の依存: numpy, pyyaml, matplotlib（`simulator/requirements.txt`）。C は gcc のみ（外部ライブラリなし）。

## 決まっていること（変えるときはユーザーに確認）
- **ダウンリンク TDoA**: 送信するのは Anchor だけ。Tag と基準点は受信して生データを UDP で送るだけ。位置はサーバで計算（ロボットは位置を使わない）
- Anchor（Tab5）にはネットワークがない。状態は Anchor パケットの flags / cfg_ver を Tag 経由で監視する
- **UDP のみ**（MQTT は使わない）。Tag の RPi は 6GHz 帯 Wi-Fi
- PHY: Ch9、64MHz PRF、プリアンブル 128、PAC 8、6.8Mbps。スーパーフレーム 50ms（20Hz）、スロット 4ms × Anchor ID
- 基準点補正は順序付きペア (i, j) ごとのバイアス b_ij（基準点は複数置ける。基準点ごとに学習して合わせる。2026-11-28、校正ページから位置の変更・追加ができる）
- **画面の役割**（2026-12-02）: ダッシュボード（`/`、英語）は「見るだけ」（地図・Tag・全体の状態ピル。細かい受信状況は畳む）。
  **設定ページ（`/setup`。`/calibration` も同じ。日本語）が、変えられる変数の置き場**: Anchor の台数・ID・座標・高さ、基準点、Tag、フィールドの大きさ、測位の設定（なめらかさ・雑音・外れ値など）と、校正（アンテナ遅延・自動校正・静止点）。
  変えた値は設定ファイル（`server.yaml`・`leagues.yaml`）を書き換えず、リーグごとの `calibration*.json` に保存し、「設定ファイルの値に戻す」で戻る。API は `docs/SETUP_API.md`（内部向け）。
  **設定の保存・読み出し**（2026-12-02。「設定の保存・読み出し」タブ）: いまの設定に名前をつけて残す（校正ファイルと同じフォルダの `presets/<リーグ>/`）・読み出す、ファイルに書き出す・読み込む。リーグが違うファイルは読み込めない。読み込むと `calibration*.json` を置き換える
  Anchor の台数は 3〜12 台、設定にない Anchor の電波は測位にもダッシュボードにも使わない
- **Tag の高さと取得元**（2026-11-28）: Tag の高さ（`antenna_z`）・ロボット名は、校正ページの Tag タブから入れる（`POST /api/calib/tags`。`calibration.json` の `tags`、リーグごと、server.yaml の値の上書き）。
  設定にない Tag が報告してきたら「未登録」として台帳（`server/registry.py`、`GET /api/tags`）に出て、高さを入れるまで測位しない（高さは推定できないので、推測で測位しない）。
  取得元の IP・ポートは UDP の送り元をサーバが覚える（報告の形式は変えていない）。台帳はメモリ上だけ。
  **取得元 IP の予定**（2026-12-02）: 設定ページから Tag・基準点の IP を事前に登録・保存できる（`tags[id].ip`・`references[].ip`、リーグごとの `calibration*.json`）。実際の取得元と照らして一致・不一致を出す。既定では測位に使わない（違う IP の報告も使う）が、**IP フィルタ**（設定ページのスイッチ。既定 OFF）を ON にすると、予定の IP から来た Tag の報告だけを追跡する。
  Tag は「使う／使わない」を選べる（`enabled`。使わない Tag は登録を残したまま、測位・画面・配信から外れる）
- **会場シミュレータ（`../CoRE-Venue-Sim`）との連携**（2026-12-02。`docs/VENUE_LINK.md`。`server/venue_link.py`）: Anchor の置き方を 3D で考えるソフトと、測位サーバをつなぐ。
  サーバの設定（リーグ・Anchor の ID と座標・基準点・Tag の高さ）を会場シミュレータが読み（`GET /api/venue/scenario`）、考えた配置は**「案」としてサーバに送る**（`POST /api/venue/propose`）。
  **案は測位に使わない**: 設定ページの Anchor の画面に出て、「編集欄に読み込む」→ 差を確かめて、人が「適用」を押して初めて変わる（適用は測位をやり直して基準点バイアスを消すので、会場シミュレータから直接は変えさせない。ユーザーと決めた設計）。
  設定ページ・ダッシュボード（VENUE SIM）から会場シミュレータを起動できる（`POST /api/venue/open`。この PC からだけ。見つからなければボタンは無効）。ライブの位置の重ね表示は、会場シミュレータが配信 API を読むだけ
- Anchor 座標・アンテナ遅延の校正は Anchor 同士の DS-TWR（サーバが Anchor パケットから外部計算）
- **審判システムへは、橋渡し `server/aref_bridge.py` から一方的に送るだけ**（2026-12-02。`docs/API.md`）。審判システムと独立して動くのが条件:
  送り先は既定で操縦者画面のトピック `position/red`・`position/blue`・`position/all`（retain 付き。`--publish views`。審判システムに振り分けの処理が見当たらないため、こちらから直接出す。2026-12-02 にユーザーが選んだ）。
  審判システムの集計サーバが `position/raw` から同じトピックを出すようになったら二重になるので `--publish raw`（`position/raw` だけ）にする。別プロセスで、審判システムが止まっても測位は変わらない。`theta` は送らない。測位サーバの本体に MQTT を入れない（「UDP のみ」の例外はこの橋渡しだけ）。
  **審判システムへの影響を最小限にする**（ユーザーの希望。2026-12-02）ため、既定は**審判システムで出撃したロボットの位置だけ**を送る: 審判システムの `game/playerView` を**読むだけ**（購読はこの 1 つだけ。返信なし）で出撃枠を知り、
  Tag のロボット名とチームコード（`teamName`）が同じものだけを、その枠の ID で送る（`--select sortie` / `--match team`。CoRE-1 で同じチームが複数台なら `TKG/Attacker`）。出撃の情報が来ない・5 秒途切れたら何も送らない。審判システムのコードは変えない
  **試合の状態で送る・送らない**（2026-12-03、ユーザーの希望）: 同じ `game/playerView` の `gamePhase` も読み、**セッティング開始（`Setting`）から位置を返し、試合終了（`Finished`）で返さない**（`--phases`。既定は Setting・Ready・Running・Paused）。
  `Standby`（セッティングの前）・状態がわからないとき（`gamePhase` がない・5 秒途切れた）も送らない。一時停止は `isPaused`（状態は Running のまま）なので送り続ける。
  `views` は、送らない状態になった最初のフレームで出していた `position/red|blue|all` を 1 回だけ空にする（retain された最後の位置を残さない。これは「返さない」の解釈としてこちらで決めた）。`raw` は止めるだけ。
  `--phases any`・`--select all`・`--dry-run` は状態で絞らない（リハーサル・試験用）。購読は増えない（出撃枠と同じ `game/playerView` の 1 つ）
  測位サーバのダッシュボードの DUMMY ボタンとの整合（2026-12-02）: ダミーは Tag の名前がチームコードでも出る（`Live._dummy_by_name`）。橋渡しは `--live-only` ではダミーを送らず、`--with-dummy` で LIVE と DUMMY だけ送る（ログの再生は送らない）。
  ダミーのフレームは、チームコードでも `RED 1` でも出撃枠に対応づける（LIVE はチームコードだけ）。
  測位サーバの PC と審判システムの PC は別（ユーザーに聞いた。2026-12-02）。橋渡しは測位サーバの PC で動かし、審判 PC のブローカー（1883）へ LAN 越しにつなぐ。両方の PC の時計をそろえる（`updatedAt` の途絶判定のため。`docs/API.md`）。
  CoRE-1 のフィールドの大きさが、こちら（CAD の 27.6 × 18.4 m）と審判システム（24 × 15 m）で違う（`docs/API.md` の最後）
  **デスクトップアプリからの起動**（2026-12-03）: `desktop_app.py --aref-mqtt HOST[:PORT]`（メニューの項目は `install-launcher.sh --aref-mqtt ...` で入れ直す）が、サーバへ `--pub-udp 127.0.0.1:47101` を渡し、橋渡しを別プロセスで起動し、閉じると一緒に止める。
  既定は `--live-only`（ダミーは送らない）、`--aref-dummy` のときだけ `--with-dummy`（審判画面のリハーサル用。本番では付けない）。橋渡しが起動できない・ブローカーにつながらない・UDP ポートが使用中でも測位は止めず、警告のダイアログで知らせる（橋渡しの出力は `server/logs/desktop_bridge.log`）。
  **この PC の審判システムのブローカーは TCP 21883**（審判システムの `.env` の `MQTT_REF_PORT`。1883 は別の mosquitto で、橋渡しの既定 `localhost:1883` は別のブローカーへ出てしまい、エラーも出ない。2026-12-03 に、DUMMY が審判画面に出ない原因として見つかった）
- **生ログと試合の区間**（2026-12-19）: 生ログ（`server/logs/raw_*.log`）は起動したときから**常に**取る（変えない）。そのうえで「試合のところ」に印をつける（`server/matches.py`）:
  橋渡しの状態ファイルの `phase` が Setting・Ready・Running・Paused の間が試合（自動。審判システムなしなら、ダッシュボード下の MATCHES の START / STOP で手動）。
  試合ごとに `logs/matches/<ID>/` へ、`match.json`・切り出した `raw.log`（5 秒前から。そのまま `--replay` できる）・`report.json` / `report.csv`（走行距離・最高速度・追跡の途切れ・Anchor ごとの受信電力。試合中に集計）。
  MATCHES の REPLAY は、その区間だけを別のサーバ（ログ再生。同時に 2 つまで）で再生する。再生はいまの校正の値で測位し直すので当時と少し違う。通知や音は出さない（ユーザーの希望）
- **受信電波強度のマップ**（2026-12-19。`server/signal_map.py`）: Tag が Anchor の電波を受けた受信電力を、そのときの Tag の位置のマス（0.25 m）に積む。ダッシュボードの SIGNAL で地図に重ねる（Anchor ごと・全 Anchor の平均）。名前をつけた保存・CSV・弱いマス（-90 dBm 未満）の数。測位には使わない
- **READY チェック・ディスク・橋渡しの状況**（2026-12-19）: ダッシュボードの状態ピルを開くと、試合前に必要なものの一覧（READY / NOT READY）。ログの空き容量が 5 GB 未満で警告。橋渡しは何台分を送っているか・最後に送った時刻を状態ファイルに書く（`sending`）
- 位置の出力は 20Hz（測定と同じ。2026-11-28、5Hz から）。配信に速度と進行方向（`vx, vy, speed_mps, heading_deg`）を足した。進行方向は動きの向きで、機体の向きではない（`docs/API.md`）
- **リーグ（CoRE-1 / CoRE-2）はダッシュボードのボタンで切り替える**（2026-11-28。`simulator/config/leagues.yaml`、`uwbsim/league.py`、サーバの `Live.switch_league`・`POST /api/league`）。
  切り替わるのはフィールドの形・Anchor と基準点の座標・Tag の一覧・校正の保存先（`calibration.core-1.json` など、リーグごとに別のファイル）。既定は CoRE-2。
  CoRE-1 は実行委員会の CAD（`CoRE-1-2027-field.STEP`、V27.1.2）の 27.6 × 18.4 m（ルールブック本文は 18.3 m）。形は `field_core1.yaml`、3D の部品は `server/web/field3d_core1.json`
  （CAD は赤が X の大きい側なので 180° 回して「赤が原点側」にしてある。`step_boxes.py --league core-1`）。スタートゾーンの位置だけ CAD になく仮定。ロゴは `server/web/core-logo.png`（公式サイトの横長ロゴ）
- フィールド 12 × 8 m（CoRE-2。形は `simulator/config/field.yaml`。CAD で確かめた値。確かめていないものは `confirmed: false`）、Anchor は四隅・高さ 2.5m（人の頭より上。人が前に立っても遮られないように。2026-11-28 に決めた。`simulator/compare_anchor_layout.py`）、基準点はフィールド外。Tag の高さはサーバの設定で Tag ごとに持つ

## パケット形式の変更
形式は 3か所で同じ実装を持つ。変えるときは全部そろえ、`docs/ARCHITECTURE.md` の表も直す:
`simulator/uwbsim/protocol.py`、`rpi-tagd/src/report.[ch]`、`tab5-anchor/main/anchor_core.c`（Anchor パケット）。

## 実機の状況（2026-11-24）
- ハードは完成済み: **Anchor 4台、UWB 付き RPi 1台**（増設の予定なし）。ただし開発環境から実機に触れない時期がある
- **ドライバ・ファームは実機で未確認**。未確認の値: OTP の有無、受信電力の式（A=121.7）、送信電力、距離・時刻の精度（DS-TWR・TDoA）。Tab5 実機（2026-11-24、2台）: Anchor 間の受信 20Hz・エラー 0、画面あり・横向き OK、M5-Bus 5V はファームで EXT5V_EN を入れて解決、DEV_ID=0xDECA0314（QM33120 = DW3720 系。DW3000 とレジスタ配置が違うのでドライバで切り替え。`uwbdrv/README.md`）、遅延送信 20Hz・late 0
- RPi 実機（core-rpi10、Pi 5 + Ubuntu 24.04、有線 LAN で `ssh core@10.42.0.51`、2026-11-24）: `uwb-probe check` で Tab5 1台からの受信（20Hz・エラー 0）と IRQ を確認し、`uwb-tagd` から PC への UDP 報告も欠けなし。ヘッダの GPIO は `/dev/gpiochip4`。`config.txt` に `dtoverlay=spi0-1cs` を追加済み。同じ RPi で `core-aref-gateway` が GPIO23（DOWN）・24（HALT）を使っている（触らない）
- ピン: Tab5 は Stamp UWB 基板の回路図から決めた値（Kconfig。`tab5-anchor/README.md` の配線の表）。RPi は HAT の回路図から読んだ値（`rpi-tagd/README.md` の配線の表。ヘッダ記号のピン番号が奇数・偶数入れ替わっていると読んだので、テスターで確認が必要）
- **2026-12-02 の状態**: 実機なしで全体が一続きで動く（`scripts/run_system.py demo`、`server/test_system.py`。`docs/OPERATION.md`）。作業の仕様書は T01〜T07 が完了（T07 は `docs/API.md` の形）、T08（実機の確認結果の反映）だけ未。
  実機で未確認のまま残るもの: 実機の精度（Anchor 4 台を四隅に置いた配置・CoRE-1 の広さ）、ドライバの値、`setup.sh` の実機での確認。GitHub に push して CI が緑になるか（`origin` は GitHub ではない）
- 実機がないときは、シミュレータ・疑似無線（`radio = fake`）・モックチップ・ログ再生で確かめる。実機で確かめるべきことは、推測で値を決めずに TODO とチェックリストに残す

## 書き方の約束
- **端末に出る文字列は英語**（`scripts/check_english.py` が `test_all.sh` で見張る）。校正ページ（`/calibration`）に出す文（`Live.note()` のイベント、`/api/calib/*` の返事、`calibration.py` の判定）はユーザーの希望で日本語のまま、行末に `# ja: 理由` の印をつける（2026-12-02）
- コメント・ドキュメント・コミットメッセージは **日本語**（平易な言葉で。略語や専門用語には説明を添える）
- **画面に出る文字（Tab5 の UI、ダッシュボード）と、新しく作るコマンドの出力は英語**。ただし校正ページ（`/calibration`）は、ユーザーの希望で日本語
- 単位: 内部は m・s・tick（1tick = 1/(128×499.2MHz) ≒ 15.65ps）。表示は mm / cm
- テストを追加してから直す。実機なしで確かめられる形（ハード依存の部分と判定・計算の部分を分ける）にする
- 生成物（`simulator/out/`、`server/logs/`、ビルド結果）はコミットしない（`.gitignore` 済み）
- 秘密情報（Wi-Fi のパスワードなど）はコミットしない。例は `*.example` にする
