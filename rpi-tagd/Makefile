# uwb-tagd（Raspberry Pi 用）
#
#   make            # uwb-tagd と uwb-probe（ドライバ uwbdrv も一緒にビルド。外部ライブラリ不要）
#   make test       # ドライバのモックテスト
#   sudo make install
#
CC      ?= gcc
CFLAGS  ?= -O2 -g
DRV     := ../uwbdrv
CFLAGS  += -std=gnu11 -Wall -Wextra -Wno-unused-parameter -Isrc -I$(DRV)
LDLIBS  += -lm

COMMON = src/config.c src/log.c src/gpio.c src/spi.c src/uwb_hw.c $(DRV)/dw3k.c
HDRS   = src/*.h $(DRV)/*.h

all: uwb-tagd uwb-probe

uwb-tagd: src/main.c src/report.c src/radio_fake.c src/radio_dw3k.c src/sd_notify.c $(COMMON) $(HDRS)
	$(CC) $(CFLAGS) -o $@ src/main.c src/report.c src/radio_fake.c src/radio_dw3k.c src/sd_notify.c $(COMMON) $(LDLIBS)

uwb-probe: src/probe.c src/check_eval.c $(COMMON) $(HDRS)
	$(CC) $(CFLAGS) -o $@ src/probe.c src/check_eval.c $(COMMON) $(LDLIBS)

# uwb-probe check の判定部分を、シミュレータの受信データで試す（実機不要）
test/test_check: test/test_check.c src/check_eval.c src/check_eval.h
	$(CC) $(CFLAGS) -o $@ test/test_check.c src/check_eval.c $(LDLIBS)

# 設定ファイルの検査（実機不要）
test/test_config: test/test_config.c src/config.c src/config.h src/log.c
	$(CC) $(CFLAGS) -o $@ test/test_config.c src/config.c src/log.c $(LDLIBS)

# 途中まで開いた状態で閉じても落ちないこと（SPI はスタブ）
test/test_hw_close: test/test_hw_close.c src/uwb_hw.c src/gpio.c src/config.c src/log.c $(DRV)/dw3k.c $(HDRS)
	$(CC) $(CFLAGS) -o $@ test/test_hw_close.c src/uwb_hw.c src/gpio.c src/config.c src/log.c $(DRV)/dw3k.c $(LDLIBS)

# GPIO のイベントが無いとき、読み捨てで固まらないこと（パイプで代用）
test/test_gpio_drain: test/test_gpio_drain.c src/gpio.c src/gpio.h src/log.c
	$(CC) $(CFLAGS) -o $@ test/test_gpio_drain.c src/gpio.c src/log.c $(LDLIBS)

# systemd への通知（sd_notify）と journal 向けのログの優先度
test/test_sd_notify: test/test_sd_notify.c src/sd_notify.c src/sd_notify.h src/log.c src/log.h
	$(CC) $(CFLAGS) -o $@ test/test_sd_notify.c src/sd_notify.c src/log.c $(LDLIBS)

test: uwb-tagd uwb-probe test/test_check test/test_config test/test_hw_close test/test_gpio_drain test/test_sd_notify
	$(MAKE) -C $(DRV) test
	./test/test_config uwb-tagd.conf.example
	./test/test_hw_close
	./test/test_gpio_drain
	./test/test_sd_notify
	./uwb-tagd -t -c test/fake.conf
	./test/test_install.sh
	python3 ../fieldtest/simulate_session.py --out test/sim >/dev/null
	python3 tools/log_to_frames.py test/sim/session.log --node 1 --out test/frames_t1.txt
	./test/test_check test/frames_t1.txt

install: all
	install -m 755 uwb-tagd uwb-probe /usr/local/bin/
	[ -f /etc/uwb-tagd.conf ] || install -m 644 uwb-tagd.conf.example /etc/uwb-tagd.conf
	install -m 644 uwb-tagd.service /etc/systemd/system/
	systemctl daemon-reload

clean:
	rm -f uwb-tagd uwb-probe test/test_check test/test_config test/test_hw_close test/test_gpio_drain test/test_sd_notify test/frames_*.txt; rm -rf test/sim

.PHONY: all test install clean
