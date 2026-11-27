# tab5-anchor — Anchor（M5Stack Tab5 ＋ Stamp UWB）のファームウェア

ESP-IDF **v5.4.4**、ターゲット ESP32-P4。ドライバはリポジトリ直下の `uwbdrv/`（自作）を使います。

## 動作（packet-spec v0.2.1 の 2章・4章）
- **マスター（ID 0）**: 自分のクロックで 50ms ごとに送信する。起動後 2スーパーフレーム（100ms）は聞くだけにし、
  その間に別のマスター（ほかの Anchor が引き継いでいる）が聞こえたら、そのスロットにそろえてマスターに戻る
- **それ以外**: マスターのパケットを受信した時刻 R から、`R + (自分のID − マスターのID) × 4ms` に送信する
  （チップの遅延送信を使うので、送信時刻はホストの処理時間に左右されない）
- 送信していない間は常に受信し、ほかのAnchorのパケットの受信時刻を記録して、自分のパケットに入れる
- 送信の 1.5ms 前に受信を止めて送信を予約し、送信が終わったらすぐ受信に戻る
- **マスターが見えなくなったら**、(3 + 自分のID) スーパーフレーム後に自分がマスターになる。
  より小さいIDのマスターが見えたら譲る（Anchor 0 が復帰すれば、Anchor 0 に戻る）。
  マスターが自分より大きい ID のマスターを聞いたときは、相手のスロットにそろえ直す（相手が聞けるようにして譲らせる）。
  そろえないと、2台のマスターの送信が重なったとき、送信中は受信を止めているのでお互いが聞こえず、
  譲り合いが起きない（2026-11-24 実機で一度、再起動した Anchor 0 が約8秒 Anchor 1 を受信できなかった）
- Anchorにネットワークはない。状態は、パケットの flags（マスター・同期外れ）と cfg_ver で、Tag経由でサーバに伝わる

## 配線（M5-Bus。`idf.py menuconfig` → UWB Anchor で変更できる）
Stamp UWB 基板の回路図（2026-11-24）と、M5Stack 公式の Tab5 M5-Bus 表（https://docs.m5stack.com/en/core/Tab5 の PinMap）から決めた。
**回路図の J1 の番号は M5-Bus と奇数・偶数が入れ替わっている**（回路図で GND が 2・4・6、+5V が 27、VDD が 11。
M5-Bus では GND が 1・3・5、5V が 28、3.3V が 12）。下の表は M5-Bus の番号。

| Stamp UWB | Tab5 | M5-Bus のピン | 回路図 J1 |
|---|---|---|---|
| MOSI | G18 | 7 | 8 |
| MISO | G19 | 9 | 10 |
| CLK | G5 | 11 | 12 |
| CSn | G45 | 8 | 7 |
| RSTn | G4 | 20 | 19 |
| WAKEUP | G48 | 22 | 21 |
| IRQ | G35 | 24 | 23 |
| GP7 | G51 | 26 | 25（ファームでは使っていない） |
| 電源 | 5V → RT9080-33GJ5（LDO）→ 3.3V | 28 | 27 |
| VDD | 3V3 | 12 | 11 |
| GND | GND | 1, 3, 5 | 2, 4, 6 |

- RSTn は基板に 10kΩ のプルアップとリセットスイッチがある。ファームは Low を出したあと入力に戻す（High は出さない）
- M5-Bus の HVIN（25・27・29）は J1 の 26・28・30 にあたり、何もつないでいない
- **G35 は ESP32-P4 のストラッピングピン**（起動時の電圧で起動モードが決まる。IDF の GPIO の文書）。
  電源を入れた瞬間に IRQ が Low に引かれると、書き込み待ちのモードで起動する恐れがある（実機で要確認）

- **M5-Bus の 5V は EXT5V_EN で切り替わる**。BSP には 5V を入れる関数がない（下の「未確認・注意」）。実機で必ずテスターで確認する
- Stamp UWB のモジュールはポールの先端（1.5m）に置き、Tab5 本体（画面・バッテリー）から離す

