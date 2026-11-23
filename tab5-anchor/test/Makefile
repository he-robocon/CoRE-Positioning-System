# Anchor ファームのコアをホストPCでシミュレーションする
#   make            → sim_anchors をビルドして実行し、eval_sim.py で評価
CC     ?= gcc
CFLAGS += -std=gnu11 -O2 -Wall -Wextra -Wno-unused-parameter
ROOT   := ../..
INC    := -I../main -I$(ROOT)/uwbdrv -I$(ROOT)/uwbdrv/test -I$(ROOT)/rpi-tagd/src
SRCS   := sim_anchors.c ../main/anchor_core.c $(ROOT)/uwbdrv/dw3k.c $(ROOT)/uwbdrv/test/mock_chip.c \
          $(ROOT)/rpi-tagd/src/report.c
OUT    ?= out

run: sim_anchors
	mkdir -p $(OUT)
	./sim_anchors $(OUT)
	python3 eval_sim.py $(OUT)

sim_anchors: $(SRCS) ../main/anchor_core.h
	$(CC) $(CFLAGS) $(INC) -o $@ $(SRCS) -lm

clean:
	rm -rf sim_anchors $(OUT)

.PHONY: run clean
