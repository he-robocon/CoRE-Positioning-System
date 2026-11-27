#!/usr/bin/env bash
# 実機なしで回せるテストをすべて実行する（Claude Code の作業の完了条件にも使う）
#   ./scripts/test_all.sh
set -euo pipefail
cd "$(dirname "$0")/.."
ok() { printf '\n\033[32m== %s: OK\033[0m\n' "$1"; }

echo "== uwbdrv + rpi-tagd (driver mock test, uwb-probe check)"; make -s -C rpi-tagd all test >/tmp/t_rpi.log 2>&1 || { tail -40 /tmp/t_rpi.log; exit 1; }
grep -q "OK: 0 failed" /tmp/t_rpi.log && ok rpi-tagd

echo "== tab5-anchor (4 anchors on host)"; make -s -C tab5-anchor/test run >/tmp/t_tab5.log 2>&1 || { tail -40 /tmp/t_tab5.log; exit 1; }
ok tab5-anchor

echo "== simulator (60 s run)"; (cd simulator && python3 run_sim.py >/tmp/t_sim.log 2>&1) || { tail -40 /tmp/t_sim.log; exit 1; }
ok simulator

echo "== simulator EKF init"; python3 simulator/test_ekf_init.py >/tmp/t_ekf.log 2>&1 || { tail -40 /tmp/t_ekf.log; exit 1; }
ok "EKF init"

echo "== simulator motion (moving tags, about 25 s)"; python3 simulator/test_motion.py >/tmp/t_motion.log 2>&1 || { tail -40 /tmp/t_motion.log; exit 1; }
ok "motion"

echo "== simulator anchor link bias"; python3 simulator/test_link_bias.py >/tmp/t_link.log 2>&1 || { tail -40 /tmp/t_link.log; exit 1; }
ok "link bias"

echo "== simulator smoothing"; python3 simulator/test_smoothing.py >/tmp/t_smooth.log 2>&1 || { tail -40 /tmp/t_smooth.log; exit 1; }
ok "smoothing"

echo "== server"; python3 server/test_live.py simulator/out/raw.log >/tmp/t_srv.log 2>&1 || { tail -40 /tmp/t_srv.log; exit 1; }
python3 server/test_bias.py simulator/out/raw.log >/tmp/t_bias.log 2>&1 || { tail -40 /tmp/t_bias.log; exit 1; }
ok server

echo "== calibration page (admin screen)"; python3 server/test_calib.py >/tmp/t_calib.log 2>&1 || { tail -40 /tmp/t_calib.log; exit 1; }
ok "calibration page"

echo "== fieldtest"; python3 fieldtest/test_fieldtest.py >/tmp/t_ft.log 2>&1 || { tail -40 /tmp/t_ft.log; exit 1; }
ok fieldtest

printf '\n\033[32mALL OK\033[0m\n'
