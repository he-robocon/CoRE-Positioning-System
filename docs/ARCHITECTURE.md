# 設計の要点

元の設計資料は claude.ai のプロジェクト「CoRE-Positioning-System」の `design/`（設計メモ、パケット仕様 v0.2.1、立ち上げ計画）。
ここには、コードを書くときに必要な部分だけをまとめる。食い違ったら **コード（`simulator/uwbsim/protocol.py`）が正**。

## 1. 全体
```
[Anchor ×4 (Tab5)]  TDMA で順番に UWB 送信（ネットワークなし）
      │ UWB Ch9
[Tag / 基準点 (RPi)]  受信するだけ → 受信時刻＋Anchor パケットをそのまま UDP で送る（20Hz にまとめて）
      │ 6GHz Wi-Fi, UDP 47100
[測位サーバ]  重複除去 → クロック比 α → TDoA → 基準点補正 b_ij → EKF（2D、高さ固定）→ 5Hz 出力・表示・ログ
```
目標: Tag 10台を 5Hz 以上。手元の機材は Anchor 4・RPi 1（RPi を基準点と Tag に順番に使う）。

## 2. タイムスロット
- スーパーフレーム 50ms、スロット 4ms。Anchor i は「マスターの受信時刻 R + (i − マスターID) × 4ms」に遅延送信（512 tick 単位）
- マスターは ID 0。(3 + 自分の ID) スーパーフレームのあいだマスターが見えなければ引き継ぎ、小さい ID のマスターが見えたら譲る
- Anchor は送信 1.5ms 前に受信を止めて送信を予約し、送信後すぐ受信に戻る

## 3. UWB フレームと Anchor パケット（type 0x01）
802.15.4 データフレーム `FC(2)=0x8841 | Seq | PAN | Dst=0xFFFF | Src=0x1000+id | Payload | FCS(2)`、リトルエンディアン、タイムスタンプは 40bit。

| オフセット | サイズ | 項目 | 内容 |
|---|---|---|---|
| 0 | 1 | type | 0x01 |
| 1 | 1 | cfg_ver | Tab5 の設定バージョン（サーバの設定と照合） |
| 2 | 1 | anchor_id | 0〜11 |
| 3 | 1 | seq | スーパーフレーム番号 |
| 4 | 5 | tx_ts | 送信時刻（自分のクロック）=（遅延送信時刻 & ~0x1FF）＋送信アンテナ遅延 |
| 9 | 1 | flags | bit0 マスター、bit1 同期外れ、bit2 設定が既定値 |
| 10 | 1 | n_rx | 受信記録の数 |
| 11 | 7×n | rx[] | {anchor_id, seq, rx_ts(5)}: 直近 50ms 以内に受信した他の Anchor の最新パケット |

## 4. Tag → サーバの報告（UDP）
ヘッダ 12B: `"UW"(2) | ver=1 | node_type(0 Tag / 1 基準点) | node_id | udp_seq(2) | host_ms(4) | n`
記録 12B＋payload: `rx_ts(5) | fp_pwr(int16, 0.01dBm) | rx_pwr(int16) | cir_q | flags | len | payload`
マスターのパケットを受けたとき、または 60ms 経ったときにまとめて送る。再送はしない。

サーバの生データログ: `<d: 受信時刻[s]><H: 長さ><報告のバイト列>` の繰り返し（`protocol.read_log`）。
マーカー: `<ログ名>.markers.jsonl`（1行 `{"t": 秒, "label": "P1"}`、時刻はログと同じ基準）。

