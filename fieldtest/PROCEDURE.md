# 実機試験の手順（Anchor 4台 ＋ UWB 付き RPi 1台）

実機を受け取った日の動作確認は `BRINGUP_CHECKLIST.md`。この手順はそのあとの精度試験。

RPi が1台しかないので、**同じ RPi を「基準点」と「測定点」に順番に置いて**測る。
区切りはダッシュボードの **MARK / MOVE**（または `mark.py`）で入れ、あとからログを区間ごとに評価する。

| ツール | 役割 |
|---|---|
| `server/live_server.py` | 受信・記録・ダッシュボード。マーカーは `<ログ名>.markers.jsonl` に保存 |
| `fieldtest/mark.py` | コマンドラインからマーカーを入れる（ダッシュボードと同じ） |
| `fieldtest/calib_antenna.py` | Anchor 同士の DS-TWR から、各 Anchor のアンテナ遅延の設定値を求める |
| `fieldtest/evaluate_points.py` | 静止点ごとの誤差（系統誤差・ばらつき・RMS・p95）を、基準点補正あり／なしで集計 |
| `fieldtest/evaluate_path.py` | 決めた通り道の上で動かしたときの、線からのずれ・横の飛び・出力の途切れ（G2） |
| `fieldtest/simulate_session.py` | 試験日の練習用ログを作る（ツールの使い方の確認用） |

事前に練習しておく（5分）:
```bash
cd fieldtest
python3 simulate_session.py --out sim_session
python3 calib_antenna.py sim_session/session.log --anchors <4台分の server.yaml>
python3 evaluate_points.py sim_session/session.log --points points.example.yaml --config <4台分の server.yaml>
python3 test_fieldtest.py            # すべて ok になること
```

---

## A. 持ち物
- Anchor（Tab5 ＋ Stamp UWB）×4、スタンド（アンテナ高さ 2.5 m。人の頭より上。実測して server.yaml の z に入れる）、電源
- RPi ＋ Stamp UWB ×1、三脚（アンテナ高さを一定にする）、モバイルバッテリー
- 測位サーバの PC（6GHz Wi-Fi の AP と同じネットワーク）
- レーザー距離計・巻尺・マスキングテープ（測定点の印）
- `points.yaml`（`points.example.yaml` をコピーして、当日の実測値で書き換える）

## B. 座標を測る（30分）
1. 原点はフィールド左下（赤サイド側）、x = 長辺方向、y = 短辺方向。
2. 各 Anchor のアンテナ中心の **x, y, z** をレーザー距離計で測る（目標 ±5 mm）。
   Anchor 同士の距離（6ペア）も測っておくと、座標の検算になる。
3. 基準点 REF（フィールド外、例: 左辺中央の外側）と測定点 P1〜P6 に印を付け、座標を測る。
4. 測った値を `server.yaml`（anchors / reference）と `points.yaml` に書く。
   - `points.yaml` の `antenna_z` は三脚に載せたときのアンテナ高さ、`reference.pos` の z は REF に置いたときの高さ。

## C. Anchor を置いて起動（15分）
1. 4台を置き、ID を 0〜3 に設定（Tab5 コンソール `set id N` → `save`）。`cfg_ver` は `server.yaml` と同じにする。
2. 画面で確認: A0 が **MASTER**、他は **SLAVE / SYNC OK**、全台 **UWB ONLINE**、TX RATE 約 20 Hz、NEIGHBORS に他の3台。
3. LATE TX や RX ERRORS が増え続けるなら、その Anchor を再起動して様子を見る。

## D. RPi とサーバを起動（10分）
```bash
# サーバ PC
python3 server/live_server.py --config server.yaml          # http://<PC>:8080/
# RPi（uwb-tagd.conf の server_host をサーバ PC に、node_id を points.yaml の tag_id に）
sudo systemctl start uwb-tagd
```
ダッシュボードで確認: ANCHORS 4/4、RECEIVERS に T1（約 20 Hz、UDP LOSS < 2 %）、ANCHOR PAIRS 6。
フッターの `RECORDING raw_YYYYMMDD_HHMMSS.log` がこのあと評価に使うログ名。

## E. アンテナ遅延の校正（20分）

> Tab5 だけで、1 m ごとに一直線に並べて行う方法もある（`tab5-anchor/README.md` の「校正: アンテナ遅延と距離の目盛り」。
> 画面の `CAL`。RPi もサーバも要らない）。下は、Anchor を実際の配置のまま、レーザー距離計で測って行う方法。
1. Anchor の間に人が立たないようにして、**5分**そのまま記録する（RPi はどこに置いてもよい。Anchor のパケットを中継するだけ）。
2. ログを指定して計算:
   ```bash
   python3 fieldtest/calib_antenna.py server/logs/raw_XXXX.log --anchors server.yaml --current 16385
   ```
   - 出力の `residual RMS` が **10 mm 以下** なら座標と測距が整合している。大きいなら座標の測り直しか、見通し（人・物）を確認。
   - 表示された `set tx_ant / set rx_ant / save` を各 Tab5 のコンソールで実行し、再起動。
