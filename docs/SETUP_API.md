# 設定ページの API（内部向け）

`/setup`（`/calibration` も同じページ）が使う API。外部ツール向けの配信 API（`docs/API.md`）とは別で、予告なく変えてよい。
設定ページは日本語（ユーザーの希望）、ダッシュボードは英語。リーグ（CoRE-1 / CoRE-2）ごとに別の `calibration*.json` に保存する。

## 変えられるもの
| 何を | どこから | 保存 | 反映 |
|---|---|---|---|
| **Anchor の台数・ID・座標・高さ** | `POST /api/calib/set_anchors` | `calibration.json` の `anchor_set` と `anchors` | 測位をやり直す（基準点バイアスは消す） |
| 基準点・Tag | 既存（`references`、`tags`） | 既存 | 既存のとおり |
| フィールドの大きさ | `POST /api/calib/field` | `field` | 図の大きさ（測位には使わない） |
| 測位の設定（なめらかさ・雑音・外れ値など） | `POST /api/calib/set_solver` | `solver` | 測位をやり直す。**学習した基準点バイアスは残す** |
| リーグ | 既存（`POST /api/league`） | — | 既存のとおり |

「設定ファイルの値に戻す」は、`revert_positions`（Anchor の台数・座標。既存の動作に台数も含める）、`revert_solver`、`revert_field`。

## Tag・基準点の取得元 IP の予定（2026-12-02。報告が来る前に登録して保存しておける）
- `POST /api/calib/tags` の `values[]` に `ip`（IPv4 / IPv6。空文字か null で予定を消す。**書かなければ今のまま**）。別の Tag と同じ IP は不可（`{"ok": false, "error": "…"}`）。保存は `calibration.json` の `tags[id].ip`（リーグごと）
- `POST /api/calib/references` の `values[]` にも `ip`（書かなければ今のまま）。保存は `references[].ip`
- `POST /api/calib/adopt_ips` `{"kind": "tag"|"ref", "ids": [..]|null}` — いま報告が来ている取得元の IP を、予定の IP として保存する（`ids` なしは、登録済みで取得元が分かるものすべて）。未登録・報告のないものは飛ばし、対象が 1 つもなければ 400。`{"adopted": {id: ip}}`
- `GET /api/tags` の `tags[]`・`refs[]` に `expected_ip`（予定。なければ null）と `ip_status`: `none`（予定なし）／`waiting`（予定あり・まだ報告なし）／`match`（予定の IP から来ている）／`mismatch`（予定と違う IP からも、または違う IP だけ来ている）。`tags[]` には設定ファイルの予定 `ip_config` も
- `GET /api/state` の `nodes[]` にも `expected_ip`・`ip_status`。予定と違う IP から報告が来ると、デバッグのイベントに残る（60 秒に 1 回まで）。**測位には使わない**（違う IP の報告も、そのまま使う）

## Tag を使う／使わない、IP フィルタ（2026-12-02）
- `POST /api/calib/tags` の `values[]` に `enabled`（true / false。**書かなければ今のまま**）。false の Tag は、高さ・名前・IP の予定は登録したまま、測位・ダッシュボード・配信から外れる（報告が来ても位置を出さない）。保存は `tags[id].enabled`（使わないときだけ書く）。`GET /api/tags` の行に `enabled`、状態は `DISABLED`
- `POST /api/calib/ip_filter` `{"on": true|false}` — ON なら、**IP の予定を登録した Tag のうち、その IP から来た報告だけ**を追跡する（予定のない Tag・違う IP の報告は使わない。台帳には取得元を残し、状態は `IP BLOCKED`、使わなかった数は `ip_rejected`）。基準点は対象外。取得元がない（ログの再生）ときはフィルタしない。保存は `ip_filter`（リーグごと）。`GET /api/tags`・`/api/state` に `ip_filter`・`ip_rejected`

## ダミー
`POST /api/dummy {"on": true|false}`（ダッシュボードの DUMMY ボタン）。何も接続されていないときだけ入れられる（409）。`GET /api/state` の `dummy: {on, available, reason}` と `mode: "DUMMY"`。`docs/API.md`

## `GET /api/calib` の `setup`（新しいキー。既存のキーは変えない）
```jsonc
"setup": {
  "anchors": [{"id": 0, "pos": [-0.3, -0.3, 2.5]}, ...],   // いまの Anchor の組（トップレベルの anchors と同じ）
  "anchors_config": [{"id": 0, "pos": [...]}, ...],          // 設定ファイル（リーグの設定を当てたあと）の組。「戻す」で戻るもの
  "anchors_overridden": false,                               // いまの組が設定ファイルと違う（台数・ID・座標のどれか）
  "anchor_limits": {"min": 3, "max": 12, "min_gap_m": 0.05, "id_max": 11, "z_max": 10.0},
  "field": [12.0, 8.0], "field_config": [12.0, 8.0], "field_overridden": false,
  "solver": [                                                // 画面に出す設定。この順・この groups で並べる
    {"key": "output_lag_s", "group": "output", "label": "出力の遅れ（なめらかさ）", "unit": "s", "kind": "float",
     "value": 0.3, "default": 0.3, "min": 0.0, "max": 1.0, "step": 0.05, "changed": false,
     "help": "大きいほどなめらかだが、位置が出るのが遅れる。0 でなめらか化なし"},
    ...
  ],
  "solver_groups": [{"id": "output", "label": "出力"}, {"id": "noise", "label": "雑音・外れ値"}, {"id": "motion", "label": "ロボットの動き"}, {"id": "correction", "label": "補正"}]
}
```
`solver` に出す設定（`kind`・範囲はサーバが決める。画面は渡された値で入力欄を作る）:
`output_hz`（出力の周期、int、1〜50）、`output_lag_s`、`meas_sigma_m`（TDoA 1 本の雑音 [m]、0.01〜0.5）、`nlos_sigma_scale`（NLOS の疑いの雑音の倍率、1〜20）、
`nlos_db_threshold`（NLOS と見なす fp と rx の差 [dB]、1〜20）、`gate_chi2`（外れ値のゲート、3〜30）、`accel_sigma`（ロボットの加速度の想定 [m/s²]、0.5〜20）、
`bound_margin_m`（Anchor を囲む四角形の外に許す幅 [m]、0〜5）、`link_correction`（bool、Anchor 間リンクの補正）、`reference_correction`（bool、基準点補正）。