## 5. サーバの計算（`simulator/uwbsim/server.py`）
- クロック比 α_kj = ΔT_j / Δt_j（Anchor j の送信間隔 / Tag k での受信間隔）、平滑化
- TDoA（j のクロック基準）: `Δd_ij = c·[α·(t_j − t_i) − (T_j − R_j(i))] − D_ij`。i は Tag が直前に受信した Anchor
- Anchor 間リンクの偏りの補正（`solver.link_correction`）: `Δd_ij` から `e_ij = d_TWR(i,j) − D_ij` を引く。d_TWR は Anchor 同士の DS-TWR 距離の直近 5 秒の中央値。
  R_j(i) に乗る Anchor 間の余分な遅れ（マルチパス・遮り・アンテナ遅延の残差）を消す。机の上の試験（2026-11-24）では Anchor 間の距離が数分で 10〜27cm 変わり、
  これが位置のずれの主な原因だった（静止時の x の SD 5.5 → 1.8cm、1時間のずれ 16 → 2cm）。
  時計のずれ（T_j − R_j(i) の時計の部分）は毎回の受信のまま使う。Anchor 同士の相対周波数が秒単位で ±0.05ppm 揺れるので、長く平滑化すると悪化する
- 基準点: 既知位置との差を順序付きペア (i, j) のバイアス b_ij として平滑化（外れ値 0.5m 以上は無視）。Tag では `Δd_ij − b_ij`。
  基準点は複数置ける（設定の `references`、なければ `reference` 1 つ）。基準点（node_id）ごとに b_ij を学習し、標本数で重みを付けて（1 つの上限 200）合わせたものを Tag の補正に使う。1 つしかなければ以前と同じ
- EKF: 状態 [x, y, vx, vy]、TDoA を1本ずつ。ペアの受信の間の移動も補正。NIS ゲート、`rx_pwr − fp_pwr > 6dB` は NLOS の疑いとして雑音を大きく
- 出力のなめらかさ（`solver.output_lag_s`、既定 0.3 秒）: 出力をその時間だけ遅らせ、そのあとの測定も使って位置を求め直す（固定ラグの RTS スムーザ）。
  EKF は速いロボットに遅れないよう加速度の想定が大きく、止まっていても雑音で動くため（2026-11-27: 実機ログで静止時の 0.2 秒ごとの動き 2.9 → 1.1cm、
  シミュレーションで RMS 9.0 → 6.1cm。`simulator/test_smoothing.py`）。出力の時刻は刻みの時刻のままで、サーバから出るのが 0.3 秒遅れる。
  「止まっているか」を判定して加速度の想定を切り替える方式も試したが、雑音の大きさで振る舞いが変わり、シミュレーションと実機の両方では使えなかった
- Anchor 同士の DS-TWR（非対称型）を Anchor パケットから計算 → 座標・アンテナ遅延の校正（`calib.py`）、移動検知（5cm）
- 校正ページ `/calibration`（`server/calibration.py`、`server/web/calibration.html`）: 上の DS-TWR からアンテナ遅延と座標の解を出し、基準点バイアスの確認・静止点の精度測定・デバッグ表示をまとめる。Anchor 座標は地図のドラッグ・表の入力でも指定できる。校正した・指定した座標は設定ファイルを書き換えず `calibration.json` に保存して上書きに使う
- Anchor の高さは 2.5m（2026-11-28）。人（高さ 1.75m、背の高い人で 2.0m）が Anchor の前に立つと、1.5m では全 Tag からの見通しと Anchor 同士のリンクが遮られ、
  シミュレーションで RMS 31cm・50cm 超の外れ 9%（2.5m では 8cm・0.3%）。2.0m は人の高さ 1.75m ならほぼ足りるが、2.0m の人で 18cm に悪化。3.0m は 2.5m とほぼ同じ。
  Anchor の z は推定されないので実測が要り、Tag の高さの誤差は Anchor 近くで水平の誤差に効きやすい（`simulator/compare_anchor_layout.py`、`simulator/test_people.py`）
- 設定（`simulator/config/server.yaml`）: Anchor・基準点の座標、Tag ごとの antenna_z、solver の各パラメータ

