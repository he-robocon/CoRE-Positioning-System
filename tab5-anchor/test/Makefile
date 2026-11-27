# Anchor ファームのコアをホストPCでシミュレーションする
#   make            → sim_anchors をビルドして実行し、eval_sim.py で評価
CC     ?= gcc
CFLAGS += -std=gnu11 -O2 -Wall -Wextra -Wno-unused-parameter
ROOT   := ../..
INC    := -I../main -I$(ROOT)/uwbdrv -I$(ROOT)/uwbdrv/test -I$(ROOT)/rpi-tagd/src
SRCS   := sim_anchors.c ../main/anchor_core.c ../main/anchor_cal.c $(ROOT)/uwbdrv/dw3k.c $(ROOT)/uwbdrv/test/mock_chip.c \
          $(ROOT)/rpi-tagd/src/report.c
OUT    ?= out

battery: test_battery.c ../main/battery.h
	$(CC) $(CFLAGS) -I../main -o test_battery test_battery.c
	./test_battery

cal: test_cal.c ../main/anchor_cal.c ../main/anchor_cal.h
	$(CC) $(CFLAGS) $(INC) -I../main -o test_cal test_cal.c ../main/anchor_cal.c -lm
	./test_cal

run: sim_anchors battery cal
	mkdir -p $(OUT) $(OUT)/collide
	./sim_anchors $(OUT)
	python3 eval_sim.py $(OUT)
	@echo "== Anchor 0 の最初の送信が Anchor 1 の送信と重なる時刻に再起動する場合"
	SIM_COLLIDE=1 ./sim_anchors $(OUT)/collide
	python3 eval_sim.py $(OUT)/collide
	@echo "== 校正の配置（A0 を 0 m として 1 m ごとに一直線。アンテナの本当の遅延が Anchor ごとに違う）"
	mkdir -p $(OUT)/line $(OUT)/line_after
	SIM_LINE=1 ./sim_anchors $(OUT)/line
	python3 eval_cal.py $(OUT)/line
	@echo "== 解いた遅延を設定したあと、同じ配置で確かめ直す"
	SIM_LINE=1 SIM_CFG_DELTAS=$$(cat $(OUT)/line/apply.txt) ./sim_anchors $(OUT)/line_after
	python3 eval_cal.py $(OUT)/line_after --verify

sim_anchors: $(SRCS) ../main/anchor_core.h
	$(CC) $(CFLAGS) $(INC) -o $@ $(SRCS) -lm

clean:
	rm -rf sim_anchors test_battery test_cal ui_render lvobj $(OUT)

.PHONY: run clean battery cal

# ---- 画面の描画確認（実際の LVGL 9 で描いて PNG にする） ----
#   make ui LVGL_DIR=/path/to/lvgl   （lvgl の release/v9.2 を clone したもの）
LVGL_DIR ?= ../../../lvgl
LVFLAGS  := -DLV_CONF_SKIP -DLV_COLOR_DEPTH=32 -DLV_MEM_SIZE=4194304 \
            -DLV_FONT_MONTSERRAT_14=1 -DLV_FONT_MONTSERRAT_20=1 -DLV_FONT_MONTSERRAT_24=1 \
            -DLV_FONT_MONTSERRAT_28=1 -DLV_FONT_MONTSERRAT_36=1 -DLV_FONT_MONTSERRAT_48=1
LV_SRCS  := $(shell find $(LVGL_DIR)/src -name '*.c' 2>/dev/null)
LV_OBJS  := $(patsubst $(LVGL_DIR)/%.c,lvobj/%.o,$(LV_SRCS))

lvobj/%.o: $(LVGL_DIR)/%.c
	@mkdir -p $(dir $@)
	@$(CC) -O1 -c $(LVFLAGS) -I$(dir $(LVGL_DIR)) -I$(LVGL_DIR) $< -o $@

UI_FONTS := $(wildcard ../components/anchor_ui/fonts/*.c)
ui_render: ui_render.c ../components/anchor_ui/anchor_ui_view.c ../components/anchor_ui/anchor_ui.h ../main/anchor_cal.c $(UI_FONTS) $(LV_OBJS)
	$(CC) $(CFLAGS) $(LVFLAGS) -I$(LVGL_DIR) -I../main -I$(ROOT)/uwbdrv -I../components/anchor_ui -o $@ \
	    ui_render.c ../components/anchor_ui/anchor_ui_view.c ../main/anchor_cal.c $(UI_FONTS) $(LV_OBJS) -lm

ui: ui_render
	mkdir -p $(OUT)
	./ui_render
	python3 ui_compose.py $(OUT) $(OUT)

.PHONY: ui
