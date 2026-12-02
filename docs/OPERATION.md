# システムの動かし方（運用ガイド）

部品はすべてそろっていて、**実機なしで全体が一続きで動く**ことは試験で確かめてある（下の「1. 実機なしで全体を動かす」）。
実機（Anchor 4 台・RPi）でどこまで動くかは、まだ確かめていない部分がある（下の「5. まだ確かめていないこと」）。

## 0. 全体像
```
[Anchor ×4〜6 (Tab5)]  TDMA で順番に UWB を送る（ネットワークなし）
        │ UWB Ch9
[Tag ×10 / 基準点 ×1 (RPi: uwb-tagd)]  受信するだけ。受信時刻とパケットをそのまま UDP で送る
        │ 6GHz Wi-Fi, UDP 47100
[測位サーバ (PC: server/live_server.py)]  位置を計算 → ダッシュボード (http://PC:8080/。見るだけ)・設定ページ (/setup。Anchor の台数・校正など)
        │ 配信 API（WebSocket /ws・HTTP /api/robots・UDP）→ 審判ツール・観客用画面（docs/API.md）
```
動かすプログラムは 3 種類だけ: PC の `live_server.py`（デスクトップアプリ `server/desktop_app.py` から起動できる）、各 RPi の `uwb-tagd`、各 Tab5 の Anchor ファーム。

## 1. 実機なしで全体を動かす
電波だけをシミュレータにして、本物の `uwb-tagd`（疑似無線）と本物のサーバをつなぐ。実機と同じ経路で動く。
```bash
(cd simulator && python3 run_sim.py)          # 初回だけ。simulator/out/raw.log（Anchor 6・Tag 10・基準点 1、60 秒）を作る
./scripts/run_system.py demo --open           # サーバ ＋ uwb-tagd × 11 ＋ 疑似の電波。ブラウザでダッシュボードが開く
./scripts/run_system.py demo --speed 2        # 2 倍速（3 倍速以上は不可。理由は --help）
./scripts/run_system.py real                  # 実機で動かすときの手順を表示
```
- 止めるのは Ctrl+C（起動したサーバと `uwb-tagd` はすべて止まる）。デモの校正値・ログは一時フォルダに置くので、`server/logs/` の本番の値は汚れない
- 自動試験: `python3 server/test_system.py simulator/out/raw.log`（約 20 秒）。確かめること:
  サーバと `uwb-tagd` 11 個の起動 → ダッシュボードの状態と配信 API → `uwb-tagd` を通しても受信記録が 1 件も欠けない → 真の位置との誤差が、元のログを直接処理した結果と同じ（2026-12-02: RMS 4.3 cm、同じ）
- 全部の試験: `./scripts/test_all.sh`（約 4 分）。実機がなくても、**電波から位置の API まで**の経路と、測位の精度（5 seed の平均）、負荷（実時間の 3 倍速）、英語出力の検査まで入っている

## 2. 実機を立ち上げる順番
| 手順 | やること | 確認 |
|---|---|---|
| 1 | **PC**: `server/desktop_app.py`（または `server/start-server.sh`）。表示された PC のアドレスを控える | ダッシュボードが開く |
| 2 | **RPi（Tag / 基準点）**: `sudo rpi-tagd/setup/setup.sh --node-type tag --node-id 1 --server <PC のアドレス>`（基準点は `--node-type ref --node-id 100`）。Wi-Fi は `nmcli` で別に設定（`rpi-tagd/README.md`）。役割の切り替えは `set-role.sh` | `uwb-probe check 10 1` が FAIL 0 |
| 3 | **Anchor（Tab5）**: `cd tab5-anchor && idf.py flash`。コンソールで `set id N`（A0〜A3）→ `save` | 画面に MASTER / SLAVE・SYNC OK |
| 4 | **設定ページ（`/setup` の「Anchor」）で、Anchor の台数を実機に合わせる**（4 台なら「4 台にする」→ 適用。ID・座標・高さもここで変えられる）。全部の電源を入れる（A0 → A1 → … の順）。ダッシュボードのピルが `ALL OK`（`ANCHORS n/n`・`TAGS n/n`・`REF ONLINE`） | `uwb-probe check 30 4` が FAIL 0 |
| 5 | **校正**（設定ページ `/setup`）: 「アンテナ遅延」→ Anchor 座標（「Anchor」で入力、または「自動校正」）→ 「Tag」で高さ → 「精度の確認」（静止点） | `fieldtest/PROCEDURE.md` の合格の目安 |
| 6 | リーグ（CoRE-1 / CoRE-2）をダッシュボードまたは設定ページの「概要」のボタンで選ぶ（フィールドの形・Anchor・基準点の座標が切り替わる） | FIELD の図がフィールドと合う |

