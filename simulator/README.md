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

## 測位計算の評価と調整（`tune.py`）
測位計算（`uwbsim/server.py`、`config/server.yaml` の `solver`）を変えたときに、たまたま良い seed を見ないよう、複数の seed で測る。
```bash
python3 tune.py                         # seed 1〜5 で、Anchor 4 台・6 台（補正あり）を並列に測る。目標を満たさないと終了コード 1（--check）
python3 tune.py --seeds 1,2,3,4,5,6,7,8 --no-ref     # 補正なしも
python3 tune.py --set solver.nis_gate=9.0 --set solver.output_lag_s=0.2    # 設定を一時的に変えて試す
```
目標（T03）と結果（2026-12-02、seed 1〜8 の平均）:
| | 目標 | 結果 |
|---|---|---|
| Anchor 4 台・補正あり RMS | 10 cm 未満 | **7.0 cm**（最悪の seed 8.7 cm） |
| Anchor 4 台・補正あり 95 % | 15 cm 未満 | **11.5 cm** |
| Anchor 6 台・補正あり RMS | 7.7 cm 以下 | **5.2 cm**（最悪の seed 6.6 cm） |
| 出力率 | 99 % 以上 | 100 % |

目標はすでに満たしていたので、**測位の計算は今回は変えていない**。目標を満たすまでに効いたこと・効かなかったことは、すでにあるものを記録する:
| 試したこと | 結果 |
|---|---|
| 出力のなめらか化（固定ラグの RTS スムーザ、`output_lag_s` 0.3 秒） | **効いた**: RMS 9.0 → 6.1 cm（シミュレーション）、実機ログで静止時の 0.2 秒ごとの動き 2.9 → 1.1 cm。出力は 0.3 秒遅れる |
| Anchor 間リンクの偏りの補正（DS-TWR、`link_correction`） | **効いた**: 実機の机の上の試験で、静止時の x の SD 5.5 → 1.8 cm |
| Anchor の高さ 1.5 m → 2.5 m | **効いた**: 人が前に立つと RMS 31 cm・50 cm 超の外れ 9 % → 8 cm・0.3 %（`compare_anchor_layout.py`） |
| 「止まっているか」で加速度の想定を切り替える | **効かなかった**: 雑音の大きさで振る舞いが変わり、シミュレーションと実機の両方では使えなかった |
| 地図（構造物）で遮られると予想した測定の雑音を大きくする（`map_nlos_sigma_scale`） | **効かなかった**: `nlos_sigma_scale` を 4 → 8 にするだけで同じ精度（実フィールドのログで確かめるまで使わない） |

**評価の不具合を 1 つ直した**: seed 8 の Anchor 6 台で、Tag 1 台が丸ごと外れた（RMS 127 cm、最大 9.7 m、出力率 97 %）ように見えたが、測位の不具合ではなかった。
サーバが見る Tag の時刻は 40bit のタイムスタンプで、約 17.207 秒（2^40 tick）で一周する。その Tag の時計の初期値が一周の直前に当たり、サーバの時刻と真値の時刻が 1 周期ずれていた。
`run_sim.py` の `align_wrap()` が、一周の整数倍（k = -3…3）を真値との誤差が最小になるようにずらしてから比べる（直したあとの seed 8 は 5.5 cm）。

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