## 5.5 層の分け方（2026-11-28。設計の背景は `docs/UPPER_LAYER.md`）
上の層は、下の層の実装（パケット形式・チップ）を知らない。層の間は小さな型で渡す。
| 層 | ファイル | 入力 → 出力 | 知っていること |
|---|---|---|---|
| L0 無線 | `uwbdrv/`・`rpi-tagd/`・`tab5-anchor/` | 電波 → 時刻つきの生データ（UDP の報告） | チップ・ファーム。ここより下は変えない |
| L1 観測 | `simulator/uwbsim/observation.py` | 報告のバイト列 → `RxEvent`（受信ノード・送信元 Anchor・seq・Anchor の送信時刻・Anchor が聞いた記録・受信電力） | パケット形式（`protocol.py`）。**ここだけ** |
| L2 測定 | `simulator/uwbsim/measure.py` | `RxEvent` → `Measurement`（i, j, 時刻, 距離の差, NLOS の疑い） | クロック比・TDoA3・Anchor 間リンクの補正・距離のオフセット。Anchor の座標は設計上の距離を出すためだけ |
| L3 校正 | `server.py`（基準点バイアス）・`selfcal.py`・`calib.py` | `Measurement` → 補正した TDoA。観測 → Anchor 座標・オフセット | 基準点・DS-TWR |
| L4 推定 | `server.py`（`TagEKF`） | 補正した TDoA → 位置・速度 | 動きのモデル |
| L5 配信 | `server/publish.py`・`live_server.py` | 位置 → UDP・WebSocket・HTTP・画面 | 配信の形式（`docs/API.md`） |

`Server.feed(server_t, bytes)` は L1 のアダプタを通してから `Server.feed_events(info, events)` を呼ぶだけ。観測を直接渡すこともできる。
観測のログ形式（JSON Lines、`observation.report_to_json`）は、バイト列のログ（`raw.log`）と違って無線に依存しない。

### 別の無線（チップ・Anchor のファーム・パケット形式）を使うとき
1. その無線の出力を `ObservedReport`（`ReportInfo` ＋ `RxEvent` の並び）にするアダプタを `observation.py` に 1 つ足す（`decode_report` と同じ形）。
   受信時刻は受信ノードの時計の tick（40bit）、Anchor の送信時刻 `tx_ts` と「聞いた記録」`rx` は Anchor 自身の時計の tick で入れる
2. 時計の周波数・1 tick の長さが違うなら、`protocol.py` の `TICK_HZ`・`TICK_S` と、40bit の幅（`TS_MASK`）を無線に合わせる
3. 上の層は変えない。`simulator/test_layers.py` の golden は今の無線の結果なので、新しい無線用の golden を別に作る

## 6. シミュレーションでの精度（60秒、Tag 10台、5Hz。`run_sim.py --compare`、2026-11-27 リンクの偏りの補正・出力の遅れ 0.3 秒あり）
「補正」は基準点補正。かっこ内は出力を遅らせない（`output_lag_s: 0`）とき。
| 条件 | RMS | 95% |
|---|---|---|
| Anchor 6台・補正あり | 3.8cm（6.4cm） | 6.4cm（10.6cm） |
| Anchor 4台・補正あり | 6.2cm（9.9cm） | 11.5cm（18.1cm） |
| Anchor 4台・補正なし | 7.7cm（10.8cm） | 13.3cm（19.0cm） |
| 6台・補正あり・NLOS なし | 2.6cm（4.6cm） | 4.6cm（8.0cm） |
誤差の大きなスパイクは他のロボットによる遮蔽（NLOS）。構造物の高さ、NLOS のバイアス（平均 40cm）は仮の値。

## 7. 設定の置き場所
| 設定 | 場所 |
|---|---|
| Anchor（ID、アンテナ遅延、プリアンブルコード、cfg_ver） | 各 Tab5 の NVS（USB コンソール `set` / 画面の SETTINGS） |
| Tag・基準点（種別、ID、サーバ、ピン） | 各 RPi の `/etc/uwb-tagd.conf` |
| 測位（座標、Tag の高さ、solver） | サーバの YAML のみ |
