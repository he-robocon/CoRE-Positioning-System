# uwb-tagd — Tag・基準点（Raspberry Pi）のデーモン

Stamp UWB（QM33120W）で Anchor パケットを受信し続け、受信時刻・受信品質・ペイロードを
スーパーフレームごとにまとめて、測位サーバへ UDP で送ります（`design/packet-spec.md` v0.2.1 5章）。
位置の計算はしません（サーバの仕事）。

## 配線（HAT の回路図から）
| Stamp UWB | RPi GPIO（BCM） | ヘッダのピン番号 | 備考 |
|---|---|---|---|
| MOSI | GPIO10（SPI0 MOSI） | 19 | |
| MISO | GPIO9（SPI0 MISO） | 21 | |
| CLK | GPIO11（SPI0 SCLK） | 23 | |
| CSn | GPIO8（SPI0 CE0） | 24 | `/dev/spidev0.0` |
| IRQ | GPIO7（SPI0 CE1） | 26 | アクティブHigh。立ち上がりエッジで起きる。**`dtoverlay=spi0-1cs` が必要**（下記） |
| RSTn | GPIO25 | 22 | Lowに引くだけ（Highは出力しない） |
| WAKEUP | GPIO1（ID_SC） | 28 | 通常はLow。HAT の EEPROM は載せない前提 |
| 3V3 | — | 17（RPi の 3.3V） | 回路図ではこうなっている。下の「電源」を参照 |
| GND | GND | 20 など | |

HAT の他の信号（UWB のピンに指定すると起動時に止める。設定の `reserved_pins`）:
UART0 TXD/RXD = GPIO14/15（8・10番）、DOWN = GPIO23（16番）、HALT = GPIO24（18番）、UART4 TXD/RXD = GPIO12/13（32・33番）。

- **要確認**: 回路図のヘッダ記号（J2）は、書かれたピン番号のままだと 1番に +5V・10番に GND がつながり、実機と合わない。
  奇数と偶数を入れ替える（裏から見た向き）と電源・GND・SPI・UART が全部合うので、そう読んで上の表にした。
  **実物のテスターで確認する**（ヘッダ 2・4 番が HAT の +5V、22 番が Stamp UWB の RSTn、26 番が IRQ）
- 以前の仮の値（IRQ=25・RSTn=24・WAKEUP=23）のままだと、HAT の HALT（24）と DOWN（23）を動かしてしまう
- IRQ の GPIO7 は SPI0 の CE1。`/boot/firmware/config.txt` に `dtparam=spi=on` と `dtoverlay=spi0-1cs` を書いて再起動し、
  CE1 を SPI から外す（外していないと `uwb-tagd -t` が「GPIO7 はすでに 'spi0 CS1' が使っています」と止める）
- 電源: 回路図では Stamp UWB の 3V3 が RPi の 3.3V（17番）につながっていて、パスコンは 0.1µF だけ。
  受信の感度・PLL のロックに影響しうるので、5V → 高PSRR の LDO → 3.3V と、10µF 程度のコンデンサの追加を検討する
- FPCのピン配列は Stamp-S3 と互換性がないので、Stamp UWB F の資料で必ず確認する
- アンテナ部分は基板の外に出し、周りに金属を置かない。Wi-Fiのアンテナからも離す
- SPIを有効にする: `sudo raspi-config` → Interface Options → SPI

## ビルド
```bash
sudo apt install build-essential
make            # uwb-tagd と uwb-probe（ドライバ ../uwbdrv も一緒にビルド）
make test       # ドライバのモックテスト、設定の検査のテストなど（実機不要）
```
RPi に gcc が無いときは、PC でビルドして送れます（ARM64 向け・静的リンク）:
```bash
sudo apt install gcc-aarch64-linux-gnu libc6-dev-arm64-cross   # PC に1回だけ
make clean && CFLAGS="-O2 -g -static" make CC=aarch64-linux-gnu-gcc uwb-tagd uwb-probe
scp uwb-tagd uwb-probe <ユーザー>@<RPi>:
make clean && make                                              # PC 向けに戻す
```
（`CFLAGS` はコマンドラインではなく環境変数で渡す。コマンドラインで渡すと Makefile の `-I../uwbdrv` が消える）

外部ライブラリは不要です。ドライバは自作の `uwbdrv/`（DW3000 / QM33 のレジスタを直接操作。DEV_ID で切り替え）を使います。
GPIOはカーネルのuAPI v2を直接使うので、libgpiod のバージョンにも依存しません。

