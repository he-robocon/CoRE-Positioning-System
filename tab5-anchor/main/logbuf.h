/* 直近のログを覚えておく（画面のログページに出すため）
 *
 * ESP_LOG の出力を横取りして、色の制御文字を取り、ASCII 以外を '?' にして、リングバッファに入れる。
 * 元の出力（USB シリアル）はそのまま出し続ける。ログの行の先頭は「I (1234) tag: ...」で、
 * (1234) が起動からのミリ秒（タイムスタンプ）。
 */
#pragma once
#include <stdbool.h>
#include <stdint.h>

#define LOGBUF_LINES 64
#define LOGBUF_LEN   120

typedef struct {
    char level;               /* 'E' 'W' 'I' 'D' 'V'（行の先頭の文字） */
    char text[LOGBUF_LEN];
} log_line_t;

void logbuf_start(void);                               /* ESP_LOG の横取りを始める（ESP-IDF のみ） */
uint32_t logbuf_total(void);                           /* これまでに入った行数 */
bool logbuf_get(uint32_t back, log_line_t *out);       /* back=0 が最新。なければ false */
