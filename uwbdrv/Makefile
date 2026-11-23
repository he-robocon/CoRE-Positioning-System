# uwbdrv: ホストPCでのテスト
CC     ?= gcc
CFLAGS += -std=gnu11 -Wall -Wextra -O1 -g

test: test/test_dw3k
	./test/test_dw3k

test/test_dw3k: dw3k.c dw3k.h dw3k_regs.h test/mock_chip.c test/mock_chip.h test/test_dw3k.c
	$(CC) $(CFLAGS) -o $@ dw3k.c test/mock_chip.c test/test_dw3k.c -lm

clean:
	rm -f test/test_dw3k

.PHONY: test clean
