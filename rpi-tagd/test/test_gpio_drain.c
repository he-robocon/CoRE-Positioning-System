/* gpio_drain_events() が「イベントが無いとき」に固まらないことの試験（実機不要）
 *   ./test/test_gpio_drain
 * 以前は、GPIO のラインの fd がブロックする設定のまま read() していた。
 * Anchor の電波が来ていない（IRQ が出ない）と、メインループが poll のタイムアウトで起きて
 * read() に入り、そこで止まった。systemd のウォッチドッグ通知が止まって、約5秒ごとに落とされた
 * （2026-11-28、実機 core-rpi10 の journal）。
 * 本物の GPIO の代わりにパイプを使う（GPIO の fd と同じく、イベント構造体を読み出す形）。
 * 固まったときにテストごと止まらないよう、alarm で失敗にする。 */
#define _GNU_SOURCE
#include <linux/gpio.h>
#include <signal.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

#include "../src/gpio.h"

static int bad = 0;
#define CHECK(cond, msg) do { int ok_ = (cond); printf("  %s %s\n", ok_ ? "ok  " : "FAIL", msg); bad += !ok_; } while (0)

static void on_alarm(int sig)
{
    (void)sig;
    static const char m[] = "  FAIL gpio_drain_events が固まった（イベントが無いのに read で待っている）\n";
    if (write(1, m, sizeof m - 1) < 0) { /* 何もできない */ }
    _exit(1);
}

static void put_events(int fd, int n)
{
    struct gpio_v2_line_event ev;
    memset(&ev, 0, sizeof ev);
    for (int i = 0; i < n; i++)
        if (write(fd, &ev, sizeof ev) != (ssize_t)sizeof ev)
            bad++;
}

int main(void)
{
    signal(SIGALRM, on_alarm);
    int p[2];
    if (pipe(p) < 0) {
        perror("pipe");
        return 1;
    }
    gpio_line_t l = { .fd = p[0], .offset = 0 };

    alarm(3);
    printf("イベントが無いとき\n");
    CHECK(gpio_drain_events(&l) == 0, "待たずに 0 を返す");

    printf("イベントが 2 つあるとき\n");
    put_events(p[1], 2);
    CHECK(gpio_drain_events(&l) == 2, "2 つ読み捨てる");
    CHECK(gpio_drain_events(&l) == 0, "そのあとは空");

    /* 読み出しバッファ（16 個）ちょうど・それ以上のとき、空になるまで読んで、最後に固まらない */
    printf("イベントが 16 個ちょうど／20 個あるとき\n");
    put_events(p[1], 16);
    CHECK(gpio_drain_events(&l) == 16, "16 個ちょうど読み捨てて、固まらない");
    put_events(p[1], 20);
    CHECK(gpio_drain_events(&l) == 20, "20 個読み捨てて、固まらない");

    alarm(0);
    close(p[0]);
    close(p[1]);
    printf(bad ? "\ntest_gpio_drain: FAIL\n" : "\ntest_gpio_drain: OK\n");
    return bad ? 1 : 0;
}