細かい確認項目と記録表は `fieldtest/BRINGUP_CHECKLIST.md`、精度試験の手順は `fieldtest/PROCEDURE.md`。

## 3. 本番中に見るところ
- ダッシュボードのヘッダの状態ピル: 正常は `ALL OK`、問題があると `WARNING · A5 offline` など。押すと詳細（`ANCHORS n/n`・`TAGS n/n`・`REF ONLINE`・記録中）。下のラインも同じ色で光る。Anchor は設定した台数すべてを数え、聞こえない Anchor は問題として出る
- Anchor の `MOVED`（5 cm 以上動いた）・`NO SYNC`・`CFG`（設定バージョンの不一致）・`OFFLINE`
- 未登録の Tag（高さを入れていない Tag）は、設定ページの「Tag」に出る。高さを入れるまで測位しない
- 位置を使うツールは `docs/API.md` の配信（WebSocket `/ws`、HTTP `/api/robots`、UDP）から取る。`quality` が `lost` の Tag は位置を信用しない
- 受け取った生データは `server/logs/raw_日時.log` に残る。あとで `simulator/run_sim.py --replay` や `fieldtest/` のツールでそのまま再処理できる

## 4. 性能の目安（このリポジトリの試験で確かめた値）
- 本番相当（Anchor 6・Tag 10・基準点 1 → 11 ノード × 20 Hz の UDP）を、実時間の **12 倍速**まで処理できる（PC: Core Ultra 7 265K、Python 3.12）。
  UDP で 10 倍速でも取りこぼし 0、受信から位置を出すまでの遅れは p99 が 4 ms。普通の PC の CPU 使用率は実時間で 1 コアの約 10 %（`server/bench.py`、`server/README.md`）
- 精度（シミュレーション、5〜8 seed の平均）: Anchor 4 台・補正あり RMS 7.0 cm、95 % 11.5 cm。6 台で RMS 5.2 cm。出力 20 Hz、100 %（`simulator/tune.py`）
- 位置の出力は 0.3 秒遅れる（なめらかにするため。`solver.output_lag_s`）

## 5. まだ確かめていないこと（実機が必要）
実機のないところで推測して決めた値は、次のとおり。実機で確かめて、`docs/tasks/T08-hw-feedback.md` の手順で直す。
- **実機の精度**: 机の上の試験（2026-11-27、2 × 1 m の小さな配置）の静止点の評価は、全体の RMS が約 44 cm で目標（10 cm）に届いていない（`fieldtest/evaluate_points.py` の出力。手元の `eval_out/report.md` で、生成物なのでコミットしていない）。広い配置・四隅の Anchor では測っていない
- **ドライバの値**: OTP の有無、受信電力の式（A=121.7）、送信電力、距離・時刻の精度（DS-TWR・TDoA）
- **CoRE-1 の広いフィールド**（対角 約 33 m）: Anchor 同士・Tag に届くか、精度が保てるか（`BRINGUP_CHECKLIST.md` の 6b）
- **ピン**: RPi の HAT のヘッダの向き（テスターで確認）。Tab5 の M5-Bus は実機確認済み
- **CI**: GitHub に push して `.github/workflows/` が緑になるか（このリポジトリの `origin` は GitHub ではない）
- **セットアップスクリプト**: `rpi-tagd/setup/setup.sh` を実機の RPi で実行した確認（SPI の有効化・再起動後の自動起動）

## 6. 困ったとき
| 症状 | 確認 |
|---|---|
| ダッシュボードに何も出ない | RPi の `journalctl -u uwb-tagd -n 5`（`send_err` が 0 か）、`/etc/uwb-tagd.conf` の `server_host`（PC のアドレスが DHCP で変わっていないか）、PC のファイアウォール（`sudo ufw allow 47100/udp`） |
| Tag が `ACQUIRING` のまま | 設定ページの「Tag」で高さが入っているか。Anchor が 3 台以上届いているか（`uwb-probe check`） |
| 位置が一定にずれる | 基準点が `ONLINE` か。基準点の座標が合っているか。Anchor の `MOVED` が出ていないか（動いたら校正をやり直す） |
| 位置が飛ぶ | `uwb-probe check` の `rx-fp`（見通しで 6 dB 以下）。NLOS（遮られた測定）の割合は RECEIVERS に出る |
| 実機なしで確かめたい | `./scripts/run_system.py demo` と `./scripts/test_all.sh` |
