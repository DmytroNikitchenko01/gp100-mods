#include "display_framebuffer.h"

#include <string.h>

const gp100_display_init_command_t
    gp100_display_init_commands[GP100_DISPLAY_INIT_COMMAND_COUNT] = {
        {0x11u, 0u, 120u, {0}},
        {0xb1u, 3u, 0u, {0x05u, 0x3au, 0x3au}},
        {0xb2u, 3u, 0u, {0x05u, 0x3au, 0x3au}},
        {0xb3u, 6u, 0u, {0x05u, 0x3au, 0x3au, 0x05u, 0x3au, 0x3au}},
        {0xb4u, 1u, 0u, {0x03u}},
        {0xc0u, 3u, 0u, {0x62u, 0x02u, 0x04u}},
        {0xc1u, 1u, 0u, {0xc0u}},
        {0xc2u, 2u, 0u, {0x0du, 0x00u}},
        {0xc3u, 2u, 0u, {0x8du, 0x6au}},
        {0xc4u, 2u, 0u, {0x8du, 0xeeu}},
        {0xc5u, 1u, 0u, {0x12u}},
        {0xe0u, 16u, 0u,
         {0x03u, 0x1bu, 0x12u, 0x11u, 0x3fu, 0x3au, 0x32u, 0x34u,
          0x2fu, 0x2bu, 0x30u, 0x3au, 0x00u, 0x01u, 0x02u, 0x05u}},
        {0xe1u, 16u, 0u,
         {0x03u, 0x1bu, 0x12u, 0x11u, 0x32u, 0x2fu, 0x2au, 0x2fu,
          0x2eu, 0x2cu, 0x35u, 0x3fu, 0x00u, 0x00u, 0x01u, 0x05u}},
        {0x36u, 1u, 0u, {0xc8u}},
        {0x3au, 1u, 0u, {0x55u}},
        {0x2cu, 0u, 0u, {0}}
    };

bool gp100_display_hooks_are_valid(
    const gp100_display_hooks_t *hooks)
{
    return hooks != NULL && hooks->clean_data_cache != NULL &&
           hooks->set_window != NULL &&
           hooks->transfer_rgb565_blocking != NULL;
}

#define STRIP_WIDTH 16u
#define STRIP_COUNT (GP100_DISPLAY_WIDTH / STRIP_WIDTH)
#define EVERYTHING_PIXELS (GP100_DISPLAY_PIXEL_COUNT / 8u * 7u)     /* above this one whole frame is as fast */

typedef struct strip {
    uint16_t first;                 /* changed rows; none: first > last */
    uint16_t last;
} strip_t;

/* One row of a strip, in words: newlib-nano's memcmp compares a byte at a time, and every redraw compares it all. */
static bool same_pixels(const uint16_t *shown, const uint16_t *render)
{
    uint32_t difference = 0u;

    for (size_t i = 0u; i < STRIP_WIDTH; i += 2u) {
        uint32_t old_pixels;
        uint32_t new_pixels;

        memcpy(&old_pixels, &shown[i], sizeof(old_pixels));
        memcpy(&new_pixels, &render[i], sizeof(new_pixels));
        difference |= old_pixels ^ new_pixels;
    }
    return difference == 0u;
}

/* Takes the new picture over and finds the changed rows of every strip. Returns how many pixels they cover. */
static size_t find_changes(gp100_display_framebuffer_t *framebuffer, strip_t strips[STRIP_COUNT])
{
    size_t covered = 0u;

    for (size_t strip = 0u; strip < STRIP_COUNT; ++strip) {
        strips[strip].first = GP100_DISPLAY_HEIGHT;
        strips[strip].last = 0u;
    }
    for (uint16_t row = 0u; row < GP100_DISPLAY_HEIGHT; ++row) {
        const uint16_t *render = &framebuffer->render_pixels[row * GP100_DISPLAY_WIDTH];
        uint16_t *shown = &framebuffer->transfer_pixels[row * GP100_DISPLAY_WIDTH];

        for (size_t strip = 0u; strip < STRIP_COUNT; ++strip, render += STRIP_WIDTH, shown += STRIP_WIDTH) {
            if (!same_pixels(shown, render)) {
                memcpy(shown, render, STRIP_WIDTH * sizeof(*shown));
                strips[strip].first = strips[strip].first > row ? row : strips[strip].first;
                strips[strip].last = row;
            }
        }
    }
    for (size_t strip = 0u; strip < STRIP_COUNT; ++strip) {
        if (strips[strip].first <= strips[strip].last) {
            covered += STRIP_WIDTH * (size_t)(strips[strip].last - strips[strip].first + 1u);
        }
    }
    return covered;
}

static bool send(const gp100_display_hooks_t *hooks, const uint16_t *pixels,
                 uint16_t x, uint16_t width, uint16_t first, uint16_t last)
{
    const size_t count = (size_t)width * (size_t)(last - first + 1u);

    hooks->clean_data_cache(hooks->context, pixels, count * sizeof(*pixels));
    return hooks->set_window(hooks->context, x, (uint16_t)(x + width - 1u), first, last) &&
           hooks->transfer_rgb565_blocking(hooks->context, pixels, count);
}

static bool send_strips(const gp100_display_framebuffer_t *framebuffer, const gp100_display_hooks_t *hooks,
                        const strip_t strips[STRIP_COUNT])
{
    uint16_t *packed = framebuffer->packed_pixels;

    for (size_t strip = 0u; strip < STRIP_COUNT; ++strip) {
        const uint16_t x = (uint16_t)(strip * STRIP_WIDTH);
        const uint16_t *const start = packed;

        if (strips[strip].first > strips[strip].last) {
            continue;
        }
        for (size_t row = strips[strip].first; row <= strips[strip].last; ++row, packed += STRIP_WIDTH) {
            memcpy(packed, &framebuffer->transfer_pixels[row * GP100_DISPLAY_WIDTH + x], STRIP_WIDTH * sizeof(*packed));
        }
        if (!send(hooks, start, x, STRIP_WIDTH, strips[strip].first, strips[strip].last)) {
            return false;
        }
    }
    return true;
}

gp100_display_flush_result_t gp100_display_flush(
    gp100_display_framebuffer_t *framebuffer,
    const gp100_display_hooks_t *hooks)
{
    strip_t strips[STRIP_COUNT];
    size_t covered;
    bool sent;

    if (framebuffer == NULL || framebuffer->render_pixels == NULL ||
        framebuffer->transfer_pixels == NULL || framebuffer->packed_pixels == NULL ||
        !gp100_display_hooks_are_valid(hooks)) {
        return GP100_DISPLAY_FLUSH_INVALID;
    }
    covered = find_changes(framebuffer, strips);
    if (!framebuffer->dirty && covered == 0u) {
        return GP100_DISPLAY_UNCHANGED;
    }
    if (framebuffer->dirty || covered > EVERYTHING_PIXELS) {
        sent = send(hooks, framebuffer->transfer_pixels, 0u, GP100_DISPLAY_WIDTH, 0u, GP100_DISPLAY_HEIGHT - 1u);
    } else {
        sent = send_strips(framebuffer, hooks, strips);
    }
    /* After a failure the caller retries the complete frame once the transport recovers. */
    framebuffer->dirty = !sent;
    return sent ? GP100_DISPLAY_FLUSHED : GP100_DISPLAY_FLUSH_TRANSFER_FAILED;
}
