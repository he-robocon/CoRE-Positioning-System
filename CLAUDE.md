# CLAUDE.md — CoRE-Positioning-System

CoRE（ロボット競技）用の UWB 位置測位システム。ダウンリンク TDoA ＋ 基準点補正、位置の計算は測位サーバ。
設計の要点は `docs/ARCHITECTURE.md`、作業の仕様書は `docs/tasks/`、実機の状況は `fieldtest/BRINGUP_CHECKLIST.md`。

## 構成
| ディレクトリ | 言語 | 内容 |
|---|---|---|
| `uwbdrv/` | C | Stamp UWB（QM33120W = DW3720 系）と DW3000 の自作ドライバ。DEV_ID でレジスタの場所を切り替える。RPi と Tab5 で共通。`test/` にモックチップ |
| `rpi-tagd/` | C | RPi のデーモン `uwb-tagd`（受信 → UDP 報告）と試験ツール `uwb-probe`（id / init / check / rx / tx） |
| `tab5-anchor/` | C (ESP-IDF 5.4.4, esp32p4) | Anchor ファーム。`main/anchor_core.c` がハード非依存の中核。`components/anchor_ui/` は LVGL 9.2 の画面 |
| `simulator/` | Python | 物理シミュレータ（`uwbsim/sim.py`）と測位計算（`uwbsim/server.py`）、パケット（`uwbsim/protocol.py`）、校正（`uwbsim/calib.py`） |
| `server/` | Python | リアルタイム測位サーバ（UDP 47100 → 計算 → HTTP 8080 のダッシュボード・SSE・ログ）。`/calibration` は校正ページ（アンテナ遅延・Anchor 座標・基準点バイアス・静止点の精度・デバッグ。計算は `calibration.py`） |
| `fieldtest/` | Python | 実機試験の手順書とツール（アンテナ遅延の校正、静止点の評価、マーカー） |
| `scripts/test_all.sh` | bash | 実機なしで回せるテストを全部実行（約40秒） |

## コマンド
```bash
./scripts/test_all.sh                     # 全テスト。作業の最後に必ず通す
make -C rpi-tagd all test                 # ドライバのモックテスト＋uwb-probe check の判定テスト
make -C tab5-anchor/test run              # Anchor 4台をホストで同時に動かす
(cd simulator && python3 run_sim.py)      # 60秒のシミュレーション → simulator/out/
python3 server/test_live.py simulator/out/raw.log
python3 server/test_calib.py               # 校正ページ（実機なし）
python3 fieldtest/test_fieldtest.py
python3 server/live_server.py --replay simulator/out/raw.log   # ダッシュボードを実機なしで見る
(cd tab5-anchor && idf.py set-target esp32p4 && idf.py build)  # ESP-IDF v5.4.4 環境で（v5.4.2 では画面ありが通らない）
```
Python の依存: numpy, pyyaml, matplotlib（`simulator/requirements.txt`）。C は gcc のみ（外部ライブラリなし）。

## 決まっていること（変えるときはユーザーに確認）
- **ダウンリンク TDoA**: 送信するのは Anchor だけ。Tag と基準点は受信して生データを UDP で送るだけ。位置はサーバで計算（ロボットは位置を使わない）
- Anchor（Tab5）にはネットワークがない。状態は Anchor パケットの flags / cfg_ver を Tag 経由で監視する
- **UDP のみ**（MQTT は使わない）。Tag の RPi は 6GHz 帯 Wi-Fi
- PHY: Ch9、64MHz PRF、プリアンブル 128、PAC 8、6.8Mbps。スーパーフレーム 50ms（20Hz）、スロット 4ms × Anchor ID
- 基準点補正は順序付きペア (i, j) ごとのバイアス b_ij
- Anchor 座標・アンテナ遅延の校正は Anchor 同士の DS-TWR（サーバが Anchor パケットから外部計算）
- フィールド 12 × 8 m、Anchor は四隅・高さ 1.5m、基準点はフィールド外。Tag の高さはサーバの設定で Tag ごとに持つ

## パケット形式の変更
形式は 3か所で同じ実装を持つ。変えるときは全部そろえ、`docs/ARCHITECTURE.md` の表も直す:
`simulator/uwbsim/protocol.py`、`rpi-tagd/src/report.[ch]`、`tab5-anchor/main/anchor_core.c`（Anchor パケット）。

## 実機の状況（2026-11-24）
- ハードは完成済み: **Anchor 4台、UWB 付き RPi 1台**（増設の予定なし）。ただし開発環境から実機に触れない時期がある
- **ドライバ・ファームは実機で未確認**。未確認の値: OTP の有無、受信電力の式（A=121.7）、送信電力、距離・時刻の精度（DS-TWR・TDoA）。Tab5 実機（2026-11-24、2台）: Anchor 間の受信 20Hz・エラー 0、画面あり・横向き OK、M5-Bus 5V はファームで EXT5V_EN を入れて解決、DEV_ID=0xDECA0314（QM33120 = DW3720 系。DW3000 とレジスタ配置が違うのでドライバで切り替え。`uwbdrv/README.md`）、遅延送信 20Hz・late 0
- RPi 実機（core-rpi10、Pi 5 + Ubuntu 24.04、有線 LAN で `ssh core@10.42.0.51`、2026-11-24）: `uwb-probe check` で Tab5 1台からの受信（20Hz・エラー 0）と IRQ を確認し、`uwb-tagd` から PC への UDP 報告も欠けなし。ヘッダの GPIO は `/dev/gpiochip4`。`config.txt` に `dtoverlay=spi0-1cs` を追加済み。同じ RPi で `core-aref-gateway` が GPIO23（DOWN）・24（HALT）を使っている（触らない）
- ピン: Tab5 は Stamp UWB 基板の回路図から決めた値（Kconfig。`tab5-anchor/README.md` の配線の表）。RPi は HAT の回路図から読んだ値（`rpi-tagd/README.md` の配線の表。ヘッダ記号のピン番号が奇数・偶数入れ替わっていると読んだので、テスターで確認が必要）
- 実機がないときは、シミュレータ・疑似無線（`radio = fake`）・モックチップ・ログ再生で確かめる。実機で確かめるべきことは、推測で値を決めずに TODO とチェックリストに残す

## 書き方の約束
- コメント・ドキュメント・コミットメッセージは **日本語**（平易な言葉で。略語や専門用語には説明を添える）
- **画面に出る文字（Tab5 の UI、ダッシュボード）と、新しく作るコマンドの出力は英語**。ただし校正ページ（`/calibration`）は、ユーザーの希望で日本語
- 単位: 内部は m・s・tick（1tick = 1/(128×499.2MHz) ≒ 15.65ps）。表示は mm / cm
- テストを追加してから直す。実機なしで確かめられる形（ハード依存の部分と判定・計算の部分を分ける）にする
- 生成物（`simulator/out/`、`server/logs/`、ビルド結果）はコミットしない（`.gitignore` 済み）
- 秘密情報（Wi-Fi のパスワードなど）はコミットしない。例は `*.example` にする