## ESP-IDF の入れ方（v5.4.4）
```bash
sudo apt install git wget flex bison gperf python3 python3-pip python3-venv cmake ninja-build ccache libffi-dev libssl-dev dfu-util libusb-1.0-0
mkdir -p ~/esp && cd ~/esp
git clone -b v5.4.4 --recursive --shallow-submodules --depth 1 https://github.com/espressif/esp-idf.git esp-idf
cd esp-idf && ./install.sh esp32p4      # ツール一式（約 1GB）を ~/.espressif に入れる
. ~/esp/esp-idf/export.sh                # 端末を開くたびに実行する（IDF_PATH と idf.py が使えるようになる）
idf.py --version                         # ESP-IDF v5.4.4 と出ること
```
- **v5.4.2 では画面ありのビルドが通らない**。BSP が使う `espressif/usb`（USB ホストの部品）が、
  v5.4.3 で追加された USB の関数（`usb_dwc_hal_set_fifo_config` など）を呼ぶため（2026-11-24 に確認）。
  画面なしのビルドは v5.4.2 でも通る
- 書き込みに USB を使うので、Linux では `sudo usermod -aG dialout $USER`（再ログインが必要）
- `export.sh` を読んだ端末では Python が ESP-IDF 専用の環境（numpy なし）に切り替わるので、
  `./scripts/test_all.sh` は別の端末で実行する

## ビルドと書き込み
```bash
. ~/esp/esp-idf/export.sh
cd tab5-anchor
idf.py set-target esp32p4
idf.py build flash monitor
```
- 画面ありのビルドは、部品レジストリから `espressif/m5stack_tab5`（BSP）・LVGL などを取得します（初回はネット接続が必要）。
  取得する版は `dependencies.lock` で固定してある。版を上げるときは下の「部品の版」を読んでから
- 画面なしでビルドする場合（画面ありと sdkconfig が混ざらないよう、別のフォルダを使う）:
  ```bash
  IDF_COMPONENT_MANAGER=0 idf.py -B build_noui -DSDKCONFIG=build_noui/sdkconfig -DANCHOR_NO_UI=1 build
  ```
- アプリ領域は 1.5MB（`sdkconfig.defaults` の `PARTITION_TABLE_SINGLE_APP_LARGE`）。
  画面ありは約 990KB で、標準の 1MB では残りが 58KB しかなかったため。NVS の位置（0x9000）は標準と同じ
- LVGL の設定（標準フォント）は `sdkconfig.defaults.ui` にあり、画面ありのときだけ読む

### 部品の版（`components/anchor_ui/idf_component.yml`）
| 部品 | 版 | 固定する理由 |
|---|---|---|
| `espressif/m5stack_tab5`（BSP） | 1.3.3 | `^1.3` の最新。新しい版の Tab5（ST7123 パネル）にも対応している |
| `lvgl/lvgl` | 9.2.2（`~9.2.2`） | 画面とフォントは LVGL 9.2 で書いて描画を確かめた。固定しないと 9.6 が入り、`lv_text_get_width` がなくてビルドが止まる |
| `espressif/esp_lvgl_port` | 2.7.2（`~2.7.2`） | 2.8.0 以降は LVGL 9.3 以降にしかない `LV_COLOR_FORMAT_RGB565_SWAPPED` を使うため、LVGL 9.2 と組めない |

LVGL を 9.3 以降に上げるときは、`anchor_ui_view.c` を直し、`test/` の描画確認（`make -C test ui`）も同じ版でやり直す。
描画確認には、ESP-IDF が取得した LVGL のソースを使える: `make -C test ui LVGL_DIR=$PWD/managed_components/lvgl__lvgl`
（`tab5-anchor/` の下で `idf.py set-target esp32p4` を一度実行してあること。画像は `test/out/` に出る）。

