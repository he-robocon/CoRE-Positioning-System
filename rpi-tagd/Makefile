# uwb-tagd（Raspberry Pi 用）
#
#   make                                   # 疑似無線のみ（ドライバ不要）。uwb-probe も作る
#   make RADIO_QORVO=1 DRIVER_DIR=third_party/dw3000   # Qorvo ドライバ込みでビルド
#   sudo make install                      # /usr/local/bin と /etc/uwb-tagd.conf、systemd
#
CC      ?= gcc
CFLAGS  ?= -O2 -g
CFLAGS  += -std=gnu11 -Wall -Wextra -Wno-unused-parameter -Isrc
LDLIBS  += -lm

RADIO_QORVO ?= 0
DRIVER_DIR  ?= third_party/dw3000

SRCS = src/main.c src/config.c src/report.c src/gpio.c src/spi.c src/radio_fake.c src/radio_qorvo.c
CFLAGS += -DWITH_QORVO=$(RADIO_QORVO)
ifeq ($(RADIO_QORVO),1)
  # ドライバの .c をすべてリンクする（examples やプラットフォーム依存のファイルは除いておくこと）
  DRV_SRCS := $(shell find $(DRIVER_DIR) -name '*.c')
  DRV_INCS := $(sort $(dir $(shell find $(DRIVER_DIR) -name '*.h')))
  SRCS   += $(DRV_SRCS)
  CFLAGS += $(addprefix -I,$(DRV_INCS))
endif

all: uwb-tagd uwb-probe

uwb-tagd: $(SRCS) src/*.h
	$(CC) $(CFLAGS) -o $@ $(SRCS) $(LDLIBS)

uwb-probe: src/probe.c src/config.c src/gpio.c src/spi.c src/*.h
	$(CC) $(CFLAGS) -o $@ src/probe.c src/config.c src/gpio.c src/spi.c $(LDLIBS)

install: all
	install -m 755 uwb-tagd uwb-probe /usr/local/bin/
	[ -f /etc/uwb-tagd.conf ] || install -m 644 uwb-tagd.conf.example /etc/uwb-tagd.conf
	install -m 644 uwb-tagd.service /etc/systemd/system/
	systemctl daemon-reload

clean:
	rm -f uwb-tagd uwb-probe

.PHONY: all install clean