## 0. セットアップ（OS を入れた直後に、1本のスクリプトで）
RPi に OS（Raspberry Pi OS Bookworm 以降 / Ubuntu 24.04、64bit）を入れて、リポジトリを clone（または scp）したら、次の1行で
「RPi を起動すると `uwb-tagd` が自動で動く」状態になります。OS を入れ直したあとの復旧にも同じ手順を使えます:
```bash
cd rpi-tagd/setup
sudo ./setup.sh --node-type tag --node-id 3 --server 192.168.10.2      # Tag 3 として（--server は測位サーバ PC のアドレス）
sudo ./setup.sh --node-type ref --node-id 100 --server 192.168.10.2    # 基準点として
./setup.sh --dry-run                                                    # 何も変えず、やることだけ見る（root 不要）
```
`setup.sh` がやること（上から順。UWB ボード・SPI・systemd がなくても、該当の手順を飛ばして最後まで進む。何度実行しても同じ結果）:
| 手順 | 内容 |
|---|---|
| 1. 依存 | gcc・make がなければ `apt` で `build-essential` だけ入れる |
| 2. SPI | 有効でなければ `raspi-config nonint do_spi 0`（なければ `config.txt` に `dtparam=spi=on`）。IRQ が GPIO7（既定）なら `dtoverlay=spi0-1cs` も。`config.txt` は変える前に `.bak-setup-日時` に残す。変えたら最後に再起動を知らせる |
| 3. ビルド | `make`（`sudo` で動かしたときは、ビルドだけ元のユーザーで行う） |
| 4. 設定 | `/etc/uwb-tagd.conf` がなければ `uwb-tagd.conf.example` から作る（`--node-type` `--node-id` `--server` `--port` `--gpio-chip` を反映）。**あれば上書きしない**。指定が現在の設定と違うときは差分だけ見せる |
| 5. インストール | `make install`（systemd が動いていない環境では、同じ実行ファイルとユニットを直接入れる）→ `uwb-tagd -t` で設定を検査 |
| 6. systemd | `enable`、続けて `restart`。`--no-start` なら有効化だけ（次の起動から動く）。設定の検査に通らなかったときは起動しない |
| 7. 状態 | SPI デバイスの有無、`uwb-probe id` の結果（失敗しても止めない）、サービスの状態 |

- GPIO のチップは、`gpiodetect` があればそれで、なければ Pi 5 かつ `/dev/gpiochip4` があるときだけ `/dev/gpiochip4` と判定する。
  わからなければ例の値（`/dev/gpiochip0`）のままで、手順 5 の検査が教える。決まっているなら `--gpio-chip` で指定する
- `--server` を付けなかったときは、例の `192.168.10.2` のまま作って警告する。あとで直せる（下の `set-role.sh`）

**Tag と基準点の切り替え**（RPi は 1 台を兼用）: 設定を書き換えて、サービスを再起動する。変わらないときは何もしない。
変えるときは古い設定を `/etc/uwb-tagd.conf.bak-日時` に残す:
```bash
sudo ./set-role.sh tag 1
sudo ./set-role.sh ref 100
sudo ./set-role.sh tag 3 --server 192.168.10.2 --port 47100    # 送り先も一緒に変える
sudo ./set-role.sh tag 3 --no-restart                          # 書き換えるだけ
```

**`setup.sh` と `install-rpi.sh` の使い分け**:
| | `setup/setup.sh` | `install-rpi.sh` |
|---|---|---|
| 向いている場面 | RPi にリポジトリがあって、RPi で gcc が使える（通常はこちら） | RPi に gcc がない。PC で作った実行ファイルを送って入れる |
| ビルド | RPi で行う | しない（PC で作ったものを使う） |
| SPI・`config.txt` | 設定する | 触らない |
| 設定ファイル | なければ作る。あれば上書きしない | `-c` で渡したものを入れる（違えば古い方を `.bak-日時` に残して置き換える） |

**Wi-Fi はスクリプトで設定しません**（パスワードを扱わないため）。RPi の Wi-Fi は NetworkManager（`nmcli`）で、パスワードを端末で聞かれる形で設定します:
```bash
nmcli device wifi list                                          # 見えているアクセスポイント
sudo nmcli device wifi connect "<SSID>" --ask                   # パスワードは画面で聞かれる（コマンドに書かない）
nmcli connection modify "<SSID>" connection.autoconnect yes     # 起動時に自動でつなぐ
nmcli -g IP4.ADDRESS device show wlan0                          # RPi のアドレス。サーバから ping で確かめる
```
6GHz 帯を使えるかは、アクセスポイントと OS の対応で決まります（このスクリプトでは何も設定しません）。

