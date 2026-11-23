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

COMMON = src/config.c src/gpio.c src/spi.c src/uwb_hw.c $(DRV)/dw3k.c
HDRS   = src/*.h $(DRV)/*.h

all: uwb-tagd uwb-probe

uwb-tagd: src/main.c src/report.c src/radio_fake.c src/radio_dw3k.c $(COMMON) $(HDRS)
	$(CC) $(CFLAGS) -o $@ src/main.c src/report.c src/radio_fake.c src/radio_dw3k.c $(COMMON) $(LDLIBS)

uwb-probe: src/probe.c $(COMMON) $(HDRS)
	$(CC) $(CFLAGS) -o $@ src/probe.c $(COMMON) $(LDLIBS)

test:
	$(MAKE) -C $(DRV) test

install: all
	install -m 755 uwb-tagd uwb-probe /usr/local/bin/
	[ -f /etc/uwb-tagd.conf ] || install -m 644 uwb-tagd.conf.example /etc/uwb-tagd.conf
	install -m 644 uwb-tagd.service /etc/systemd/system/
	systemctl daemon-reload

clean:
	rm -f uwb-tagd uwb-probe

.PHONY: all test install clean
