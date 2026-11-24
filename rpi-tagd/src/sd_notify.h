/* systemd への通知（sd_notify）。libsystemd を使わない自前の実装。
 *
 * systemd は Type=notify のサービスに、環境変数 NOTIFY_SOCKET（Unix ドメインソケットの場所）を渡す。
 * そこへ "READY=1"（起動完了）・"WATCHDOG=1"（生きている）・"STATUS=..."（systemctl status に出る文）・
 * "STOPPING=1"（終了中）を1データグラムずつ送るだけ。
 * WatchdogSec= を設定すると、環境変数 WATCHDOG_USEC にその時間 [µs] が入るので、その半分ごとに WATCHDOG=1 を送る。
 * systemd の外（端末から直接起動したとき）は NOTIFY_SOCKET が無いので、何もしない。 */
#pragma once
#include <stdint.h>

/* 環境変数を読んでソケットを用意する。戻り値: 1 通知先あり、0 なし（systemd の外）、-1 失敗 */
int  sdn_init(void);
/* 1行送る（"READY=1" など）。通知先がなければ何もしない。戻り値: 0 成功・送らなかった、-1 失敗 */
int  sdn_send(const char *msg);
/* printf 形式で送る（"STATUS=rx %u/s" など） */
int  sdn_sendf(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
/* ウォッチドッグの時間 [µs]。0 なら無効（WatchdogSec が無い・WATCHDOG_PID が自分でない） */
uint64_t sdn_watchdog_usec(void);
void sdn_close(void);
