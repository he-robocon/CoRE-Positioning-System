# T01 RPi のセットアップスクリプト

## 目的
OS を入れたばかりの Raspberry Pi を、1本のスクリプトで「uwb-tagd が起動時に自動で動く」状態にする。OS を入れ直してもすぐ戻せるようにする。

## 前提
- Raspberry Pi OS（Bookworm 以降、64bit）。RPi は1台（Tag と基準点を設定ファイルで切り替えて使う）
- リポジトリは RPi 上に clone 済み（または scp でコピー）
- 既存: `rpi-tagd/Makefile`（`make install` で /usr/local/bin、/etc/uwb-tagd.conf、systemd）、`uwb-tagd.conf.example`、`uwb-tagd.service`

## やること
1. `rpi-tagd/setup/setup.sh` を作る（`sudo ./setup.sh [オプション]`）
   - 依存のインストール（build-essential など、必要最小限）
   - SPI の有効化（`raspi-config nonint do_spi 0`。raspi-config がなければ `/boot/firmware/config.txt` に `dtparam=spi=on`）。再起動が必要なら最後に知らせる
   - ビルドと `make install`
   - `/etc/uwb-tagd.conf` を作る。既存のファイルは上書きせず、差分を表示する
     - オプション: `--node-type tag|ref`、`--node-id N`、`--server HOST`、`--port 47100`
   - systemd の有効化（`enable --now`）。`--no-start` で有効化だけ
   - 最後に状態を表示: SPI デバイスの有無、`uwb-probe id` の結果（失敗しても止めない。実機がない RPi でも最後まで進む）、サービスの状態
   - 何度実行しても同じ結果になる（冪等）
2. Tag と基準点の切り替えを簡単にする: `rpi-tagd/setup/set-role.sh tag 1` / `set-role.sh ref 100`（設定を書き換えてサービスを再起動）
3. Wi-Fi は **スクリプトで設定しない**（パスワードを扱わない）。README に `nmcli` での設定例だけ書く
4. `rpi-tagd/README.md` に「セットアップ」節を追加

## 完了条件
- `bash -n` と `shellcheck`（あれば）でエラーなし
- Docker の `debian:bookworm` などで、SPI・systemd がない環境でも「該当の手順を飛ばして」最後まで進むことを確認（`--dry-run` オプションで実際に変更しないモードを付け、テストに使ってもよい）
- 設定ファイルの生成部分をテストする小さなスクリプト（例: `rpi-tagd/setup/test_setup.sh`）があり、`scripts/test_all.sh` から呼ばれる
- `./scripts/test_all.sh` が通る

## やらないこと
- Wi-Fi の認証情報の保存、OS イメージの作成、複数台の一括設定（RPi は1台）
