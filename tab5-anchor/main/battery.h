/* バッテリー残量の目安（電圧から直線で換算する）
 *
 * M5Stack 公式の Tab5 のページ: NP-F550（7.4V・2000mAh）、「満充電（8.23V）から遮断のしきい値（6.0V）まで
 * 約 6 時間」。この 2 つの電圧の間を直線で割っただけの目安で、リチウムイオンの放電曲線とは違う
 * （負荷や充電中は電圧が動く）。残量の正確な値ではなく、減ってきたことに気づくための表示。
 */
#pragma once

#define BATTERY_V_FULL  8.23f   /* 満充電 */
#define BATTERY_V_EMPTY 6.0f    /* これを下回ると保護状態に入る */
#define BATTERY_V_LOW   6.8f    /* 画面で黄色にする（残り約 35%） */
#define BATTERY_V_CRIT  6.4f    /* 画面で赤にする（残り約 18%） */

/* 電圧 [V] → 残量の目安 [%]（0〜100） */
static inline int battery_percent(float volt)
{
    float p = (volt - BATTERY_V_EMPTY) / (BATTERY_V_FULL - BATTERY_V_EMPTY) * 100.0f;
    if (p < 0.0f)
        p = 0.0f;
    if (p > 100.0f)
        p = 100.0f;
    return (int)(p + 0.5f);
}
