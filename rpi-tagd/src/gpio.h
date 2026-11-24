/* Linux GPIO キャラクタデバイス（uAPI v2）の薄いラッパー。
 * libgpiod を使わないので、Raspberry Pi OS のバージョン（libgpiod v1/v2）に依存しない。 */
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct {
    int fd;          /* ラインリクエストの fd（エッジ待ちでは poll に使える） */
    unsigned offset;
} gpio_line_t;

/* chip: "/dev/gpiochip0" など。consumer はデバッグ用の名前 */
int  gpio_open_output(gpio_line_t *l, const char *chip, unsigned offset, int initial, const char *consumer);
int  gpio_open_input(gpio_line_t *l, const char *chip, unsigned offset, const char *consumer);
/* 立ち上がりエッジのイベントを有効にした入力（DW3000のIRQはアクティブHigh） */
int  gpio_open_rising_edge(gpio_line_t *l, const char *chip, unsigned offset, const char *consumer);
int  gpio_set(gpio_line_t *l, int value);
int  gpio_get(gpio_line_t *l);
/* 溜まっているエッジイベントを読み捨てる（poll で起きた後に呼ぶ） */
int  gpio_drain_events(gpio_line_t *l);
void gpio_close(gpio_line_t *l);

/* 起動前の確認用。チップのライン数とラベル（"pinctrl-rp1" など）を返す。失敗で -1 */
int  gpio_chip_info(const char *chip, char *label, size_t label_len);
/* ラインを誰かが使っているか。1: 使用中（consumer に使用者名）、0: 空き、-1: 失敗 */
int  gpio_line_user(const char *chip, unsigned offset, char *consumer, size_t len);
