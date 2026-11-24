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
- 基準点: 既知位置との差を順序付きペア (i, j) のバイアス b_ij として平滑化（外れ値 0.5m 以上は無視）。Tag では `Δd_ij − b_ij`
- EKF: 状態 [x, y, vx, vy]、TDoA を1本ずつ。ペアの受信の間の移動も補正。NIS ゲート、`rx_pwr − fp_pwr > 6dB` は NLOS の疑いとして雑音を大きく
- Anchor 同士の DS-TWR（非対称型）を Anchor パケットから計算 → 座標・アンテナ遅延の校正（`calib.py`）、移動検知（5cm）
- 設定（`simulator/config/server.yaml`）: Anchor・基準点の座標、Tag ごとの antenna_z、solver の各パラメータ

## 6. シミュレーションでの精度（60秒、Tag 10台、5Hz）
| 条件 | RMS | 95% |
|---|---|---|
| Anchor 6台・補正あり | 7.7cm | 12.2cm |
| Anchor 4台・補正あり | 10.6cm | 20.5cm |
| Anchor 4台・補正なし | 15.6cm | 26.4cm |
| 6台・補正あり・NLOS なし | 4.5cm | 7.8cm |
誤差の大きなスパイクは他のロボットによる遮蔽（NLOS）。構造物の高さ、NLOS のバイアス（平均 40cm）は仮の値。

## 7. 設定の置き場所
| 設定 | 場所 |
|---|---|
| Anchor（ID、アンテナ遅延、プリアンブルコード、cfg_ver） | 各 Tab5 の NVS（USB コンソール `set` / 画面の SETTINGS） |
| Tag・基準点（種別、ID、サーバ、ピン） | 各 RPi の `/etc/uwb-tagd.conf` |
| 測位（座標、Tag の高さ、solver） | サーバの YAML のみ |
