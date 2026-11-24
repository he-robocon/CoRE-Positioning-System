# tab5-anchor — Anchor（M5Stack Tab5 ＋ Stamp UWB）のファームウェア

ESP-IDF v5.4 以降、ターゲット ESP32-P4。ドライバはリポジトリ直下の `uwbdrv/`（自作）を使います。

## 動作（packet-spec v0.2.1 の 2章・4章）
- **マスター（ID 0）**: 自分のクロックで 50ms ごとに送信する
- **それ以外**: マスターのパケットを受信した時刻 R から、`R + (自分のID − マスターのID) × 4ms` に送信する
  （チップの遅延送信を使うので、送信時刻はホストの処理時間に左右されない）
- 送信していない間は常に受信し、ほかのAnchorのパケットの受信時刻を記録して、自分のパケットに入れる
- 送信の 1.5ms 前に受信を止めて送信を予約し、送信が終わったらすぐ受信に戻る
- **マスターが見えなくなったら**、(3 + 自分のID) スーパーフレーム後に自分がマスターになる。
  より小さいIDのマスターが見えたら譲る（Anchor 0 が復帰すれば、Anchor 0 に戻る）
- Anchorにネットワークはない。状態は、パケットの flags（マスター・同期外れ）と cfg_ver で、Tag経由でサーバに伝わる

## 配線（仮のピンアサイン、M5-Bus。`idf.py menuconfig` → UWB Anchor で変更できる）
| Stamp UWB | Tab5 | M5-Bus のピン |
|---|---|---|
| MOSI | G18 | 7 |
| MISO | G19 | 9 |
| CLK | G5 | 11 |
| CSn | G16（仮） | 2 |
| IRQ | G17（仮） | 4 |
| RSTn | G45（仮） | 8 |
| WAKEUP | G47（仮） | 23 |
| 電源 | 5V（28）→ 高PSRR LDO → 3.3V | |
| GND | GND（1, 3, 5） | |

- **M5-Bus の 5V は EXT5V_EN で切り替わる**。出ていない場合はテスターで確認し、BSP 側で有効にする必要がある（未確認）
- Stamp UWB のモジュールはポールの先端（1.5m）に置き、Tab5 本体（画面・バッテリー）から離す

## ビルドと書き込み
```bash
. $IDF_PATH/export.sh
idf.py set-target esp32p4
idf.py build flash monitor
```
- 画面ありのビルドは、部品レジストリから `espressif/m5stack_tab5`（BSP・LVGL）を取得します（初回はネット接続が必要）
- 画面なしでビルドする場合:
  ```bash
  IDF_COMPONENT_MANAGER=0 idf.py -DANCHOR_NO_UI=1 build
  ```

## 設定（NVS に保存。初回は menuconfig の初期値）
USB のシリアルコンソール（`idf.py monitor`）で操作します。
```
anchor> show                 設定と状態
anchor> stats                送受信の統計（Anchorごとの受信レート・電力）
anchor> set id 2             ID を変更（0〜11）
anchor> set tx_ant 16400     送信アンテナ遅延（校正値）
anchor> set rx_ant 16400     受信アンテナ遅延
anchor> set code 9           プリアンブルコード（全ノード共通）
anchor> save                 保存して再起動
```
画面ありのビルドでは、画面の「ID −／ID ＋」と「SAVE & REBOOT」でも ID を変えられます。

### 画面（横長 1280×720）
CoRE の大会ツール（Auto Referee・審判パネル・フィールドビュー）に合わせたデザインで、表示は英語です。
実際の LVGL 9.2 で描画した画像（`make -C test ui LVGL_DIR=...` で再生成できる。Tab5 実機の写真ではない）:

![画面](docs/ui_all.png)

