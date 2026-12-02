# 会場シミュレータとの連携（内部向け）

会場シミュレータ（`CoRE-Venue-Sim`。このリポジトリの隣のフォルダ）は、Anchor の置き方・障害物・人を変えながら、電波の見通しと位置の誤差を 3D で確かめるソフト。
測位サーバとは別のプロセスで動く。実装は `server/venue_link.py`（サーバ側）と、会場シミュレータの `venuesim/link.py`（相手側）。
外部ツール向けの配信 API（`docs/API.md`）とは別で、予告なく変えてよい（両方のリポジトリを一緒に直す）。

## 全体の流れ
```
  設定ページ / ダッシュボード ──「会場シミュレータを開く」──▶ venue_sim.py --server <このサーバ> --pull
                                                              （開くと、サーバの設定が読み込まれた状態で始まる）
  会場シミュレータ ◀── GET /api/venue/scenario ── サーバの設定（リーグ・Anchor・基準点・Tag の高さ）
  会場シミュレータ ◀── GET /api/robots ─────────── ライブの位置（3D に重ねて見る。配信 API を読むだけ）
  会場シミュレータ ── POST /api/venue/propose ──▶ 配置の「案」（測位には使われない）
  設定ページ（Anchor） ── 案を見る → 「編集欄に読み込む」→ 差を確かめる → 人が「適用」 ──▶ POST /api/calib/set_anchors（今までの経路）
```
**案は測位に使わない**。適用すると測位をやり直して基準点バイアスを消す（学習し直し）ので、会場シミュレータの側からは直接変えさせず、
設定ページで人が差を見て「適用」を押す（`docs/SETUP_API.md` の `set_anchors` と同じ検査・同じ動作）。

## サーバの API（`/api/venue/*`）
POST は `Content-Type: application/json` だけ（校正 API と同じ。別のサイトのフォームからの POST を断る）。エラーは 400 と `{"ok": false, "error": "日本語の文"}`。

| 経路 | 内容 |
|---|---|
| `GET /api/venue/scenario` | サーバのいまの設定を、会場シミュレータのシナリオの形で返す（下） |
| `POST /api/venue/propose` | 配置の案を 1 つ預かる（メモリ上だけ。新しい案で置き換わる）。`{"league", "anchors": [{"x","y","z","id"?}], "reference"?: {"x","y","z"} \| null, "note"?, "source"?}` → `{"ok": true, "proposal": {...}}` |
| `POST /api/venue/clear` | 案を捨てる |
| `GET /api/venue/status` | `{"found", "path", "running", "url", "proposal"}`。会場シミュレータのフォルダがあるか・動いているか（127.0.0.1 の 8765 から数個のポートに `/api/status` を聞く。`app: "core-venue-sim"` で見分ける） |
| `POST /api/venue/open` | 会場シミュレータを起動する（**この PC からの要求だけ**。別の PC からは 403）。すでに動いていれば起動しない（`already: true`）。起動は `venue_sim.py --server http://127.0.0.1:<このサーバのポート> --pull --repo <このリポジトリ>`。出力は `server/logs/venue_sim.log` |

`GET /api/calib` に `venue: {"proposal": {...} \| null, "league": "core-2"}` が増えた（設定ページが毎秒読む。既存のキーは変えていない）。

### `GET /api/venue/scenario`
```jsonc
{"ok": true, "schema": 1, "mode": "LIVE", "league": "core-2", "league_label": "CoRE-2", "field": [12.0, 8.0],
 "scenario": {                       // 会場シミュレータがそのまま読み込める部分
   "league": "core-2",
   "anchors": [{"id": 0, "x": -0.3, "y": -0.3, "z": 2.5}, ...],     // id = サーバの Anchor の ID（Tab5 の ID）。id の順
   "reference": {"id": 1, "x": -0.3, "y": 4.0, "z": 1.0},            // 先頭の基準点（なければ null）
   "tag_z": 0.35                                                      // 使う Tag のうち、いちばん低い高さ（なければ書かない）
 },
 "references": [{"id": 1, "x": ..., "y": ..., "z": ...}, ...],       // 全部の基準点
 "tags": [{"id": 1, "robot": "RED 1", "antenna_z": 0.35, "enabled": true}, ...]}
```
障害物・人・探索の条件はサーバが知らない（会場シミュレータが持つ）ので入れない。会場シミュレータは、読み込むときにそれらをそのまま残す。
基準点は会場シミュレータが 1 つだけ持つので、先頭の基準点だけを読み書きする（複数あるとき、ほかは変えない）。

### 案の検査（`POST /api/venue/propose`）
- `league` は、サーバが知っているリーグ。サーバの今のリーグと違う案も預かる（設定ページが「リーグが違う」と警告し、切り替えるまで読み込めない）
- Anchor の台数・id・座標・高さ・間隔は、設定ページの「適用」と同じ検査（`calibration.clean_anchor_set`。3〜12 台、id は 0〜11 で重複なし、どの 2 台も 5 cm 以上、z は 0〜10 m）。通らなければ 400 で、**預かっていた案はそのまま**
- `id` がない（または重複・範囲外の）Anchor には、使われていない一番小さい id を並び順に付ける。会場シミュレータの画面の ID の決め方（`assignIds`）と同じで、`venuesim/tests/test_link.py` が一致を確かめる
- `note` は 200 文字まで

## 会場シミュレータ側（`CoRE-Venue-Sim`）
- 起動: `venue_sim.py --server <URL> [--pull]`（環境変数 `CORE_SERVER` でも指定）。`--pull` は、画面を開いたとき 1 回だけサーバの設定を読み込む（開き直しで作業中の配置を上書きしない）
- 画面の「確認」タブ「測位サーバとの連携」: つなぐ・サーバの設定を読み込む・案としてサーバに送る・サーバの設定ページを開く・ライブの位置を 3D に重ねる（5 回/秒）。ヘッダーに接続の状態
- 画面から直接サーバを呼ばず、会場シミュレータの裏のプロセスが代わりに呼ぶ（`/api/link/*`）。ブラウザで `index.html` を直接開いたとき（裏のプロセスなし）は、連携は使えない
- シナリオの Anchor に任意の `id`（サーバの Anchor の ID）が付く。表・3D・メッセージには `A0`・`A2` のように ID で出る

## 探す場所
- 会場シミュレータ: 環境変数 `CORE_VENUE_SIM`、なければこのリポジトリの隣の `CoRE-Venue-Sim`（`venue_sim.py` があること）
- 本体（会場シミュレータから見て）: 環境変数 `CORE_REPO`、`--repo`、なければ隣の `CoRE-Positioning-System`（`venue_sim.py` を起動するとき、サーバが `--repo` で渡す）

## 試験
- `python3 server/test_venue_link.py` — サーバ側（シナリオ・案の検査・HTTP・起動の引数）。`scripts/test_all.sh` に入っている
- `python3 CoRE-Venue-Sim/tests/test_link.py` — 本物の `live_server` につないで、読み込み・案の送信・ライブ・つながらないとき・古いサーバ
