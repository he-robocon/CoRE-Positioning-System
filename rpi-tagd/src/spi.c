#include "spi.h"

#include "log.h"

#include <errno.h>
#include <fcntl.h>
#include <linux/spi/spidev.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

int spi_open(spi_dev_t *s, const char *path, uint32_t speed_hz)
{
    s->fd = open(path, O_RDWR | O_CLOEXEC);
    if (s->fd < 0) {
        log_err("spi: open %s: %s", path, strerror(errno));
        return -1;
    }
    uint8_t mode = SPI_MODE_0, bits = 8;
    if (ioctl(s->fd, SPI_IOC_WR_MODE, &mode) < 0 || ioctl(s->fd, SPI_IOC_WR_BITS_PER_WORD, &bits) < 0) {
        log_err("spi: setup %s: %s", path, strerror(errno));
        close(s->fd);
        s->fd = -1;   /* 閉じた fd を後で spi_close() がもう一度閉じないように */
        return -1;
    }
    spi_set_speed(s, speed_hz);
    return 0;
}

void spi_set_speed(spi_dev_t *s, uint32_t speed_hz)
{
    s->speed_hz = speed_hz;
    ioctl(s->fd, SPI_IOC_WR_MAX_SPEED_HZ, &speed_hz);
}

int spi_write(spi_dev_t *s, const uint8_t *hdr, size_t hlen, const uint8_t *data, size_t wlen)
{
    struct spi_ioc_transfer t[2];
    memset(t, 0, sizeof t);
    t[0].tx_buf = (uintptr_t)hdr;
    t[0].len = (uint32_t)hlen;
    t[0].speed_hz = s->speed_hz;
    t[1].tx_buf = (uintptr_t)data;
    t[1].len = (uint32_t)wlen;
    t[1].speed_hz = s->speed_hz;
    int n = wlen ? 2 : 1;
    return ioctl(s->fd, SPI_IOC_MESSAGE(n), t) < 0 ? -1 : 0;
}

int spi_read(spi_dev_t *s, const uint8_t *hdr, size_t hlen, uint8_t *data, size_t rlen)
{
    struct spi_ioc_transfer t[2];
    memset(t, 0, sizeof t);
    t[0].tx_buf = (uintptr_t)hdr;
    t[0].len = (uint32_t)hlen;
    t[0].speed_hz = s->speed_hz;
    t[1].rx_buf = (uintptr_t)data;
    t[1].len = (uint32_t)rlen;
    t[1].speed_hz = s->speed_hz;
    return ioctl(s->fd, SPI_IOC_MESSAGE(2), t) < 0 ? -1 : 0;
}

void spi_close(spi_dev_t *s)
{
    if (s->fd >= 0)
        close(s->fd);
    s->fd = -1;
}
