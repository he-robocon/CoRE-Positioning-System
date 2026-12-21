#!/usr/bin/env bash
# 実機なしで回せるテストをすべて実行する（Claude Code の作業の完了条件にも使う）
#   ./scripts/test_all.sh
set -euo pipefail
cd "$(dirname "$0")/.."
ok() { printf '\n\033[32m== %s: OK\033[0m\n' "$1"; }

echo "== terminal output is English (no Japanese in string literals; calibration page strings are marked '# ja:')"; python3 scripts/check_english.py >/tmp/t_english.log 2>&1 || { tail -40 /tmp/t_english.log; exit 1; }
ok "English output"

echo "== uwbdrv + rpi-tagd (driver mock test, uwb-probe check)"; make -s -C rpi-tagd all test >/tmp/t_rpi.log 2>&1 || { tail -40 /tmp/t_rpi.log; exit 1; }
grep -q "OK: 0 failed" /tmp/t_rpi.log && ok rpi-tagd

echo "== rpi setup scripts (setup.sh / set-role.sh; no root, board or systemd needed)"; bash rpi-tagd/setup/test_setup.sh >/tmp/t_setup.log 2>&1 || { tail -40 /tmp/t_setup.log; exit 1; }
ok "rpi setup scripts"

echo "== tab5-anchor (4 anchors on host)"; make -s -C tab5-anchor/test run >/tmp/t_tab5.log 2>&1 || { tail -40 /tmp/t_tab5.log; exit 1; }
ok tab5-anchor

echo "== simulator (60 s run)"; (cd simulator && python3 run_sim.py >/tmp/t_sim.log 2>&1) || { tail -40 /tmp/t_sim.log; exit 1; }
ok simulator

echo "== solver accuracy over 5 seeds (4 anchors RMS < 10 cm, 6 anchors <= 7.7 cm)"; python3 simulator/tune.py --seeds 1,2,3,4,5 --check >/tmp/t_tune.log 2>&1 || { tail -40 /tmp/t_tune.log; exit 1; }
ok "solver accuracy"

echo "== simulator EKF init"; python3 simulator/test_ekf_init.py >/tmp/t_ekf.log 2>&1 || { tail -40 /tmp/t_ekf.log; exit 1; }
ok "EKF init"

echo "== simulator motion (moving tags, about 25 s)"; python3 simulator/test_motion.py >/tmp/t_motion.log 2>&1 || { tail -40 /tmp/t_motion.log; exit 1; }
ok "motion"

echo "== layers: golden regression, observation (L1) and measurement (L2)"; python3 simulator/test_layers.py >/tmp/t_layers.log 2>&1 || { tail -40 /tmp/t_layers.log; exit 1; }
ok "layers"

echo "== simulator self-calibration (anchors without a tape measure)"; python3 simulator/test_selfcal.py >/tmp/t_selfcal.log 2>&1 || { tail -40 /tmp/t_selfcal.log; exit 1; }
ok "self-calibration"

echo "== simulator anchor link bias"; python3 simulator/test_link_bias.py >/tmp/t_link.log 2>&1 || { tail -40 /tmp/t_link.log; exit 1; }
ok "link bias"

echo "== simulator smoothing"; python3 simulator/test_smoothing.py >/tmp/t_smooth.log 2>&1 || { tail -40 /tmp/t_smooth.log; exit 1; }
ok "smoothing"

echo "== field map (rulebook fig 3-1), field CAD (STEP) boxes and heading estimate"; python3 simulator/test_field.py >/tmp/t_field.log 2>&1 && python3 simulator/test_step_boxes.py >/tmp/t_step.log 2>&1 && python3 simulator/test_heading.py >/tmp/t_heading.log 2>&1 || { tail -40 /tmp/t_field.log /tmp/t_step.log /tmp/t_heading.log; exit 1; }
ok "field map / CAD boxes / heading"

