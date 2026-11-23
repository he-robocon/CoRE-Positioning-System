/* spidev のラッパー（全二重の1トランザクション） */
#pragma once
#include <stddef.h>
#include <stdint.h>

typedef struct {
    int fd;
    uint32_t speed_hz;
} spi_dev_t;

int  spi_open(spi_dev_t *s, const char *path, uint32_t speed_hz);
void spi_set_speed(spi_dev_t *s, uint32_t speed_hz);
/* header を送ってから、wlen バイト書く or rlen バイト読む（CSは1トランザクションの間アサート） */
int  spi_write(spi_dev_t *s, const uint8_t *hdr, size_t hlen, const uint8_t *data, size_t wlen);
int  spi_read(spi_dev_t *s, const uint8_t *hdr, size_t hlen, uint8_t *data, size_t rlen);
void spi_close(spi_dev_t *s);
