# 実機を受け取った日のチェックリスト（Anchor 4台 ＋ RPi 1台）

目的: ドライバとファームの **実機で未確認の値** を1日で確かめ、`fieldtest/PROCEDURE.md`（精度試験）に進める状態にする。
上から順に進め、各項目の「合格」を満たしたら次へ。結果は最後の記録表に書き残す（ドライバの修正に使う）。

所要時間の目安: 2〜3時間（ビルド環境ができていれば）

---

## 0. 準備（実機がなくてもできる）
- [ ] サーバ PC でリポジトリを最新にし、`make -C rpi-tagd test` と `python3 fieldtest/test_fieldtest.py` が通る
- [ ] Tab5 のビルド環境（ESP-IDF v5.4.4。v5.4.2 では画面ありが通らない）で `idf.py set-target esp32p4 && idf.py build` が **画面ありで** 通る
      （部品レジストリから `espressif/m5stack_tab5` を取得できるネットワークで行う）
- [ ] 実際の配線を確認し、ピンの設定を合わせる
  - Tab5: `idf.py menuconfig` → UWB Anchor → Stamp UWB の接続（M5-Bus）（既定: MOSI 18 / MISO 19 / SCLK 5 / CS 45 / IRQ 35 / RST 4 / WAKEUP 48。Stamp UWB 基板の回路図から決めた。`tab5-anchor/README.md` の配線の表）
  - RPi: `uwb-tagd.conf` の `spi_dev` / `pin_irq` / `pin_rst` / `pin_wakeup`（既定: spidev0.0 / 7 / 25 / 1。HAT の回路図から読んだ値。`rpi-tagd/README.md` の配線の表）
    - [ ] HAT のヘッダの向きをテスターで確認（ヘッダ 2・4 番が HAT の +5V、22 番が Stamp UWB の RSTn、26 番が IRQ）
    - [ ] `/boot/firmware/config.txt` に `dtoverlay=spi0-1cs`（IRQ の GPIO7 を SPI の CE1 から外す）
    - [ ] `uwb-tagd -t -c /etc/uwb-tagd.conf` が `config: OK`
- [ ] テスター、USB-C ケーブル ×4、Anchor を並べる机（最初は 2〜5 m 間隔で机の上でよい）

## 1. 電源（テスター）
| 確認 | 合格 |
|---|---|
| [ ] Stamp UWB の 3.3V（RPi・Tab5 とも） | 3.2〜3.4 V |
| [ ] Tab5 の M5-Bus 5V が出ている（EXT5V_EN） | 4.8〜5.2 V。**画面あり・なしの両方で測る**（画面ありは BSP が IO エキスパンダをリセットする）。ファームが起動時に EXT5V_EN（0x43 の P2）を入れる。ログに「M5-Bus の 5V（EXT5V_EN）を入れました」が出ること |
| [ ] （あれば）オシロで 3.3V のリップル | ≤ 12 mVpp |

## 2. RPi 単体
```bash
sudo raspi-config nonint do_spi 0          # SPI を有効化（再起動）
cd rpi-tagd && make
./uwb-probe -c my.conf id                  # ① 配線
./uwb-probe -c my.conf init                # ② 初期化
```
| 確認 | 合格 | だめなとき |
|---|---|---|
| [ ] `id` の DEV_ID | `0xDECAxxxx` が3回とも同じ | `0x00000000`: MISO・電源 / `0xffffffff`: CS・MISO / ばらつく: `spi_slow_hz` を下げる |
| [ ] DEV_ID | 0xDECA0314（QM33120。Tab5 で確認済み）。`uwb-probe check` に「QM33 / DW3720 register map」と出る。**違う値なら記録表に書く** | 0xDECA0302 / 0312 は DW3000 として動く。それ以外はドライバの修正が必要 |
| [ ] `init` が OK | PLL ロック・PGF 校正が成功 | 電源のリップル、RSTn のピン |
| [ ] OTP の LDO / BIAS / XTAL | 0 でない | 0 なら工場校正なし。既定値で動くが、クロックのずれが大きくなりうる |
| [ ] システム時刻の進み | 6.39e10 tick/s 付近 | PLL が外部クロックで動いていない |

## 3. Tab5 単体（4台それぞれ）
```bash
idf.py -p /dev/ttyACM0 flash monitor
```
| 確認 | 合格 |
|---|---|
| [ ] 起動ログ `UWB初期化OK: DEV_ID=...` | 4台とも。DEV_ID・XTAL・PGF の値を記録表に書く |
| [ ] 画面が横向きで表示される | 上下逆なら menuconfig → UWB Anchor 画面 → 回転を 270° に |
| [ ] コンソール `set id N` → `save`（A0〜A3） | 再起動後 `show` で id が正しい |
| [ ] 1台だけ（A0）電源を入れて画面を見る | MASTER、TX RATE 約 20 Hz、LATE TX 0 |

## 4. A0 ↔ RPi（1対1）
```bash
./uwb-probe -c my.conf check 10 1          # A0 だけ電源を入れた状態で
```
`check` は配線・初期化・IRQ・受信を順に調べ、`[PASS] / [WARN] / [FAIL]` と最後に `RESULT` を出す。

