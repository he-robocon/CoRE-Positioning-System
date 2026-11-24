# T06 CI（GitHub Actions）

## 目的
push と pull request のたびに、実機なしのテストと Tab5 のビルドを自動で回す。

## やること
1. `.github/workflows/test.yml`: ubuntu-latest、Python 3.11、`pip install -r simulator/requirements.txt`、`./scripts/test_all.sh`
2. `.github/workflows/tab5-build.yml`: コンテナ `espressif/idf:v5.4.4` で（v5.4.2 では画面ありが通らない。`tab5-anchor/README.md`） `cd tab5-anchor && idf.py set-target esp32p4 && idf.py build`
   - 画面あり（`anchor_ui` を含む既定）と画面なしの2通り（画面なしの切り替え方法は `tab5-anchor/README.md` を確認）
   - ビルド成果物（.bin）を artifact として保存
3. 任意: LVGL の画面描画（`make -C tab5-anchor/test ui LVGL_DIR=...`）で PNG を artifact にする
4. README にバッジ

## 完了条件
- GitHub に push して両方のワークフローが緑になる（リポジトリが GitHub にない場合は、`act` でのローカル実行か、ユーザーに push を依頼して確認）
- 部品レジストリ（`espressif/m5stack_tab5`）の取得でこけたら、`idf_component.yml` のバージョン指定を直す。直したことを README に書く

## 注意
- 秘密情報は使わない（必要になったら相談）