## 設定（NVS に保存。初回は menuconfig の初期値）
USB のシリアルコンソール（`idf.py monitor`）で操作します。
```
anchor> show                 設定と状態（ファームのバージョン、再起動の理由、稼働時間、UWB の再初期化回数）
anchor> stats                送受信の統計、タイムスタンプ、Anchor ごとの受信レート・シーケンス・電力、メモリ
anchor> set id 2             ID を変更（0〜11）
anchor> set tx_ant 16400     送信アンテナ遅延（校正値）
anchor> set rx_ant 16400     受信アンテナ遅延
anchor> set code 9           プリアンブルコード（全ノード共通）
anchor> save                 保存して再起動
anchor> cal                  Anchor 同士の距離と、アンテナ遅延の校正の結果（cal reset: 集め直す、cal apply: このノードに適用して再起動）
anchor> reboot               保存せずに再起動
anchor> chipreset            UWB チップをハードリセットする（自動復旧の確認用。3〜4秒後に再初期化される）
```
コンソールとログの文字は英語です（画面のログページが ASCII だけのフォントのため）。
画面ありのビルドでは、画面の「ID −／ID ＋」と「SAVE & REBOOT」でも ID を変えられます。

### 画面（横長 1280×720）
CoRE の大会ツール（Auto Referee・審判パネル・フィールドビュー）に合わせたデザインで、表示は英語です。
実際の LVGL 9.2 で描画した画像（`make -C test ui LVGL_DIR=...` で再生成できる。Tab5 実機の写真ではない）:

![画面](docs/ui_all.png)

- **ヘッダ**: `UWB ANCHOR  NODE A2`、**バッテリー**（アイコン・残量の目安・電圧。下の「バッテリー」）、状態チップ（`MASTER`/`SLAVE`、`SYNC OK`/`SEARCHING`、`UWB ONLINE`/`UWB ERROR`）。下のラインが状態色で光る
- **FIELD（左）**: 12m×8m のフィールド図に Anchor を ID の想定位置で表示。自分（`YOU`）はオレンジで光り、
  受信中の相手へ線を引く（弱いと赤）。ノードの色は `LINKED` 緑、`WEAK` 黄、`NO SIGNAL` 灰
- **バナー**: `SYNCED TO A0` / `RUNNING AS MASTER` / `SEARCHING FOR MASTER...` / `UWB ERROR / ...`
- **指標**: `TX RATE`・`LATE TX`・`RX ERRORS`。問題があるタイルは黄色で塗る
- **NEIGHBORS**: 1台ずつ、受信レート（枠の色で良し悪し）と電波の強さ（4本）、マスターには `MASTER`。5台まで1画面に収まる
- **SETTINGS**: 右下のボタンで開く。Anchor ID を − / ＋ で選び、`SAVE & REBOOT`
- **フッタ**: 稼働時間（`UP`）、ファームのバージョン（`FW`）、`DEV_ID`。右のボタンで `MAIN` / `DETAILS` / `LOG` / `CAL` / `SETTINGS` を切り替える

#### バッテリー
Tab5 の電源の監視用 IC **INA226**（内部 I2C の 0x41、G31/G32。M5Stack 公式の Tab5 PinMap）を 1 秒ごとに読む（`main/board_power.c`）。
- 電圧（バス電圧、1.25 mV/LSB）から、**残量の目安** `%` を出す。M5Stack 公式の「満充電 8.23V、遮断 6.0V（NP-F550、7.4V・2000mAh）」の間を
  **直線で割っただけ**の目安（`main/battery.h`、テストは `make -C test battery`）。リチウムイオンの放電曲線とは違い、負荷や充電中は電圧が動くので、
  正確な残量ではなく「減ってきたことに気づく」ための表示。黄色は 6.8V 未満（約 35%）、赤は 6.4V 未満（約 18%）
- **シャント電圧**（µV、符号つき）も出す。シャント抵抗の値と、符号が充電か放電かは資料にないので、電流 [mA] には直していない
- 起動時に INA226 の ID（0x5449）を確かめる。読めないとき、ヘッダは `BAT --`、ログに警告（変わったときだけ）。画面なしのビルドでも読める（ログとコンソール）
- **TIMESTAMPS（左）**: Anchor ID 0〜11 の行ごとに、受信レート・シーケンス番号・**タイムスタンプ**・最後に受信してからの経過・電波（第1到来波 `FP`、受信の合計 `RX`）。
  自分の行（`YOU`）は最後に送信した時刻。タイムスタンプはチップの時刻（40bit の tick、16進と秒の両方。
  1 tick = 15.65 ps で、17.2 秒で一周する）。経過が 100 ms を超えると黄色