echo "== people occlusion model (anchor height vs people standing near anchors)"; python3 simulator/test_people.py >/tmp/t_people.log 2>&1 || { tail -40 /tmp/t_people.log; exit 1; }
ok "people occlusion"

echo "== server"; python3 server/test_live.py simulator/out/raw.log >/tmp/t_srv.log 2>&1 || { tail -40 /tmp/t_srv.log; exit 1; }
echo "== logging"; python3 server/test_logging.py simulator/out/raw.log >/tmp/t_log.log 2>&1 || { tail -40 /tmp/t_log.log; exit 1; }
python3 server/test_bias.py simulator/out/raw.log >/tmp/t_bias.log 2>&1 || { tail -40 /tmp/t_bias.log; exit 1; }
echo "== analyze_session"; python3 fieldtest/test_analyze_session.py simulator/out/raw.log >/tmp/t_an.log 2>&1 || { tail -40 /tmp/t_an.log; exit 1; }
echo "== export_dataset"; python3 fieldtest/test_export_dataset.py simulator/out/raw.log >/tmp/t_ds.log 2>&1 || { tail -40 /tmp/t_ds.log; exit 1; }
ok server

echo "== setup page backend (anchor count / ids / positions, solver settings, field size; saved per league)"; python3 server/test_setup.py simulator/out/raw.log >/tmp/t_setup_page.log 2>&1 || { tail -40 /tmp/t_setup_page.log; exit 1; }
ok "setup page backend"

echo "== tag source IP presets (register IPs before the RPis connect; match / mismatch; adopt)"; python3 server/test_ip_presets.py simulator/out/raw.log >/tmp/t_ip.log 2>&1 || { tail -40 /tmp/t_ip.log; exit 1; }
ok "IP presets"

echo "== tag use/don't use, and IP filter (track only Tags from their registered IP)"; python3 server/test_tag_enable.py simulator/out/raw.log >/tmp/t_enable.log 2>&1 || { tail -40 /tmp/t_enable.log; exit 1; }
ok "tag enable / IP filter"

echo "== settings save / load (named saves on this PC, export / import a file; per league)"; python3 server/test_settings_io.py simulator/out/raw.log >/tmp/t_settings_io.log 2>&1 || { tail -40 /tmp/t_settings_io.log; exit 1; }
ok "settings save / load"

echo "== venue simulator link (scenario out, proposal in, launch; the proposal never changes the live anchors)"; python3 server/test_venue_link.py >/tmp/t_venue.log 2>&1 || { tail -40 /tmp/t_venue.log; exit 1; }
ok "venue simulator link"

echo "== dummy robots (made-up robots while nothing is connected)"; python3 server/test_dummy.py simulator/out/raw.log >/tmp/t_dummy.log 2>&1 || { tail -40 /tmp/t_dummy.log; exit 1; }
ok "dummy robots"

echo "== load test (11 nodes x 20 Hz, 3x real time, latency p99 <= 50 ms)"; python3 server/bench.py --quick --speeds 3 >/tmp/t_bench.log 2>&1 || { tail -40 /tmp/t_bench.log; exit 1; }
ok "load test"

echo "== whole system (simulated radio -> 11 uwb-tagd -> server -> API; accuracy against the truth)"; python3 server/test_system.py simulator/out/raw.log >/tmp/t_system.log 2>&1 || { tail -40 /tmp/t_system.log; exit 1; }
ok "whole system"

echo "== server launcher (start-server.sh)"; bash server/test_start.sh simulator/out/raw.log >/tmp/t_start.log 2>&1 || { tail -40 /tmp/t_start.log; exit 1; }
ok "server launcher"

echo "== desktop app (desktop_app.py; opens a real window if a display is available)"; bash server/test_desktop.sh simulator/out/raw.log >/tmp/t_desktop.log 2>&1 || { tail -40 /tmp/t_desktop.log; exit 1; }
ok "desktop app"