3. もう一度 5 分記録して同じコマンドを実行（`--current-file` に新しい値）。**全 Anchor で |δ| ≤ 10 mm** なら完了。
   - Tag（RPi）のアンテナ遅延は TDoA では打ち消されるので校正不要。

> 時間がなければ E を省略して G に進んでもよい（基準点補正がアンテナ遅延のずれも吸収する）。
> その場合は G の「補正なし」の結果が悪く出る。

## E2. RPi 1台で基準点補正を使う（基準点用の RPi が無いとき）
基準点補正は、位置の分かっている RPi（基準点）が測ったペアごとのずれ b_ij を、Tag の測定から引く。
本番では基準点用の RPi をフィールドの外に置きっぱなしにするが、RPi が 1台しかないときは
**「基準点として置いて学習 → Tag に戻す」** の順番で使える。学習した値はサーバが
`server/logs/bias.json` に保存し、サーバを起動し直しても読み込む。

1. `server.yaml` の `reference.pos` に、RPi を基準点として置く場所（アンテナの x, y, z）を書き、
   `solver.reference_correction: true` にしてサーバを起動する。
2. RPi をその場所に置き、基準点として動かす（`ref.conf` は Tag の設定の `node_type = ref`・`node_id = 100` だけを変えたもの）:
   ```bash
   ssh core@<RPi> 'pkill -x uwb-tagd; sleep 1; cd ~/uwb-tagd-dev && nohup setsid ./uwb-tagd -c ref.conf > tagd.log 2>&1 < /dev/null &'
   ```
3. ダッシュボードの基準点の表示が `REF ONLINE · LEARNING` → `REF ONLINE · BIAS 4`（Anchor 4台なら 4 ペア）
   になるまで待つ（数秒〜10 秒）。そのあと **30 秒以上** そのままにして、値を落ち着かせる。
   Anchor と RPi の間に人が入らないようにする。
4. RPi を Tag に戻して、測りたい場所へ動かす:
   ```bash
   ssh core@<RPi> 'pkill -x uwb-tagd; sleep 1; cd ~/uwb-tagd-dev && nohup setsid ./uwb-tagd -c rpi.conf > tagd.log 2>&1 < /dev/null &'
   ```
   表示は `REF OFFLINE · BIAS 4 SAVED` になり、学習した値で補正を続ける。
5. Anchor か基準点の場所を変えたら、補正値を消して 1. からやり直す:
   `curl -X POST http://localhost:8080/api/reset_bias`（`server.yaml` の座標を変えれば、古い保存ファイルは読み込まれない）

- 補正値の中身は `GET /api/state` の `reference.bias`（ペア i→j ごとの値 m [m] とサンプル数 n）で見られる。
- 基準点の場所での反射（マルチパス）も一緒に覚えてしまうので、基準点は周りが開けた場所に置く。
- Anchor 間リンクの偏りの補正（`solver.link_correction`）を入れる前（2026-11-24 より前）に保存した `bias.json` は読み込まれない
  （ダッシュボードに `learned with link_correction=False ...` と出る）。1. から学習し直す。
  この補正で、学習のあとに Anchor 間の電波の通り道が変わっても（人の動きなど）、補正値が合わなくなりにくくなった。
- 補正を切って比べたいときは `solver.reference_correction: false` にして起動し直す（保存した値は消えない）。

## F. Anchor 座標の確認（任意・5分）
E のログで `python3 simulator/run_sim.py --calibrate <log>` を実行すると、DS-TWR から推定した座標が出る。
実測値との差が 3 cm を超える Anchor があれば、測り直す。

## G. 静止点の測定（40分）
新しいログで行うため、サーバを再起動してから始める（ログ名を控える）。

| 順番 | やること | ダッシュボード |
|---|---|---|
| 1 | RPi を REF に置き、手を離す | ラベル `REF` → **MARK** |
| 2 | **60 秒** 待つ（REF の補正値を作る） | |
| 3 | 持ち上げる直前に | **MOVE** |
| 4 | P1 に置き、手を離す | ラベル `P1` → **MARK**（次のラベルは自動で P2 になる） |
| 5 | **30 秒** 待つ | |
| 6 | 持ち上げる直前に **MOVE**、以下 P2, P3 … と繰り返す | |
| 7 | 最後にもう一度 REF を 30 秒（任意。時間による変化の確認） | `REF` → MARK |

