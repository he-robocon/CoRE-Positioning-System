# third_party/

ここに Qorvo DW3000/QM33 のドライバ（`deca_device_api.h` と、その実装の `.c`）を置きます。

候補:
- m5stack/M5Stamp-UWB に含まれるドライバ
- Qorvo の DW3_QM33 SDK（要ユーザー登録。ライセンス上、リポジトリに含めず各自で取得）

置いたら:
1. examples やプラットフォーム依存（Arduino/nRF など）の `.c` は除く
2. `src/qorvo_compat.h` の `DWT_API_PROBE`（新API=1 / 旧API=0）と、マクロ名を合わせる
3. `make RADIO_QORVO=1 DRIVER_DIR=third_party/<フォルダ名>`
