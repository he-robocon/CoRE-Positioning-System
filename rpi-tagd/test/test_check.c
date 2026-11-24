/* uwb-probe check の判定部分のテスト（シミュレータの受信データを入れる）
 *   ./test/test_check frames.txt
 * 正常なデータで FAIL 0、わざと壊したデータ（Anchor が1台見えない・マスターなし・スロットずれ）で FAIL になることを確かめる */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../src/check_eval.h"

typedef struct { unsigned long long ts; float fp, rx; uint8_t p[128]; size_t n; } fr_t;
static fr_t *F;
static size_t NF;
static double DUR;

static void load(const char *path)
{
    FILE *f = fopen(path, "r");
    if (!f) { perror(path); exit(2); }
    char line[1024];
    F = calloc(200000, sizeof *F);
    while (fgets(line, sizeof line, f)) {
        if (line[0] == '#') { sscanf(line, "# duration %lf", &DUR); continue; }
        fr_t *r = &F[NF];
        char hex[600];
        if (sscanf(line, "%llu %f %f %599s", &r->ts, &r->fp, &r->rx, hex) != 4) continue;
        size_t L = strlen(hex) / 2;
        for (size_t i = 0; i < L && i < sizeof r->p; i++) { unsigned v; sscanf(hex + 2 * i, "%2x", &v); r->p[i] = (uint8_t)v; }
        r->n = L;
        if (++NF >= 200000) break;
    }
    fclose(f);
}

enum { NONE, DROP_A2, NO_MASTER, SHIFT_A3, WEAK };
static int run(int mode, int *warn, int verbose)
{
    chk_t *c = calloc(1, sizeof *c);
    chk_init(c, 4, 4.0);
    FILE *o = verbose ? stdout : fopen("/dev/null", "w");
    for (size_t k = 0; k < NF; k++) {
        fr_t r = F[k];
        if (mode == DROP_A2 && r.p[2] == 2) continue;
        if (mode == NO_MASTER) r.p[9] &= (uint8_t)~1;
        if (mode == SHIFT_A3 && r.p[2] == 3) r.ts += 63897600ull / 5;   /* 200 µs 遅れる */
        if (mode == WEAK) r.rx -= 60.0f;
        chk_add(c, r.ts, r.fp, r.rx, r.p, r.n);
    }
    int fails = chk_report(c, DUR, o);
    *warn = c->n_warn;
    if (!verbose) fclose(o);
    free(c);
    return fails;
}

int main(int argc, char **argv)
{
    load(argc > 1 ? argv[1] : "test/frames_t1.txt");
    printf("%zu frames, %.1f s\n\n", NF, DUR);
    int bad = 0, w;
#define CHECK(cond, msg) do { int ok_ = (cond); printf("  %s %s\n", ok_ ? "ok  " : "FAIL", msg); bad += !ok_; } while (0)
    int f0 = run(NONE, &w, 1);
    printf("\n");
    CHECK(f0 == 0, "normal data: no FAIL");
    CHECK(run(DROP_A2, &w, 0) > 0, "anchor A2 missing -> FAIL");
    CHECK(run(NO_MASTER, &w, 0) > 0, "no master flag -> FAIL");
    CHECK(run(SHIFT_A3, &w, 0) > 0, "A3 slot shifted by 200 us -> FAIL");
    run(WEAK, &w, 0);
    CHECK(w >= 4, "rx power 60 dB too low -> WARN for every anchor");
    printf("\n%s: %d failed\n", bad ? "NG" : "OK", bad);
    return bad ? 1 : 0;
}