| 確認 | 合格 | だめなとき |
|---|---|---|
| [ ] RESULT | FAIL 0 | 下の項目を見る |
| [ ] IRQ was high for … frames | ほぼ全フレーム | 0 なら IRQ のピン違い（uwb-tagd が動かない） |
| [ ] A0 rate | ≥ 18 Hz | 距離・向き・チャンネル／プリアンブルコードの一致 |
| [ ] A0 rx power | -105〜-40 dBm。**距離 1 m / 3 m / 10 m で値を記録表に書く** | 外れていれば受信電力の式（A=121.7）の見直し |
| [ ] A0 rx-fp | ≤ 6 dB（見通し） | 大きいと NLOS と誤判定される → 式か閾値の見直し |
| [ ] A0 clock offset | ±40 ppm 以内 | 大きいなら XTAL トリムを疑う |
| [ ] 逆方向: `./uwb-probe -c my.conf tx 20 0 7`（RPi を仮の Anchor 7 にする）→ A0 の `stats` | Anchor 7 を約 20 Hz で受信 | |

## 5. Anchor 4台 ↔ RPi
4台を机の上で 2〜5 m 間隔に置き、A0 → A1 → A2 → A3 の順に電源を入れる。
```bash
./uwb-probe -c my.conf check 30 4
```
| 確認 | 合格 |
|---|---|
| [ ] Anchor seen | 4 / 4 |
| [ ] Master | 1台（A0） |
| [ ] 各 Anchor の rate | ≥ 18 Hz |
| [ ] slot timing error（A1〜A3） | ±5 µs 以内（タイムスロットがずれていない） |
| [ ] hears … other anchors | 約 3（Anchor 同士が届いている。アンテナ遅延の校正に必要） |
| [ ] 各 Tab5 の画面 | SLAVE / SYNC OK、NEIGHBORS に他の3台、LATE TX 0 |
| [ ] A0 の電源を切る | 数百 ms 以内に A1 が MASTER になり、`check` でも Master 1台。A0 を戻すと A0 に戻る |

## 6. デーモンとサーバ
```bash
# サーバ PC
python3 server/live_server.py --config server.yaml
# RPi
./uwb-tagd -c my.conf -v
```
| 確認 | 合格 |
|---|---|
| [ ] ダッシュボード ANCHORS | 4/4、全台約 20 Hz |
| [ ] RECEIVERS の T1 | 約 20 Hz、UDP LOSS < 2 % |
| [ ] ANCHOR PAIRS | 6、MOVED 0 |
| [ ] Tag の位置 | 机の上の大まかな位置に出る（座標を設定していなければずれていてよい） |
| [ ] 6GHz Wi-Fi で iperf3 を流しながら | 受信レート・UDP LOSS が変わらない |
| [ ] `sudo make install && sudo systemctl enable --now uwb-tagd` | 再起動後も自動で送信が始まる |

### 6b. CoRE-1 のフィールド（27.6 × 18.3 m）で使うとき（実機で未確認）
ダッシュボードのリーグを `CORE-1` にする（`simulator/config/leagues.yaml`）。Anchor は 4 台のまま、四隅は全体（27.6 × 18.4 m）の外側 0.3 m（対角 約 33 m）。
これまでの確認は 12 × 8 m（対角 14.4 m）までなので、広くなって届くか・精度が保てるかを確かめる。
| 確認 | 合格の目安 |
|---|---|
| [ ] 対角（A0 ↔ A2、約 33 m）で Anchor 同士が受信できる | `check` で hears が揃い、rate ≥ 18 Hz、エラーが増えない |
| [ ] 四隅の Anchor から一番遠い Tag の位置（フィールドの反対側の隅）で受信できる | 4 台すべてが届く（届かなければ 6 台構成にするか Anchor を中へ寄せる） |
| [ ] Anchor 間 DS-TWR の距離の誤差 | 12 × 8 m のときと同程度（数 cm） |
| [ ] 静止点の精度（校正ページの「静止点」） | RMS が 12 × 8 m のときと同程度。広いので、遠い点ほど悪くならないか見る |
| [ ] フィールドの寸法と構造物の位置（`field_core1.yaml` は実行委員会の CAD の値） | 実物と合う。スタートゾーン（3m × 4m）の位置は CAD になく仮定なので、実物で確かめる |
| [ ] Tag のアンテナ高さ（`leagues.yaml` の `antenna_z` は仮の値） | 巻尺で測った値を、校正ページの Tag タブで入れる（server.yaml を直さなくてよい）。同じタブで、各 Tag の取得元の IP が想定どおりか・同じ node_id が重複していないかも見る |

ここまでできたら、`fieldtest/PROCEDURE.md` の精度試験（アンテナ遅延の校正 → 静止点）に進む。

---

## 記録表（ドライバ・ファームの修正に使う）
| 項目 | RPi | A0 | A1 | A2 | A3 |
|---|---|---|---|---|---|
| DEV_ID | | | | | |
| OTP XTAL | | | | | |
| OTP LDO / BIAS が 0 でないか | | | | | |
| PGF RESI / RESQ | | | | | |
| clock offset vs RPi [ppm] | — | | | | |
| rx power @1 m / 3 m / 10 m [dBm] | — | | | | |
| rx-fp @3 m [dB] | — | | | | |
| 技適マーク・番号 | | | | | |

気になった挙動（再起動が必要だった、特定の Anchor だけ LATE TX が出る、など）も書いておく。
