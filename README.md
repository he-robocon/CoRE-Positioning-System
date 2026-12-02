# CoRE-Positioning-System

<!-- バッジの <org> は、GitHub に push する先（docs/LOCAL_SETUP.md の「GitHub に置く」）の組織名・ユーザー名に直す。
     workflow は .github/workflows/test.yml（実機なしの全テスト）と tab5-build.yml（Tab5 ファームのビルド） -->
[![test](https://github.com/<org>/CoRE-Positioning-System/actions/workflows/test.yml/badge.svg)](https://github.com/<org>/CoRE-Positioning-System/actions/workflows/test.yml)
[![tab5-build](https://github.com/<org>/CoRE-Positioning-System/actions/workflows/tab5-build.yml/badge.svg)](https://github.com/<org>/CoRE-Positioning-System/actions/workflows/tab5-build.yml)

CoRE向けのUWB位置測位システム（ダウンリンクTDoA＋基準点補正、位置の計算は測位サーバ）。

| ディレクトリ | 内容 |
|---|---|
| `server/` | リアルタイム測位サーバと Web ダッシュボード（Python）。UDP で受信 → 位置の計算 → 表示・記録 |
| `simulator/` | 物理シミュレータと測位サーバの実装（Python）。パケット仕様どおりのバイト列を生成・解析し、TDoA・基準点補正・EKF・Anchor座標の校正を検証する |
| `uwbdrv/` | Stamp UWB（QM33120W / DW3000系）の自作ドライバ（C）。RPi と Tab5 で共通 |
| `rpi-tagd/` | Tag・基準点（Raspberry Pi）のデーモン（C）。UWBの受信データをUDPでサーバへ送る |
| `fieldtest/` | 実機試験の手順（`PROCEDURE.md`）とツール。アンテナ遅延の校正、RPi 1台での静止点の精度評価 |
| `tab5-anchor/` | Anchor（Tab5、ESP-IDF）のファームウェア。時間枠どおりの送信と、他のAnchorの受信時刻の記録 |

## システムを動かす
実機なしで、電波だけをシミュレータにして全体（`uwb-tagd` × 11 → サーバ → ダッシュボード・API）を動かせる。
```bash
(cd simulator && python3 run_sim.py)     # 初回だけ
./scripts/run_system.py demo --open      # 止めるのは Ctrl+C
./scripts/test_all.sh                    # 全部の試験（約 4 分）
```
実機での立ち上げ順・本番中に見るところ・まだ確かめていないことは `docs/OPERATION.md`。

開発の約束ごとは `CLAUDE.md`、設計の要点は `docs/ARCHITECTURE.md`、作業の仕様書は `docs/tasks/`、手元の PC での始め方は `docs/LOCAL_SETUP.md`。
全テストは `./scripts/test_all.sh`。

元の設計資料（設計メモ・パケット仕様・立ち上げ計画）は claude.ai のプロジェクト「CoRE-Positioning-System」の `design/` にある。

## ハードウェア
- Anchor: M5 Stamp UWB（QM33120W）＋ Tab5 ×4〜6（ネットワークなし）
- Tag: Stamp UWB ＋ Raspberry Pi ×10（6GHz帯Wi-Fi）
- 基準点: Stamp UWB ＋ Raspberry Pi ×1

## CI（GitHub Actions）
push と pull request のたびに、次の 2 つが自動で動く（`.github/workflows/`）。実機は使わない。
| workflow | 内容 |
|---|---|
| `test.yml` | Python 3.11 で `./scripts/test_all.sh`（シミュレータ・サーバ・fieldtest・ドライバ・RPi のセットアップスクリプト・Tab5 のホスト試験）。失敗時は各試験のログを artifact に残す |
| `tab5-build.yml` | コンテナ `espressif/idf:v5.4.4` で Tab5 ファームを、画面あり・画面なしの 2 通りでビルド。`.bin`（アプリ・bootloader・partition-table・`flasher_args.json`）を artifact に残す。画面ありは、おまけに LVGL で描いた画面の PNG も残す（落ちても無視） |

- **まだ GitHub 上では動かしていない**（このリポジトリの `origin` は GitHub ではなく bundle ファイル）。push したら、2 つとも緑になるか確かめる
- 部品レジストリ（`espressif/m5stack_tab5` など）の取得で画面ありのビルドが落ちたら、`tab5-anchor/components/anchor_ui/idf_component.yml` の版の指定を直し、
  `tab5-anchor/README.md` の「部品の版」と、ここに直したことを書く
- IDF のコンテナの版を変えるときは、`tab5-anchor/README.md`（v5.4.2 では画面ありが通らない）も読む