- 置いている間、RPi の周り 1 m に人が入らないようにする（人体は NLOS の原因になる）。
- 置いた直後 3 秒と MOVE 直前 1 秒は自動で捨てる（`settle_s` / `tail_s`）。
- マーカーを入れ間違えたら、`<ログ名>.markers.jsonl` をテキストエディタで直せばよい（1行1マーカー、時刻はログと同じ）。

## G2. 移動中の安定性（20分）
RPi を決めた通り道の上で動かし、線からのずれ・横の飛び・出力の途切れを測る（基準は `simulator/test_motion.py` と同じ）。
1. 床か机にテープで通り道（直線か L 字の折れ線）を引き、頂点の座標を測って
   `fieldtest/path.example.yaml` をコピーした `path.yaml` に書く。RPi のアンテナの高さは動かしている間も一定にする。
2. 基準点補正も見るなら、最初に RPi を基準点に置いて **REF** のマーカー（E2 と同じ）。
3. RPi を通り道の始点に置き、**GO** のマーカーを入れてから、線に沿って一定の速さで動かす。終点で **STOP**。
   これを 5 回ほど（速さを変えて: 歩くくらい → 小走り）。体が Anchor と RPi の間に入らないよう、長い棒の先に付けるとよい。
4. 評価:
   ```bash
   python3 fieldtest/evaluate_path.py server/logs/raw_XXXX.log --path path.yaml --config server.yaml
   ```
   1 回ごとに PASS/FAIL を出す。基準: 線から 50 cm を超える出力 2 % 以下、横の飛び（30 cm 超）2 % 以下、
   出力率 99 % 以上、途切れ 0.5 s 以下。線に沿った方向の遅れは測れない（真の位置の時刻が分からないため）。
5. 結果をシミュレータ（`python3 simulator/test_motion.py -v`）の値と比べる。実機のほうが大きく悪ければ、
   シミュレータの遮りのモデル（`simulator/config/scenario.yaml` の NLOS）が甘いので、そちらを直す。

## H. 評価（5分）
```bash
python3 fieldtest/evaluate_points.py server/logs/raw_XXXX.log --points points.yaml --config server.yaml --out eval_day1
```
`eval_day1/report.md`（表）と `eval_day1/points.png`（図）ができる。

| 指標 | 意味 | 目標（補正あり） |
|---|---|---|
| bias | 平均誤差の大きさ（系統誤差） | ≤ 50 mm |
| std | 平均まわりのばらつき（雑音） | ≤ 80 mm |
| RMS | 全体の誤差 | ≤ 100 mm |
| p95 | 95 % の出力がこの範囲 | ≤ 150 mm |

シミュレーション（4台・アンテナ遅延のずれ ±8 cm）では、補正あり RMS 約 55 mm / 最大 bias 約 25 mm、
補正なし RMS 約 140 mm / 最大 bias 約 100〜130 mm。

### 結果の見方
- **補正なしで bias が大きく、補正ありで小さい** → 基準点補正が効いている（想定どおり）。
- **補正ありでも特定の点だけ bias が大きい** → その点の座標の測り間違い、または NLOS（構造物・人）。
  RECEIVERS の NLOS % を確認。
- **全点で同じ向きにずれる** → Anchor 座標か REF 座標の測り間違い。
- **std が大きい** → 受信が弱い・取りこぼしが多い。UDP LOSS と Anchor の RX ERRORS を確認。
- **基準点のペアが ready にならない**（警告が出る） → REF のマーカーがない、または REF 区間が短い。

## I. 追加の試験（時間があれば）
- **動的試験**: RPi を台車に載せて、テープで印を付けた経路を一定速度で動かす（評価ツールは今後）。
- **NLOS 試験**: 測定点と Anchor の間に人が立つ／板を置く。bias と NLOS % の変化を見る。
- **長時間**: REF に 10 分置いて、出力がゆっくり動かないか（温度ドリフト）を見る。

## トラブルシューティング
| 症状 | 確認すること |
|---|---|
| ANCHORS が 4/4 にならない | Tab5 画面の UWB ERROR（コードを控える）、電源、チャンネル・プリアンブルコード |
| SYNC SEARCHING のまま | A0 の電源、A0 との距離・見通し。A0 を消すと A1 がマスターを引き継ぐ |
| RECEIVERS に T1 が出ない | RPi の `journalctl -u uwb-tagd`、server_host、ファイアウォール（UDP 47100） |
| CFG MISMATCH | Tab5 の `cfg_ver` と `server.yaml` の `cfg_ver` をそろえる |
| ANCHOR PAIRS が 6 にならない | 対角の Anchor 同士が届いていない。Anchor の向き・高さを確認 |
| calib の残差が大きい | 座標の測り間違い（特に z）、Anchor の間の人・金属 |
