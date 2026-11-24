#include "sd_notify.h"

#include <errno.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

static int g_fd = -1;
static struct sockaddr_un g_addr;
static socklen_t g_addr_len;
static uint64_t g_wd_usec;

int sdn_init(void)
{
    sdn_close();
    g_wd_usec = 0;

    /* ウォッチドッグ: WATCHDOG_PID があれば、それが自分のときだけ有効 */
    const char *wd = getenv("WATCHDOG_USEC"), *wpid = getenv("WATCHDOG_PID");
    if (wd && *wd) {
        char *end;
        unsigned long long v = strtoull(wd, &end, 10);
        int pid_ok = !wpid || !*wpid || strtol(wpid, NULL, 10) == (long)getpid();
        if (!*end && v > 0 && pid_ok)
            g_wd_usec = v;
    }

    const char *path = getenv("NOTIFY_SOCKET");
    if (!path || !*path)
        return 0;
    size_t n = strlen(path);
    if ((path[0] != '/' && path[0] != '@') || n >= sizeof g_addr.sun_path)
        return -1;   /* vsock: など、この実装が扱わない形式 */
    memset(&g_addr, 0, sizeof g_addr);
    g_addr.sun_family = AF_UNIX;
    memcpy(g_addr.sun_path, path, n);
    if (path[0] == '@')
        g_addr.sun_path[0] = 0;   /* 先頭 '@' は抽象名前空間（ファイルを作らないソケット） */
    g_addr_len = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + n + (path[0] == '/' ? 1 : 0));
    g_fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    return g_fd < 0 ? -1 : 1;
}

int sdn_send(const char *msg)
{
    if (g_fd < 0)
        return 0;
    ssize_t r = sendto(g_fd, msg, strlen(msg), MSG_NOSIGNAL, (struct sockaddr *)&g_addr, g_addr_len);
    return r == (ssize_t)strlen(msg) ? 0 : -1;
}

int sdn_sendf(const char *fmt, ...)
{
    if (g_fd < 0)
        return 0;
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(buf, sizeof buf, fmt, ap);
    va_end(ap);
    return sdn_send(buf);
}

uint64_t sdn_watchdog_usec(void) { return g_wd_usec; }

void sdn_close(void)
{
    if (g_fd >= 0)
        close(g_fd);
    g_fd = -1;
}
