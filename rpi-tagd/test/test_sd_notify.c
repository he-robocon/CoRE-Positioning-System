/* sd_notify（systemd への通知）と、journal 向けのログの優先度のテスト（実機・systemd 不要）
 *   ./test/test_sd_notify
 * systemd の代わりに自分で Unix ドメインソケットを開き、届いた文を確かめる */
#define _GNU_SOURCE
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#include "../src/log.h"
#include "../src/sd_notify.h"

static int bad = 0;
#define CHECK(cond, msg) do { int ok_ = (cond); printf("  %s %s\n", ok_ ? "ok  " : "FAIL", msg); bad += !ok_; } while (0)

/* systemd 役: path（'@' で始まれば抽象名前空間）でデータグラムを待つ */
static int listen_at(const char *path)
{
    int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
    struct sockaddr_un a = { .sun_family = AF_UNIX };
    size_t n = strlen(path);
    memcpy(a.sun_path, path, n);
    socklen_t len = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + n);
    if (path[0] == '@')
        a.sun_path[0] = 0;
    else
        len++, unlink(path);
    if (bind(fd, (struct sockaddr *)&a, len) < 0) { perror("bind"); exit(2); }
    return fd;
}

static int recv_is(int fd, const char *want)
{
    char buf[600];
    ssize_t n = recv(fd, buf, sizeof buf - 1, MSG_DONTWAIT);
    if (n < 0) { printf("       (nothing received)\n"); return 0; }
    buf[n] = 0;
    if (strcmp(buf, want)) { printf("       got '%s'\n", buf); return 0; }
    return 1;
}

static char *read_file(const char *path)
{
    static char buf[4096];
    FILE *f = fopen(path, "r");
    size_t n = fread(buf, 1, sizeof buf - 1, f);
    fclose(f);
    buf[n] = 0;
    return buf;
}

int main(void)
{
    char pid[32];
    snprintf(pid, sizeof pid, "%d", (int)getpid());

    /* ---- systemd の外 ---- */
    unsetenv("NOTIFY_SOCKET"); unsetenv("WATCHDOG_USEC"); unsetenv("WATCHDOG_PID");
    CHECK(sdn_init() == 0, "no NOTIFY_SOCKET -> not under systemd");
    CHECK(sdn_send("READY=1") == 0, "send without socket is a no-op");
    CHECK(sdn_watchdog_usec() == 0, "no WATCHDOG_USEC -> watchdog off");

    /* ---- ファイルのソケット ---- */
    char path[64];
    snprintf(path, sizeof path, "/tmp/test_sdn_%d.sock", (int)getpid());
    int fd = listen_at(path);
    setenv("NOTIFY_SOCKET", path, 1);
    setenv("WATCHDOG_USEC", "5000000", 1);
    setenv("WATCHDOG_PID", pid, 1);
    CHECK(sdn_init() == 1, "NOTIFY_SOCKET path socket");
    CHECK(sdn_watchdog_usec() == 5000000, "WATCHDOG_USEC=5000000 for this pid");
    sdn_send("READY=1");
    CHECK(recv_is(fd, "READY=1"), "READY=1 arrives");
    sdn_sendf("STATUS=rx %u/s", 80u);
    CHECK(recv_is(fd, "STATUS=rx 80/s"), "STATUS formatted");
    sdn_send("WATCHDOG=1");
    CHECK(recv_is(fd, "WATCHDOG=1"), "WATCHDOG=1 arrives");
    close(fd);
    unlink(path);

    /* ---- 抽象名前空間（systemd が普段使う形 "@/org/freedesktop/systemd1/notify/..."） ---- */
    char abs[64];
    snprintf(abs, sizeof abs, "@test_sdn_%d", (int)getpid());
    fd = listen_at(abs);
    setenv("NOTIFY_SOCKET", abs, 1);
    setenv("WATCHDOG_PID", "1", 1);   /* 他のプロセス向けのウォッチドッグ */
    CHECK(sdn_init() == 1, "abstract socket");
    CHECK(sdn_watchdog_usec() == 0, "WATCHDOG_PID of another process -> watchdog off");
    sdn_send("STOPPING=1");
    CHECK(recv_is(fd, "STOPPING=1"), "message over abstract socket");
    close(fd);
    sdn_close();

    setenv("NOTIFY_SOCKET", "vsock:2:1234", 1);
    CHECK(sdn_init() == -1, "unsupported address form is reported");
    setenv("WATCHDOG_USEC", "abc", 1);
    unsetenv("WATCHDOG_PID");
    sdn_init();
    CHECK(sdn_watchdog_usec() == 0, "broken WATCHDOG_USEC -> off");

    /* ---- ログの優先度: stderr が journal のときだけ "<N>" を付ける ---- */
    char lpath[64];
    snprintf(lpath, sizeof lpath, "/tmp/test_log_%d.txt", (int)getpid());
    fflush(stderr);
    int saved = dup(2);
    FILE *lf = fopen(lpath, "w");
    dup2(fileno(lf), 2);
    struct stat st;
    fstat(2, &st);
    char js[64];
    snprintf(js, sizeof js, "%llu:%llu", (unsigned long long)st.st_dev, (unsigned long long)st.st_ino);
    setenv("JOURNAL_STREAM", js, 1);
    log_init();
    log_err("radio: reset failed (%d)", 3);
    log_info("stats: ok");
    log_lines(LOG_ERR, "a: 1\nb: 2\n");
    unsetenv("JOURNAL_STREAM");
    log_init();
    log_warn("plain");
    fflush(stderr);
    dup2(saved, 2);
    fclose(lf);
    const char *got = read_file(lpath);
    const char *want = "<3>radio: reset failed (3)\n<6>stats: ok\n<3>a: 1\n<3>b: 2\nplain\n";
    CHECK(!strcmp(got, want), "journal gets <prio> prefixes, terminal does not");
    if (strcmp(got, want))
        printf("       got:\n%s", got);
    unlink(lpath);

    printf("\n%s: %d failed\n", bad ? "NG" : "OK", bad);
    return bad ? 1 : 0;
}