- **THIS NODE（右）**: 稼働時間、バッテリーの電圧と残量の目安、バッテリーのシャント電圧、再起動の理由、コード・設定の版、アンテナ遅延、チップの現在時刻、
  最後の送信時刻と**送信時刻の誤差**（予定との差。0 が正しい）、送信・受信のカウンタ、マスター交代、UWB の再初期化の回数、
  処理の最長時間、メモリの空き。問題の数が増えると黄色

#### LOG ページ
ファームのログ（`ESP_LOG`）の直近 22 行。各行の `(1234)` が起動からのミリ秒（タイムスタンプ）。
`E` は赤、`W` は黄。1 秒ごとに更新。USB シリアルにも同じ内容が出る。ASCII 以外の文字は `?` になる

フォントは Montserrat（SIL OFL）の Medium / SemiBold / Bold を LVGL 形式にしたもの（`components/anchor_ui/fonts/`、
生成は `fonts/gen_fonts.py`）。Tab5 のパネルは縦長なので、LVGL のソフトウェア回転で 90° 回して横長にしています
（menuconfig → UWB Anchor 画面）。

ログ（5秒ごと）には、役割（MASTER/slave）、同期の状態、送信レート、間に合わなかった回数、処理の最長時間（`poll_max`）、
Anchor ごとの受信レート、チップの時刻と送信時刻（`chip=` `tx_ts=` `tx_ts_err=`）、メモリと各タスクの空きスタックが出ます
（`poll_max` は送信の準備から完了までを含むので、通常 1.8 ms 前後）。

## 校正: アンテナ遅延と距離の目盛り（CAL ページ、`cal` コマンド）
Anchor を **A0 を 0 m として、1 m ごとに一直線に**並べると、Tab5 の中で各 Anchor のアンテナ遅延を求められる（画面の `CAL`）。
RPi もサーバも要らない。

### 手順
1. 3 台以上（4 台がよい）の電源を入れ、**アンテナの中心**を A0 = 0 m、A1 = 1.000 m、A2 = 2.000 m、A3 = 3.000 m に一直線に置く
   （巻尺の上。アンテナの高さと向きをそろえる。間隔は menuconfig の `ANCHOR_CAL_SPACING_MM` で変えられる）
2. 各 Tab5 の `CAL` を開く。約 5 秒で表が出る。`ERROR MM` は、遅延が合っていなければ数 cm 出る
3. `READY` と出たら `APPLY`。**各 Tab5 で押す**（自分の遅延だけを送信・受信の両方に足して保存し、再起動する）
4. 再起動後、同じ並べ方で `CAL` を見る。`ERROR MM` が ±3 mm 以内（緑）なら校正できている

### 求めるもの
- 測った距離 = (1 + `s`) × 本当の距離 + δi + δj。`δ` はアンテナ遅延の設定が足りない分（距離にした値）。プラスなら設定値が小さすぎる。
  設定値に足す tick 数は `δ ÷ 4.69 mm`（1 tick ≒ 4.69 mm）。送信・受信に同じだけ足す
- **A0 と 1 台だけでは、δ0 と δ1 の合計しか分からない**。A0 を含まない組み合わせ（A1–A2 など）の距離が分かって初めて分けられる。
  一直線に並べると、3 台で δ を分けられ、4 台で目盛りのずれ `s` も求められて、残り（`FIT MM`）が誤差の検査になる
- 距離は、Anchor パケットに入っている送信時刻と受信時刻から、聞こえた Anchor 全員の組み合わせで計算する（`main/anchor_cal.c`。
  サーバの `simulator/uwbsim/calib.py` の DS-TWR と同じ計算）。どの Tab5 でも、聞こえていれば同じ答えになる