**実機なしの試験**: `./setup/test_setup.sh`（`scripts/test_all.sh` からも呼ばれる）。`--dry-run` が何も変えないこと、設定の生成（変わるのは指定した行だけ）、
2回目の実行で何も変わらないこと、既存の設定を上書きしないこと、`config.txt` への追記（重複しない）、誤った値を断ること、`set-role.sh` を確かめる。
Docker の `debian:bookworm`（SPI も systemd もない）で `setup.sh` を最後まで通すことも確認済み（2026-12-02）。
**RPi の実機では未確認**: `raspi-config` と `config.txt` の書き換え、GPIO チップの判定、再起動後に自動で動くこと。

## 1. 立ち上げ: uwb-probe
順番に確認していきます（`-c` で設定ファイルを渡せます）。
```bash
./uwb-probe id          # ① 配線: リセットして DEV_ID（0xDECAxxxx）を読むだけ。ドライバを使わない
./uwb-probe init        # ② 初期化: OTP値・PLLロック・受信機の校正結果・システム時刻の進みを表示
./uwb-probe rx 10       # ③ 受信: 10秒間、受信したフレームとAnchorごとの受信数・電力を表示
./uwb-probe check 30 4  # ⑤ 自己診断: ①〜③と IRQ・スロット・クロック・受信電力を調べて PASS/WARN/FAIL を出す
./uwb-probe tx 20       # ④ 送信: 仮のAnchor（マスター）として20Hzで送る（Tab5のファーム開発用）
```
- `id` が `ERROR:` のとき: `0x00000000` → MISO未接続か電源なし、`0xffffffff` → MISOが浮いている・CSが違う、
  short と full が違う → SPIのクロックが速すぎる・配線が長い
- `init` で「PLLがロックしない」「受信機の校正に失敗」と出たら、電源（リップル）を疑う
- `check` の判定部分は `make test` でシミュレータの受信データを使って試せる（実機不要）。当日の流れは `../fieldtest/BRINGUP_CHECKLIST.md`
- `init` のシステム時刻の進みが 6.39e10 tick/s に近ければ、PLLで正常に動いている

## 2. 動かす
```bash
cp uwb-tagd.conf.example my.conf   # node_type / node_id / server_host を書き換える
./uwb-tagd -t -c my.conf           # 設定の確認だけ（誤りを全部出して終わる）
./uwb-tagd -c my.conf              # -v で詳細、-vv で受信ごとに表示
```
設定の誤り（数字でない値・範囲外・ピンの重複・SPI や HAT の他の信号と同じピン・同じキー2回・宛先の書き間違い・
spidev や GPIO が無い／他が使用中）は、ハードに触る前に「ファイル:行: キー: 内容」で全部出して、
終了コード 78 で止まります。systemd はこの終了コードでは再起動しません（`RestartPreventExitStatus=78`）。
`uwb-probe` も同じ確認をしてから動きます。画面の出力は英語です（状態は `OK` / `ERROR: ...`、直し方は `-> check ...`）。出力例（実機のない PC で `-t` を実行したとき）:
```
config: spi_dev = /dev/spidev0.0: not found -> check that SPI is enabled (raspi-config) and the device number
config: gpio_chip = /dev/gpiochip0: cannot open: No such file or directory -> the chip number of the 40-pin header depends on the OS (Pi 5 + Ubuntu 24.04: /dev/gpiochip4)
config: 2 error(s); not touching the hardware
```
5秒ごとに統計を表示します（受信数、Anchorパケット数、送った報告数、送信エラー）。

常駐させる:
```bash
sudo make install                  # /usr/local/bin, /etc/uwb-tagd.conf, systemd
sudo systemctl enable --now uwb-tagd
journalctl -u uwb-tagd -f
journalctl -u uwb-tagd -p warning   # 警告とエラーだけ
systemctl status uwb-tagd           # Status: に最新の統計が出る
```
`enable` で、RPi を起動すると UWB（`uwb-tagd`）も自動で動くようになります。