- **ヘッダ**: `UWB ANCHOR  NODE A2` と状態チップ（`MASTER`/`SLAVE`、`SYNC OK`/`SEARCHING`、`UWB ONLINE`/`UWB ERROR`）。下のラインが状態色で光る
- **FIELD（左）**: 12m×8m のフィールド図に Anchor を ID の想定位置で表示。自分（`YOU`）はオレンジで光り、
  受信中の相手へ線を引く（弱いと赤）。ノードの色は `LINKED` 緑、`WEAK` 黄、`NO SIGNAL` 灰
- **バナー**: `SYNCED TO A0` / `RUNNING AS MASTER` / `SEARCHING FOR MASTER...` / `UWB ERROR / ...`
- **指標**: `TX RATE`・`LATE TX`・`RX ERRORS`。問題があるタイルは黄色で塗る
- **NEIGHBORS**: 1台ずつ、受信レート（枠の色で良し悪し）と電波の強さ（4本）、マスターには `MASTER`。5台まで1画面に収まる
- **SETTINGS**: 右下のボタンで開く。Anchor ID を − / ＋ で選び、`SAVE & REBOOT`

フォントは Montserrat（SIL OFL）の Medium / SemiBold / Bold を LVGL 形式にしたもの（`components/anchor_ui/fonts/`、
生成は `fonts/gen_fonts.py`）。Tab5 のパネルは縦長なので、LVGL のソフトウェア回転で 90° 回して横長にしています
（menuconfig → UWB Anchor 画面）。

画面とログ（5秒ごと）には、役割（MASTER/slave）、同期の状態、送信レート、間に合わなかった回数、
Anchorごとの受信レートと第1到来波の電力が出ます。

## ホストPCでの検証（実機なし）
```bash
make -C test        # 4台分のファームのコアを、クロックのずれ・電波の伝搬つきで同時に動かす
```
`test/sim_anchors.c` は、本物の `anchor_core.c` と `uwbdrv` を4台分、モックのチップ上で動かします。
Tag と基準点の受信データを uwb-tagd と同じ形式で書き出し、`simulator/` の測位サーバで再生して評価します。

2026-11-24 の結果（雑音なし、30秒、途中でマスターを8秒間止めて復帰）:
- 送信時刻が 4ms のスロットに乗っている（ずれは 99% で 0.4µs 以内）
- マスター停止中は Anchor 1 が引き継ぎ、Anchor 0 の復帰後に戻る。送信の遅れ・見送りは 0 回
- Tag の位置誤差は 3か所とも最大 4mm（雑音なしなので、計算と時刻の扱いが正しいことの確認）
- Anchor間 DS-TWR の距離は、6ペアすべて真値との差 0.5mm 以内

## 構成
```
main/anchor_core.c   Anchor の動作（プラットフォームに依存しない。ホストでテストできる）
main/uwb_hal_esp.c   SPI・GPIO・IRQ（ESP-IDF）
main/settings.c      設定の保存（NVS）
main/console_cmds.c  シリアルコンソール
main/main.c          タスク（UWB: コア1・高優先度、統計: 1秒ごと）
components/anchor_ui 画面（anchor_ui_view.c: 表示、anchor_ui.c: BSP とのつなぎ）。ない場合は何も表示しない
components/uwbdrv    リポジトリ直下の uwbdrv を取り込む
test/                ホストPCでの複数台シミュレーション
```

## 未確認・注意
- **実機では未確認**（ドライバ・ファームとも）。画面なしのビルドは ESP-IDF v5.4.2 で警告なしで通ることを確認済み
- 画面の表示部分（`anchor_ui_view.c`）とフォントは LVGL 9.2 でビルド・描画を確認済み。
  **BSP とつなぐ部分（`anchor_ui.c`、横長への回転を含む）と、画面ありの ESP-IDF ビルドは未確認**
  （作業環境から部品レジストリに接続できなかったため）。回転の向きが逆なら menuconfig で 270° にする
- 仮のピン（CS・IRQ・RST・WAKEUP）は、回路図で他の機能と衝突しないか確認してから確定する
- 送信電力はチップの既定値のまま
