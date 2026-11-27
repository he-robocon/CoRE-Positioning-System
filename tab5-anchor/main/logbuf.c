#include "logbuf.h"

#include <stdarg.h>
#include <stdio.h>
#include <string.h>

#include "esp_log.h"
#include "freertos/FreeRTOS.h"

static log_line_t s_ring[LOGBUF_LINES];
static volatile uint32_t s_total;
static portMUX_TYPE s_mux = portMUX_INITIALIZER_UNLOCKED;
static vprintf_like_t s_prev;

static int hook(const char *fmt, va_list ap)
{
    va_list ap2;
    va_copy(ap2, ap);
    int n = s_prev ? s_prev(fmt, ap) : vprintf(fmt, ap);
    char raw[LOGBUF_LEN + 40];
    vsnprintf(raw, sizeof raw, fmt, ap2);
    va_end(ap2);

    char clean[LOGBUF_LEN];
    size_t o = 0;
    for (const char *p = raw; *p && o < sizeof clean - 1; p++) {
        if (*p == '\x1b') {                 /* 色の制御文字（ESC [ ... m）を飛ばす */
            while (*p && *p != 'm')
                p++;
            if (!*p)
                break;
            continue;
        }
        if (*p == '\n' || *p == '\r')
            continue;
        clean[o++] = (*p >= 0x20 && *p < 0x7F) ? *p : '?';   /* 画面のフォントは ASCII だけ */
    }
    clean[o] = 0;
    if (o == 0)
        return n;

    portENTER_CRITICAL(&s_mux);
    log_line_t *l = &s_ring[s_total % LOGBUF_LINES];
    memcpy(l->text, clean, o + 1);
    l->level = clean[0];
    s_total++;
    portEXIT_CRITICAL(&s_mux);
    return n;
}

void logbuf_start(void)
{
    s_prev = esp_log_set_vprintf(hook);
}

uint32_t logbuf_total(void) { return s_total; }

bool logbuf_get(uint32_t back, log_line_t *out)
{
    bool ok = false;
    portENTER_CRITICAL(&s_mux);
    if (back < s_total && back < LOGBUF_LINES) {
        *out = s_ring[(s_total - 1 - back) % LOGBUF_LINES];
        ok = true;
    }
    portEXIT_CRITICAL(&s_mux);
    return ok;
}