## 新しい操作（`POST /api/calib/<name>`、JSON。成功は `{"ok": true, ...}`、値の誤りは `{"ok": false, "error": "日本語の文"}`）
- `set_anchors` `{"anchors": [{"id": 0, "pos": [x, y, z]}, ...]}` — Anchor の組を**まるごと置き換える**（追加・削除・移動）。
  検査: 3〜12 台、`id` は 0〜11 の整数で重複なし、座標は有限の数、z は 0〜10 m、どの 2 台も 5 cm 以上離す。返り値 `{"anchors": [...]}`
- `revert_positions` — 設定ファイルの組（台数・ID・座標）と距離オフセットに戻す（既存。台数の上書きも消す）
- `field` `{"w": 12, "h": 8}`（0.1〜100）→ `{"field": [w, h]}`。`revert_field` で設定ファイルの値に戻す
- `set_solver` `{"values": {"output_lag_s": 0.2, ...}}`（一部だけでよい）→ `{"solver": [...]}`（`setup.solver` と同じ形）。知らないキー・範囲外・型違いは ValueError で、何も変えない
- `revert_solver` `{"keys": ["output_lag_s"]}`（省略で全部）

`POST /api/field`（ダッシュボードの図の大きさ。表示だけ）は今までどおり残す。

## 実装の補足（2026-12-02。上の形は変えていない）
- `kind: "bool"` の項目は `min`・`max`・`step` が `null`。`kind: "int"` の `value`・`default` は整数（設定ファイルが 20.0 でも 20 で返す）
- `default` は設定ファイル（リーグの設定を当てたあと）の値。`changed` は `value` が `default` と違うこと。設定ファイルと同じ値にした項目は、`calibration.json` の `solver` から外れる
- `set_anchors` の `anchors` は id の順で返る。設定ファイルと同じ id の集まりに戻したときは `anchor_set` を保存せず、座標の上書き（`anchors`）だけが残る（`anchors_overridden` は座標が違うときだけ true）
- Anchor の組を変えると、自動校正の観測は捨てる（別の組の Anchor のものなので）。設定にない Anchor の電波が届いても、測位・ペア・DS-TWR・デバッグ画面のリンクには使わない
- 保存ファイルの `anchor_set` が 3 台に満たない・座標が分からない id を含むときは、その id を捨てて、3 台未満になれば組の上書きを使わない（設定ファイルの組）。`solver` の知らない・範囲外の項目は捨てる（ほかの項目は使う）
- `set_solver` で `link_correction` を変えると、基準点バイアスは学習したときの条件が変わるので消える。ほかの項目では残る
- 配信の品質判定（`publish.quality`）は、`min_anchors` を設定の Anchor の台数（`system.anchors_total`）でおさえる
- ValueError の文は日本語で、HTTP では 400 と `{"ok": false, "error": "…"}`

## 設定の保存・読み出し（2026-12-02。設定ページの「設定の保存・読み出し」タブ）
設定ページで決めた設定（`calibration*.json` の中身。リーグごと）を、名前をつけて残す・ファイルで持ち出す。
- `GET /api/settings/export` — 設定を 1 つのファイルにして返す（`Content-Disposition: attachment; filename="uwb-settings_<リーグ>_<日時>.json"`）。
  形: `{"format": "core-uwb-settings", "version": 1, "league": "core-2", "name": null, "exported_at": "…", "settings": {calibration.json の中身}}`
- `POST /api/calib/settings_import` `{"data": <書き出したファイルの中身>}` — その設定を使い始める。`calibration.json` そのもの（`format` なし）も読める。
  `{"applied": {anchors, references, tags, solver, field, points}}`（中身の要約。`anchors`・`references` は設定ファイルのままなら null）。
  別のリーグのファイル・別の種類のファイル・範囲外の値（strict な検査）は 400 で、何も変えない。読み込むと `calibration*.json` を置き換え、測位は作り直す（起動し直したのと同じ。基準点バイアスは座標が同じなら残る）
- 名前をつけた保存: 置き場は校正ファイルと同じフォルダの `presets/<リーグ>/<名前>.json`（書き出しと同じ形）。名前は 40 文字まで、`/ \ : * ? " < > |` と先頭の `.` は不可
  - `GET /api/presets` — `{"available", "writable", "dir", "league", "items": [{"name", "saved_at", "summary"}]}`（新しい順）。校正ファイルを使わない起動は `available: false`、再生（読み取り専用）は `writable: false`
  - `POST /api/calib/preset_save` `{"name"}` → `{"name", "overwritten"}`（同じ名前は上書き）
  - `POST /api/calib/preset_load` `{"name"}` → `{"name", "applied"}`（`settings_import` と同じ。ない名前・壊れたファイルは 400）
  - `POST /api/calib/preset_delete` `{"name"}`

## 会場シミュレータとの連携（2026-12-02）
`GET /api/calib` の `venue: {"proposal": {...}|null, "league": "core-2"}`、`/api/venue/*`。形は `docs/VENUE_LINK.md`。案は「編集欄に読み込む」→ 既存の `set_anchors`・`references` で適用する（新しい適用の経路は作っていない）。