echo "== desktop app starts the bridge to the referee system (--aref-mqtt; mosquitto if installed)"; python3 server/test_desktop_aref.py >/tmp/t_desktop_aref.log 2>&1 || { tail -40 /tmp/t_desktop_aref.log; exit 1; }
ok "desktop app + bridge"

echo "== calibration page (admin screen)"; python3 server/test_calib.py >/tmp/t_calib.log 2>&1 || { tail -40 /tmp/t_calib.log; exit 1; }
ok "calibration page"

echo "== tag registry (source IPs) and tag height input"; python3 server/test_tags.py simulator/out/raw.log >/tmp/t_tags.log 2>&1 || { tail -40 /tmp/t_tags.log; exit 1; }
ok "tag registry"

echo "== multiple reference nodes"; python3 server/test_refs.py simulator/out/raw.log >/tmp/t_refs.log 2>&1 || { tail -40 /tmp/t_refs.log; exit 1; }
ok "multiple references"

echo "== self-calibration in the server (calibration page)"; python3 server/test_autocal.py >/tmp/t_autocal.log 2>&1 || { tail -40 /tmp/t_autocal.log; exit 1; }
ok "server self-calibration"

echo "== robot speed limit"; python3 simulator/test_speed_limit.py >/tmp/t_spd.log 2>&1 || { tail -40 /tmp/t_spd.log; exit 1; }
echo "== change robot acceleration etc. keeps tracking"; python3 server/test_hot_solver.py simulator/out/raw.log >/tmp/t_hot.log 2>&1 || { tail -40 /tmp/t_hot.log; exit 1; }
echo "== reload settings from files"; python3 server/test_reload_settings.py >/tmp/t_reload.log 2>&1 || { tail -40 /tmp/t_reload.log; exit 1; }
echo "== reset positioning of selected tags"; python3 server/test_reset_tags.py simulator/out/raw.log >/tmp/t_reset.log 2>&1 || { tail -40 /tmp/t_reset.log; exit 1; }
echo "== distribution robot filter"; python3 server/test_publish_filter.py >/tmp/t_pubf.log 2>&1 || { tail -40 /tmp/t_pubf.log; exit 1; }
echo "== distribution API (UDP / WebSocket / HTTP)"; python3 server/test_publish.py simulator/out/raw.log >/tmp/t_pub.log 2>&1 || { tail -40 /tmp/t_pub.log; exit 1; }
ok "distribution API"
echo "== bridge to the referee system (send-only MQTT; fake broker and mosquitto)"; python3 server/test_aref_bridge.py simulator/out/raw.log >/tmp/t_aref.log 2>&1 || { tail -40 /tmp/t_aref.log; exit 1; }
echo "== referee system alive display (bridge status file -> dashboard)"; python3 server/test_aref_status.py >/tmp/t_aref_status.log 2>&1 || { tail -40 /tmp/t_aref_status.log; exit 1; }
echo "== received signal strength map (overlay data)"; python3 server/test_signal_map.py >/tmp/t_sigmap.log 2>&1 || { tail -40 /tmp/t_sigmap.log; exit 1; }
echo "== match recording, cut replay, report"; python3 server/test_matches.py >/tmp/t_matches.log 2>&1 || { tail -40 /tmp/t_matches.log; exit 1; }
ok "bridge to the referee system"

echo "== league switch (CoRE-1 / CoRE-2): config, field shape, server, per-league calibration files, logo"; python3 simulator/test_league.py >/tmp/t_lg1.log 2>&1 && python3 server/test_league.py simulator/out/raw.log >/tmp/t_lg2.log 2>&1 || { tail -40 /tmp/t_lg1.log /tmp/t_lg2.log; exit 1; }
ok "league switch"

echo "== fieldtest"; python3 fieldtest/test_fieldtest.py >/tmp/t_ft.log 2>&1 || { tail -40 /tmp/t_ft.log; exit 1; }
ok fieldtest

printf '\n\033[32mALL OK\033[0m\n'