- 表の `SD MM` は距離のばらつき、`DRIFT MM` は時間変化（集めた距離を時間順に 4 つに分けた中央値の最大 − 最小）。
  実機（2026-11-27 の机の上）で、A2–A3 の距離が約 45 cm の段差で飛んでいたので、段差を見つけられるようにしてある

### 誤った校正を設定に入れない
`APPLY` が押せるのは、次のすべてを満たすときだけ（`READY`）。満たさないときは、画面とコンソールに理由が出る。
- どの組み合わせも 100 回以上の距離がある（約 5 秒）
- 当てはめの残り（`FIT MM`）がどの組み合わせも 20 mm 以内（置いた位置の間違い、遮り・反射で外れたリンクがあると `BAD FIT`）
- 時間変化（`DRIFT MM`）がどの組み合わせも 20 mm 以内（距離が動いていると `UNSTABLE`）
- このノードの補正が ±200 tick（約 ±94 cm）以内

### コンソール
```
anchor> cal             組み合わせごとの距離・誤差・ばらつき・時間変化、各 Anchor の δ と足す tick 数、目盛りのずれ、検査の結果
anchor> cal reset       集めた距離を捨てて、集め直す
anchor> cal apply       このノードに適用して再起動（READY のときだけ）
```

### シミュレーションでの確認
`make -C test run` が、4 台を 0・1・2・3 m に一直線に置き、アンテナの本当の遅延を Anchor ごとに違えて（設定値から 6・−4・10・0 tick、
= +28・−19・+47・0 mm）、**ファームのコアそのもの**で確かめる: 4 台が独立に同じ答え（δ の誤差 約 1 mm、目盛りのずれ +0.05%）を出し、
足す tick 数が真値と一致し、それを設定したあとは全ペアの距離誤差が 1 mm 以下になる。計算だけのテストは `make -C test cal`
（分けられない配置、集めている途中、外れたリンクの検出、段差の検出を含む）。

### 実機では未確認
**実機の 4 台を一直線に置いての校正は、まだしていない。** 確かめること: 校正で `ERROR MM` が ±3 mm に収まるか、
`DRIFT MM`（A2–A3 のような段差）が出るか、校正後に TDoA の位置の誤差が減るか（`fieldtest/evaluate_points.py`）。
アンテナ遅延の送信だけ・受信だけのずれは、DS-TWR からは分けられない（送信・受信に同じだけ足している）

## ホストPCでの検証（実機なし）
```bash
make -C test        # 4台分のファームのコアを、クロックのずれ・電波の伝搬つきで同時に動かす
```
`test/sim_anchors.c` は、本物の `anchor_core.c` と `uwbdrv` を4台分、モックのチップ上で動かします。
Tag と基準点の受信データを uwb-tagd と同じ形式で書き出し、`simulator/` の測位サーバで再生して評価します。

