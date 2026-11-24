/* ログ。stderr に1行ずつ書く。systemd の journal につながっているときだけ、行頭に "<3>" のような
 * 優先度を付ける（journald がこれを読んで優先度にする。libsystemd は使わない）。
 * これで journalctl -u uwb-tagd -p warning で、警告とエラーだけを見られる。
 * 端末で直接動かしたときは付けない（読みやすさのため）。 */
#pragma once
#include <syslog.h>   /* LOG_ERR(3) / LOG_WARNING(4) / LOG_NOTICE(5) / LOG_INFO(6) / LOG_DEBUG(7) */

/* stderr が journal か（環境変数 JOURNAL_STREAM と stderr の dev:inode が一致するか）を調べる */
void log_init(void);
void log_msg(int prio, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
/* 複数行の文（設定の誤りの一覧など）を1行ずつ prio で出す */
void log_lines(int prio, const char *text);

#define log_err(...)    log_msg(LOG_ERR, __VA_ARGS__)
#define log_warn(...)   log_msg(LOG_WARNING, __VA_ARGS__)
#define log_notice(...) log_msg(LOG_NOTICE, __VA_ARGS__)
#define log_info(...)   log_msg(LOG_INFO, __VA_ARGS__)
#define log_debug(...)  log_msg(LOG_DEBUG, __VA_ARGS__)
