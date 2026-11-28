# UWB TDoA 測位シミュレータ

CoRE向けUWB測位システム（ダウンリンクTDoA＋サーバで位置計算）のシミュレータです。
`design/packet-spec.md` v0.2 のバイト列をそのまま作り、サーバ側の計算を検証します。

## 構成
```
uwbsim/protocol.py   UWBフレーム・Anchorパケット・UDP報告のエンコード/デコード（実機と共通にできる）
uwbsim/sim.py        物理シミュレータ（真値の世界）→ サーバが受信するUDPのバイト列を生成
uwbsim/server.py     測位サーバ（UDPのバイト列だけを入力に位置を推定）→ 実機でも使える
uwbsim/calib.py      Anchor同士のDS-TWRによるAnchor座標の校正
run_sim.py           実行・評価・グラフ出力
config/server.yaml   サーバの設定（Anchor座標、基準点、Tagの高さ、ソルバのパラメータ）
config/scenario.yaml シミュレーション条件（雑音、NLOS、構造物、ロボットの動き）
```

## 使い方
```bash
pip install numpy matplotlib pyyaml
python run_sim.py              # 1回実行 → out/ にログ・グラフ・summary.txt
python run_sim.py --compare    # Anchor 4台/6台 × 基準点補正あり/なし ＋ NLOSなし を比較
python run_sim.py --replay out/raw.log   # 保存した生データログをサーバで再生
python run_sim.py --calibrate out/raw.log   # ログからAnchor座標を校正 → out/server_calibrated.yaml
python compare_anchor_layout.py   # Anchor の高さ（1.5〜3.0m）× 配置（四隅 / ＋中央 / ＋長辺中央2台）× 人あり・なし を比較（約1分）
```
`out/raw.log` は「サーバが受信したUDPの生バイト列＋受信時刻」で、実機のサーバでも同じ形式でログを取れば `--replay` で再生できます。

## モデル化しているもの
- フィールドのまわりに立つ・歩く人（`scenario.yaml` の `nlos.people`。円柱で高さ 1.75m・半径 0.25m。Anchor から Tag への見通しと、Anchor 同士の見通しを遮る。省略すると人なしで、これまでの結果と 1 バイトも変わらない。`test_people.py`）
- 各ノードのクロック（初期オフセット、±10ppm程度の周波数ずれ、ランダムウォーク）、40bitタイムスタンプの一周
- 遅延送信の量子化（512tick）、アンテナ遅延の校正残差（サーバは知らない）
- マスター（Anchor 0）基準のTDMAスロット同期
- Anchor座標の測量誤差、Tagの高さの測定誤差
- NLOS：他ロボットの胴体・構造物（⑥⑦、高さは仮の値）で経路が遮られると、正のバイアス、第1到来波電力の低下、取りこぼし増加
- UWBの取りこぼし、UDPの欠落・遅延

## サーバの処理
1. UDP報告をデコードし、Anchorパケットの重複と状態（sync_lost、cfg_ver）を監視
2. ノード×Anchorごとにクロック比 α を推定
3. 直前に受信したAnchor i と今回の j で TDoA を計算（TDoA3方式）
4. 基準点：順序付きペア (i, j) ごとのバイアスを推定 ／ Tag：バイアスを差し引く
5. EKF（状態 [x, y, vx, vy]）にTDoAを1本ずつ入れる。ペアの2回の受信の間にロボットが動いた分も観測モデルで補正。NISゲートで外れ値を棄却し、NLOSの疑いがある測定は雑音を大きく見積もる
6. Tagのローカル時刻で5Hzに刻んで出力

## 検証
- 雑音・誤差を全部0にして静止させると、誤差は約1mm（計算式とクロック補正が正しいことの確認）
- 雑音0でも動いている場合は約1.5cm（等速モデルのEKFが加減速に追いつく遅れ）

## Anchor座標の校正（Anchor間DS-TWR）
Anchorパケットには自分の送信時刻と他のAnchorからの受信時刻が両方入っているので、
サーバはAnchor同士の非対称DS-TWRを外から計算できます（Anchor側の追加実装は不要）。
ペアごとの距離の中央値から、「座標（x, y）＋アンテナ遅延 δ」を、測量値を事前分布にした
重み付き最小二乗で解きます（高さは固定）。

運用の流れ（案）
1. Anchorを設置し、巻尺などで座標を測る（±10cm程度でよい）→ `server.yaml`
2. Anchorと基準点（またはTag1台）の電源を入れて1〜2分ログを取る
   （Anchorにはネットワークがないので、DS-TWRのデータは基準点・Tag経由でサーバに届く）
3. `python run_sim.py --calibrate <ログ>` → `server_calibrated.yaml` を本番の設定にする

シミュレーション（Anchor座標の測量誤差10cm）では、校正なし RMS 12.7cm → 校正あり 7.1cm で、
測量誤差2cmの場合（7.7cm）と同等まで戻りました。DS-TWRの距離自体は、平均すると誤差数mmです。