シミュレーションでは、送信している間（予約から送信完了まで）は受信できない（実機と同じ）。
`make -C test run` は、Anchor 0 の最初の送信が Anchor 1 の送信と重なる時刻に再起動する場合（`SIM_COLLIDE=1`）も続けて確かめる。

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
main/logbuf.c        ESP_LOG を覚えておく（画面のログページ用）
main/anchor_cal.c    Anchor 同士の距離（DS-TWR）の集計と、アンテナ遅延・目盛りの校正（プラットフォームに依存しない）
main/board_power.c   M5-Bus の 5V（EXT5V_EN）
main/main.c          タスク（UWB: コア1・高優先度、統計: 1秒ごと）。チップの確認と自動復旧、ウォッチドッグ
components/anchor_ui 画面（anchor_ui_view.c: 表示、anchor_ui.c: BSP とのつなぎ）。ない場合は何も表示しない
components/uwbdrv    リポジトリ直下の uwbdrv を取り込む
test/                ホストPCでの複数台シミュレーション
```

## 確認済み（実機なし、2026-11-24、ESP-IDF v5.4.4）
- 画面ありのビルド（`idf.py set-target esp32p4 && idf.py build`）が警告 0 件で通る。アプリ約 990KB（1.5MB の領域の 64%）
- 画面なしのビルドが警告 0 件で通る。anchor_ui・LVGL・BSP が入らないこと（ビルドの部品一覧）も確認。アプリ約 345KB
- `anchor_ui.c` が使う BSP の関数・構造体（`bsp_display_start_with_config`、`bsp_display_cfg_t` の各項目、
  `bsp_display_backlight_on`、`bsp_display_lock/unlock`）は、取得した BSP 1.3.3 のヘッダと一致している。
  回転は `lv_display_set_rotation()` で、BSP の `bsp_display_rotate()` も中で同じ関数を呼ぶ。
  `flags.sw_rotate` は menuconfig の `BSP_DISPLAY_LVGL_AVOID_TEAR` が有効だと BSP が無視する（既定は無効のまま）

## 未確認・注意（実機でしか確かめられないこと）
- **実機では未確認**（ドライバ・ファームとも）
- **タッチ**: 画面の向きは実機で確認済み（90°で正しい）。タッチの座標も LVGL が回転に合わせて変換する前提なので、
  `ID −／ID ＋` が押した位置で反応するかを見る
- **画面の速さ**: 回転は CPU で行う（esp_lvgl_port の PPA＝画像処理の回路を使う設定 `LVGL_PORT_ENABLE_PPA` は既定で無効のまま）。
  1秒ごとの更新が UWB の処理（コア1）の邪魔をしないか、ログの `late=` が 0 のままか見る。重ければ PPA を有効にして試す
- **M5-Bus の 5V（EXT5V_EN）**: Tab5 の 5V は、IO エキスパンダ PI4IOE5V6408-1（I2C 0x43）の **P2 = EXT5V_EN** で
  切り替わる（M5Stack 公式の Tab5 PinMap）。入れないと出ない（2026-11-24 実機で 0V を確認）。
  起動時に `board_ext5v_enable()` で High にする（menuconfig → UWB Anchor → `ANCHOR_EXT5V_ENABLE`、既定で有効）。
  画面ありでは BSP がエキスパンダを管理していて値を覚えているので、`anchor_ui.c` が BSP の API で入れる。
  画面なしでは `main/board_power.c` が I2C で直接書く。BSP が画面の起動時にエキスパンダをリセットするので、
  5V は画面の起動の後、UWB の初期化の前に入れる。High で有効なことは公式ページに書かれていないが、
  実機で入れた後に Stamp UWB が応答した（画面あり・なしとも）
- **MISO（G19）と BSP の USB**: BSP のヘッダでは `BSP_USB_NEG` が GPIO19、`BSP_USB_POS` が GPIO20。
  このファームは USB ホストを起動しない（`bsp_usb_host_start` を呼ばない）ので BSP が触ることはないが、
  回路図で G19 が M5-Bus の 9番ピンと USB のどちらにつながっているか確認する
- **2026-11-24 の実機（Tab5 board version 1: LCD ILI9881C・タッチ GT911、ESP32-P4 rev v1.0）**:
  - 画面ありで起動し、画面は横向き・上下も正しい
  - 最初は画面の描画中に落ちた（LVGL 内蔵のメモリ 64KB では影の一時バッファが取れない）。
    `sdkconfig.defaults.ui` で `CONFIG_LV_USE_CLIB_MALLOC=y`（PSRAM を使う）にして直した。
    ホストの描画テストは `LV_MEM_SIZE=4MB` で動かしていたので気づけなかった
  - M5-Bus の 5V は既定で出ていなかった（テスターで 0V）。EXT5V_EN を入れる処理を足した後は、
    画面あり・なしとも **DEV_ID = 0xDECA0314** で初期化に成功し、Anchor 0 がマスターとして送信する
  - **送信の遅れ（late）→ 解決**。約17秒ごとに約8〜9秒、すべての送信が間に合わなかった。原因は、
    チップが **QM33120（DW3720 系、DEV_ID 0xDECA0314）で、DW3000 とレジスタの配置が違う**のに、
    ドライバが DW3000 の場所（DX_TIME 0x00:0x2C）に送信時刻を書いていたこと（QM33 では 0x00:0x28）。
    DX_TIME が 0 のままなので、チップの時刻の前半は「過去」で late、後半は「先の未来」で待ち続けて
    電波が出ていなかった（送信完了を確かめずに数えていたので tx 20Hz に見えた）。`uwbdrv/README.md` 参照。
    ドライバを直した後は、40秒間 late 0・完了せず 0・送信完了 約20Hz
  - **2台目（ID 1）**: 1台目（A0）のパケットを約20Hz で受信、受信エラー 0、第1到来波 約 -77dBm（2台を近くに置いた状態）。
    自分の送信も late 0。2台とも board version 1、DEV_ID 0xDECA0314
  - 直した表示の不具合: スレーブの「同期」がほとんど `NOSYNC`（判定が厳しすぎた。パケットの flags は正しかった）と、
    送信・受信レートが 22Hz と出る（統計の周期が画面の更新の分だけ延びていた）。どちらも直して実機で sync・20Hz を確認
  - 再起動した Anchor 0 が約8秒 Anchor 1 を受信できなかった（一度だけ）。マスター2台の送信の重なりと考え、
    シミュレーションで再現（重なると 10 秒以上受信できず、位置の誤差 最大 5m）。上の「スロットにそろえる」で直した。
    実機では重なりを作れないので、リセット 10 回で遅れが出ないこと（毎回 起動から 3.8 秒で受信）だけ確認
  - **安定化と画面の拡張（2026-11-27）**。次を足した（フィルタのような複雑な処理は入れず、単純な条件だけ）:
    - UWB チップの確認（1秒ごと）: `DEV_ID` が読めない、または 3 秒続けて送信が 1 回も完了しないとき、チップを再初期化して
      Anchor の動作をやり直す（5V も入れ直す）。3 回続けて失敗したら本体を再起動する。`chipreset` で実機で試した:
      「3 秒送信が完了しない」を検出して再初期化し、約 1 秒後に 20Hz に戻った
    - UWB タスクをタスクウォッチドッグに登録（止まったら再起動）。保存した設定が範囲外のときは初期値に戻す
    - **PAN ID が違うフレームを Anchor として扱わない**。実機で、このシステムのものではない UWB のフレーム
      （PAN ID 0xD209、送信元 0x0041、ブロードキャスト、約 1 回/秒、19 バイト）を受信していた（Anchor 1 台のとき）。
      形が似ていると Anchor として受け入れてしまうので、シミュレーションで再現して直した。`stats` の `last non-anchor frame` で先頭バイトを見られる
    - 画面に DETAILS（タイムスタンプの表と動作の情報）と LOG のページ。コンソール・ログを英語に
    - 実機（1台目、2分以上）: late 0、エラー・警告なし、20Hz、`tx_ts_err` 0、内蔵 RAM の空き 約 217KB（最小 約 203KB）、
      空きスタック UWB 約 3.6KB / 統計 約 4.9KB、`poll_max` 約 1.85 ms
    - 画面の見た目はホスト PC の LVGL で確認した（`docs/ui_all.png`）。実機の画面でのページ切り替え（タッチ）は 2026-11-27 に確認してもらった
    - バッテリー（2026-11-27、3台目）: INA226 の ID を確認でき、電圧 8.20〜8.21 V（残量の目安 約 99%）、シャント電圧 約 -2000 µV。
      USB の 5V ではなく、2 セルのバッテリーの電圧（満充電 8.23V 付近）。**この個体にバッテリーが付いているか、充電中だったかは未確認**。
      シャント電圧の符号の意味と、充電 IC（IP2326、IO エキスパンダ 0x44 の P5〜P7）の状態は読んでいない（極性が資料にない）
- **バッテリー**: バッテリーを付けた状態で USB を抜き差ししたとき、電圧とシャント電圧がどう動くか（符号と大きさ）を見て、
  シャント電圧の符号の意味と、電圧が「バッテリー」か「充電器の出力」かを確かめる。バッテリーなしで USB だけのときの値も見る
- 送信電力はチップの既定値のまま
