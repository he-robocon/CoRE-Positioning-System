#include "gpio.h"

#include <errno.h>
#include <fcntl.h>
#include <linux/gpio.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>

static int request(gpio_line_t *l, const char *chip, unsigned offset, uint64_t flags,
                   int initial, const char *consumer)
{
    int cfd = open(chip, O_RDWR | O_CLOEXEC);
    if (cfd < 0) {
        fprintf(stderr, "gpio: open %s: %s\n", chip, strerror(errno));
        return -1;
    }
    struct gpio_v2_line_request req;
    memset(&req, 0, sizeof req);
    req.offsets[0] = offset;
    req.num_lines = 1;
    req.config.flags = flags;
    if (flags & GPIO_V2_LINE_FLAG_OUTPUT) {
        req.config.num_attrs = 1;
        req.config.attrs[0].attr.id = GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES;
        req.config.attrs[0].attr.values = initial ? 1 : 0;
        req.config.attrs[0].mask = 1;
    }
    snprintf(req.consumer, sizeof req.consumer, "%s", consumer ? consumer : "uwb-tagd");
    int r = ioctl(cfd, GPIO_V2_GET_LINE_IOCTL, &req);
    int e = errno;
    close(cfd);
    if (r < 0) {
        fprintf(stderr, "gpio: request line %u on %s: %s\n", offset, chip, strerror(e));
        return -1;
    }
    l->fd = req.fd;
    l->offset = offset;
    return 0;
}

int gpio_open_output(gpio_line_t *l, const char *chip, unsigned offset, int initial, const char *consumer)
{
    return request(l, chip, offset, GPIO_V2_LINE_FLAG_OUTPUT, initial, consumer);
}

int gpio_open_input(gpio_line_t *l, const char *chip, unsigned offset, const char *consumer)
{
    return request(l, chip, offset, GPIO_V2_LINE_FLAG_INPUT, 0, consumer);
}

int gpio_open_rising_edge(gpio_line_t *l, const char *chip, unsigned offset, const char *consumer)
{
    return request(l, chip, offset,
                   GPIO_V2_LINE_FLAG_INPUT | GPIO_V2_LINE_FLAG_EDGE_RISING | GPIO_V2_LINE_FLAG_BIAS_PULL_DOWN,
                   0, consumer);
}

int gpio_set(gpio_line_t *l, int value)
{
    struct gpio_v2_line_values v = { .bits = value ? 1 : 0, .mask = 1 };
    return ioctl(l->fd, GPIO_V2_LINE_SET_VALUES_IOCTL, &v);
}

int gpio_get(gpio_line_t *l)
{
    struct gpio_v2_line_values v = { .bits = 0, .mask = 1 };
    if (ioctl(l->fd, GPIO_V2_LINE_GET_VALUES_IOCTL, &v) < 0)
        return -1;
    return (int)(v.bits & 1);
}

int gpio_drain_events(gpio_line_t *l)
{
    struct gpio_v2_line_event ev[16];
    int n = 0;
    for (;;) {
        ssize_t r = read(l->fd, ev, sizeof ev);
        if (r <= 0)
            break;
        n += (int)(r / (ssize_t)sizeof ev[0]);
        if ((size_t)r < sizeof ev)
            break;
    }
    return n;
}

void gpio_close(gpio_line_t *l)
{
    if (l->fd > 0)
        close(l->fd);
    l->fd = -1;
}
