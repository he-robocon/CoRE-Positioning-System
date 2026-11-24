# uwb-tagd — Tag・基準点（Raspberry Pi）のデーモン

Stamp UWB（QM33120W）で Anchor パケットを受信し続け、受信時刻・受信品質・ペイロードを
スーパーフレームごとにまとめて、測位サーバへ UDP で送ります（`design/packet-spec.md` v0.2.1 5章）。
位置の計算はしません（サーバの仕事）。

## 配線（仮のピンアサイン）
| Stamp UWB | RPi GPIO（BCM） | ヘッダのピン番号 | 備考 |
|---|---|---|---|
| MOSI | GPIO10（SPI0 MOSI） | 19 | |
| MISO | GPIO9（SPI0 MISO） | 21 | |
| CLK | GPIO11（SPI0 SCLK） | 23 | |
| CSn | GPIO8（SPI0 CE0） | 24 | `/dev/spidev0.0` |
| IRQ | GPIO25 | 22 | アクティブHigh。立ち上がりエッジで起きる |
| RSTn | GPIO24 | 18 | Lowに引くだけ（Highは出力しない） |
| WAKEUP | GPIO23 | 16 | 通常はLow |
| 3V3 | — | — | **5V（ピン2）→ 高PSRR LDO → 3.3V**。RPiの3.3Vから直接取らない |
| GND | GND | 20 など | |

- FPCのピン配列は Stamp-S3 と互換性がないので、Stamp UWB F の資料で必ず確認する
- アンテナ部分は基板の外に出し、周りに金属を置かない。Wi-Fiのアンテナからも離す
- SPIを有効にする: `sudo raspi-config` → Interface Options → SPI

## ビルド
```bash
sudo apt install build-essential
make            # uwb-tagd と uwb-probe（ドライバ ../uwbdrv も一緒にビルド）
make test       # ドライバのモックテスト（実機不要）
```
外部ライブラリは不要です。ドライバは自作の `uwbdrv/`（DW3000 / QM33 のレジスタを直接操作。DEV_ID で切り替え）を使います。
GPIOはカーネルのuAPI v2を直接使うので、libgpiod のバージョンにも依存しません。

## 1. 立ち上げ: uwb-probe
順番に確認していきます（`-c` で設定ファイルを渡せます）。
```bash
./uwb-probe id          # ① 配線: リセットして DEV_ID（0xDECAxxxx）を読むだけ。ドライバを使わない
./uwb-probe init        # ② 初期化: OTP値・PLLロック・受信機の校正結果・システム時刻の進みを表示
./uwb-probe rx 10       # ③ 受信: 10秒間、受信したフレームとAnchorごとの受信数・電力を表示
./uwb-probe check 30 4  # ⑤ 自己診断: ①〜③と IRQ・スロット・クロック・受信電力を調べて PASS/WARN/FAIL を出す
./uwb-probe tx 20       # ④ 送信: 仮のAnchor（マスター）として20Hzで送る（Tab5のファーム開発用）
```
- `id` が NG のとき: `0x00000000` → MISO未接続か電源なし、`0xffffffff` → MISOが浮いている・CSが違う、
  short と full が違う → SPIのクロックが速すぎる・配線が長い
- `init` で「PLLがロックしない」「受信機の校正に失敗」と出たら、電源（リップル）を疑う
- `check` の判定部分は `make test` でシミュレータの受信データを使って試せる（実機不要）。当日の流れは `../fieldtest/BRINGUP_CHECKLIST.md`
- `init` のシステム時刻の進みが 6.39e10 tick/s に近ければ、PLLで正常に動いている

## 2. 動かす
```bash
cp uwb-tagd.conf.example my.conf   # node_type / node_id / server_host を書き換える
./uwb-tagd -c my.conf              # -v で詳細、-vv で受信ごとに表示
```
5秒ごとに統計を表示します（受信数、Anchorパケット数、送った報告数、送信エラー）。

常駐させる:
```bash
sudo make install                  # /usr/local/bin, /etc/uwb-tagd.conf, systemd
sudo systemctl enable --now uwb-tagd
journalctl -u uwb-tagd -f
```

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
- 受信電力の式（DW3000 の A=121.7）が QM33 でも同じか
- `cir_q` は暫定（`255 - 12×(rx_pwr − fp_pwr)`）
- ダブルバッファ受信は未使用（4ms間隔なら不要の見込み）