RPi に make・gcc がないとき（`make install` が使えないとき）は、PC で作った実行ファイルを送って
`install-rpi.sh` で入れます。設定を検査してから入れ（誤りがあれば何も変えずに止まる）、古い設定は
`/etc/uwb-tagd.conf.bak-日時` に残します:
```bash
# PC で（ARM64 向けにビルドして、必要なものを RPi に送る）
make clean && CFLAGS="-O2 -g -static" make CC=aarch64-linux-gnu-gcc uwb-tagd uwb-probe
ssh <ユーザー>@<RPi> mkdir -p uwb-install
scp uwb-tagd uwb-probe uwb-tagd.service install-rpi.sh <設定ファイル> <ユーザー>@<RPi>:uwb-install/
make clean && make                                               # PC 向けに戻す
# RPi で
cd ~/uwb-install && sudo ./install-rpi.sh -c <設定ファイル>      # 入れて、有効にして、いま起動する
sudo ./install-rpi.sh -n                                          # 有効にするだけ（次の再起動から）
sudo ./install-rpi.sh -u                                          # 自動起動をやめて取り除く（設定は残す）
```

- `Type=notify`: 無線の初期化まで終わってから「起動完了」になる（sd_notify を自前で実装。libsystemd は不要）
- ウォッチドッグ（`WatchdogSec=5s`）: メインループが 5秒止まると、systemd が止めて再起動する。2026-11-24 に
  `systemd-run --user`（疑似無線）で、プロセスを止める（SIGSTOP）と `Result=watchdog` で止められることを確認
- 再起動: 異常終了・ウォッチドッグでは 2秒後に再起動し、回数の上限はない。設定の誤り（終了コード 78）では再起動しない
- ログの優先度: journal へは行頭に `<3>`（エラー）〜`<7>`（詳細）を付けて出す。端末では付けない

## 3. サーバ側でログを取る
```bash
python3 tools/udp_logger.py --port 47100 --out raw.log
python3 ../simulator/run_sim.py --replay raw.log      # 位置を計算
python3 ../simulator/run_sim.py --calibrate raw.log   # Anchor座標の校正
```

## 実機なしでの試験（疑似無線）
シミュレータのデータを「チップが受信したフレーム」としてデーモンに流し、出力を確かめます。
```bash
# 設定で radio = fake, fake_listen_port = 47200 + node番号（基準点は 47200）
python3 tools/udp_logger.py --port 47100 --out daemon.log &
./uwb-tagd -c tag1.conf &           # 11台分起動する
python3 tools/fake_feed.py --log ../simulator/out/raw.log --all --base-port 47200
```
検証結果（2026-11-24）:
- 11台分・74,677件の受信記録が、シミュレータの元データと**完全に一致**
- サーバで再生した位置は、基準点補正なしで**完全一致**（補正ありでは、試験で流した順番がノード間で実時間と違うため、最大8cmの差が出る）
- マスターのパケットが来ない場合は、`flush_timeout_ms`（60ms）ごとにバッチが送られる

## 構成
```
src/main.c          イベントループ、バッチ化（マスター受信 or タイムアウトで送信）、統計
src/report.c        UWBフレームの解析、UDP報告の組み立て（packet-spec 5章）
src/radio.h         無線の抽象化
src/radio_dw3k.c    実機（自作ドライバ uwbdrv）。常時受信 → IRQ → 読み出し → 再受信
src/uwb_hw.c        SPI・GPIO・リセットと、ドライバ用のHAL
src/radio_fake.c    疑似無線（UDPで受け取る）
src/gpio.c, spi.c   GPIO（uAPI v2）と spidev
src/probe.c         uwb-probe
tools/udp_logger.py サーバ側のロガー
tools/fake_feed.py  試験用のフレーム送信
```

## 未確認・要調整
- ドライバ（`uwbdrv/`）は、QM33120W の実機では **Tab5 での初期化・送信だけ確認済み**（2026-11-24）。RPi での受信はまだ。
  `uwb-probe id → init → rx` の順で確認する
- RPi（Pi 5 + Ubuntu 24.04、2026-11-24）: `uwb-probe id` で DEV_ID 0xDECA0314 を確認（SPI の4本・RSTn の配線と電源は OK）。
  **リセットを離してからチップが起動するまで約 12〜13ms** かかる（以前は 5ms しか待たず、最初の読み出しが 0 になっていた）。
  Tab5（Anchor 0）1台を相手に、`init`（PLL ロック・受信機の校正）、`rx`（20.0Hz・受信エラー 0）、
  `check 15 1`（PASS、WARN は OTP の水晶補正値なしだけ。IRQ は受信完了 249/249 で High）、
  `uwb-tagd` → 有線 LAN → PC の `udp_logger.py`（12秒で 239 報告、欠け 0）まで確認
- 受信電力の式（DW3000 の A=121.7）が QM33 でも同じか
- `cir_q` は暫定（`255 - 12×(rx_pwr − fp_pwr)`）
- ダブルバッファ受信は未使用（4ms間隔なら不要の見込み）
