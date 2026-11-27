/* バッテリー残量の目安（main/battery.h）のテスト。 make -C test battery */
#include <stdio.h>

#include "battery.h"

static int fails;
#define CHECK(c, ...) do { if (c) printf("  ok   "); else { printf("  FAIL "); fails++; } printf(__VA_ARGS__); printf("\n"); } while (0)

int main(void)
{
    printf("[バッテリー残量の目安]\n");
    CHECK(battery_percent(8.23f) == 100, "満充電 8.23V = 100%%");
    CHECK(battery_percent(6.0f) == 0, "遮断 6.0V = 0%%");
    CHECK(battery_percent(7.115f) == 50, "中間 7.115V = 50%% (%d)", battery_percent(7.115f));
    CHECK(battery_percent(8.5f) == 100, "満充電より高い電圧（充電中）は 100%%に収める");
    CHECK(battery_percent(5.0f) == 0, "遮断より低い電圧は 0%%に収める");
    CHECK(battery_percent(7.4f) == 63, "公称 7.4V = 63%% (%d)", battery_percent(7.4f));
    int prev = -1, mono = 1;
    for (float v = 5.5f; v < 9.0f; v += 0.01f) {
        int p = battery_percent(v);
        if (p < prev) mono = 0;
        prev = p;
    }
    CHECK(mono, "電圧が上がると残量は減らない");
    CHECK(battery_percent(BATTERY_V_LOW) > battery_percent(BATTERY_V_CRIT) && battery_percent(BATTERY_V_CRIT) > 0,
          "黄色（%d%%）と赤（%d%%）のしきい値の順序", battery_percent(BATTERY_V_LOW), battery_percent(BATTERY_V_CRIT));
    printf("\n%s: %d 件失敗\n", fails ? "NG" : "OK", fails);
    return fails ? 1 : 0;
}
