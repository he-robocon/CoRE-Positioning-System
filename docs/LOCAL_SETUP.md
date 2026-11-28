# 手元の PC で開発を続ける（Claude Code）

## 1. リポジトリを取り出す
受け取った `core-positioning-system.bundle` は、git の履歴をまるごと1ファイルにしたもの。

```bash
cd ~/scramble_circuit/software
# 既存のフォルダとは別の場所に取り出す（古い rpi-tagd/ や simulator/ と混ざらないように）
git clone CoRE-Positioning-System/core-positioning-system.bundle CoRE-Positioning-System-repo -b main
cd CoRE-Positioning-System-repo
git log --oneline | head          # 履歴を確認
```
ブランチ名が違う場合は `git bundle list-heads <bundle>` で確認する。
中身を確認したら、フォルダ名を入れ替えてよい（古いフォルダの `Claude outputs/` などは必要なら移す）。

### GitHub に置く（おすすめ）
複数の PC・CI（`docs/tasks/T06-ci.md`）で使えるようにする。
```bash
gh repo create <org>/CoRE-Positioning-System --private --source=. --push
# または: git remote add origin git@github.com:<org>/CoRE-Positioning-System.git && git push -u origin main
```
以後、claude.ai 側で作業した結果を bundle で受け取ったときは:
```bash
git pull <bundle のパス> main     # bundle から取り込む
```

## 2. 開発環境
```bash
sudo apt install build-essential python3-pip
pip install -r simulator/requirements.txt          # numpy, pyyaml, matplotlib
./scripts/test_all.sh                                # 約40秒。ALL OK になること
```
- Tab5: ESP-IDF v5.4.4（入れ方は `tab5-anchor/README.md`。`. $IDF_PATH/export.sh` のあと `cd tab5-anchor && idf.py set-target esp32p4 && idf.py build`）
- ダッシュボードの確認: `python3 server/live_server.py --replay simulator/out/raw.log` → http://localhost:8080/

## 3. Claude Code
```bash
curl -fsSL https://claude.ai/install.sh | bash     # 未インストールなら
cd CoRE-Positioning-System-repo
claude
```
- 起動すると `CLAUDE.md`（このプロジェクトの約束ごと）が自動で読まれる
- 作業は仕様書を指定して頼む:
  ```
  docs/tasks/T01-rpi-setup.md を読んで実装して。終わったら ./scripts/test_all.sh を通してコミットして。
  ```
- 新しい作業を頼むときは、`docs/tasks/` に同じ形（目的・前提・やること・完了条件・やらないこと）で仕様書を足すと、結果がぶれにくい
- 実機につないだ RPi で作業するときは、RPi 上でも同じリポジトリを clone して Claude Code を使える（`uwb-probe check` の出力をそのまま見せられる）

## 4. claude.ai のプロジェクトとの分担
| 場所 | 置くもの |
|---|---|
| リポジトリ（Claude Code） | コード、テスト、`CLAUDE.md`、`docs/`（設計の要点・作業の仕様書）、手順書 |
| claude.ai プロジェクト | 設計の検討の経緯、元の設計資料（`design/`）、大きな方針の相談 |

方針を変えたら、`CLAUDE.md` の「決まっていること」と `docs/ARCHITECTURE.md` を必ず直す（Claude Code はこの2つを前提に作業する）。
