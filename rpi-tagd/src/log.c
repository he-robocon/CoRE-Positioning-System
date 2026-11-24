#include "log.h"

#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>

static int g_journal = 0;

void log_init(void)
{
    g_journal = 0;
    const char *js = getenv("JOURNAL_STREAM");
    unsigned long long dev, ino;
    struct stat st;
    if (js && sscanf(js, "%llu:%llu", &dev, &ino) == 2 && fstat(2, &st) == 0 &&
        (unsigned long long)st.st_dev == dev && (unsigned long long)st.st_ino == ino)
        g_journal = 1;
}

void log_msg(int prio, const char *fmt, ...)
{
    /* 1行を1回の書き込みにまとめる（途中で他の出力と混ざらないように） */
    char buf[1024];
    int n = g_journal ? snprintf(buf, sizeof buf, "<%d>", prio) : 0;
    va_list ap;
    va_start(ap, fmt);
    int m = vsnprintf(buf + n, sizeof buf - (size_t)n, fmt, ap);
    va_end(ap);
    size_t len = (size_t)n + (m < 0 ? 0 : (size_t)m);
    if (len > sizeof buf - 2)
        len = sizeof buf - 2;
    if (len == 0 || buf[len - 1] != '\n')
        buf[len++] = '\n';
    fwrite(buf, 1, len, stderr);
}

void log_lines(int prio, const char *text)
{
    for (const char *p = text; *p;) {
        const char *e = strchr(p, '\n');
        int L = e ? (int)(e - p) : (int)strlen(p);
        if (L)
            log_msg(prio, "%.*s", L, p);
        p += L + (e ? 1 : 0);
    }
}
