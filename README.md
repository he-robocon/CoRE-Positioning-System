# CoRE-Positioning-System

CoRE向けのUWB位置測位システム（ダウンリンクTDoA＋基準点補正、位置の計算は測位サーバ）。

| ディレクトリ | 内容 |
|---|---|
| `server/` | リアルタイム測位サーバと Web ダッシュボード（Python）。UDP で受信 → 位置の計算 → 表示・記録 |
| `simulator/` | 物理シミュレータと測位サーバの実装（Python）。パケット仕様どおりのバイト列を生成・解析し、TDoA・基準点補正・EKF・Anchor座標の校正を検証する |
| `uwbdrv/` | Stamp UWB（QM33120W / DW3000系）の自作ドライバ（C）。RPi と Tab5 で共通 |
| `rpi-tagd/` | Tag・基準点（Raspberry Pi）のデーモン（C）。UWBの受信データをUDPでサーバへ送る |
| `fieldtest/` | 実機試験の手順（`PROCEDURE.md`）とツール。アンテナ遅延の校正、RPi 1台での静止点の精度評価 |
| `tab5-anchor/` | Anchor（Tab5、ESP-IDF）のファームウェア。時間枠どおりの送信と、他のAnchorの受信時刻の記録 |

開発の約束ごとは `CLAUDE.md`、設計の要点は `docs/ARCHITECTURE.md`、作業の仕様書は `docs/tasks/`、手元の PC での始め方は `docs/LOCAL_SETUP.md`。
全テストは `./scripts/test_all.sh`。

元の設計資料（設計メモ・パケット仕様・立ち上げ計画）は claude.ai のプロジェクト「CoRE-Positioning-System」の `design/` にある。

## ハードウェア
- Anchor: M5 Stamp UWB（QM33120W）＋ Tab5 ×4〜6（ネットワークなし）
- Tag: Stamp UWB ＋ Raspberry Pi ×10（6GHz帯Wi-Fi）
- 基準点: Stamp UWB ＋ Raspberry Pi ×1
