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

#define STRIP_WIDTH GP100_DISPLAY_STRIP_WIDTH
#define STRIP_COUNT GP100_DISPLAY_STRIP_COUNT
#define EVERYTHING_PIXELS (GP100_DISPLAY_PIXEL_COUNT / 8u * 7u)     /* above this one whole frame is as fast */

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

/* Takes the new picture over and adds the changed rows to those that still wait. Returns how many pixels they cover. */
static size_t find_changes(gp100_display_framebuffer_t *framebuffer)
{
    gp100_display_strip_t *const strips = framebuffer->strips;
    size_t covered = 0u;

    for (uint16_t row = 0u; row < GP100_DISPLAY_HEIGHT; ++row) {
        const uint16_t *render = &framebuffer->render_pixels[row * GP100_DISPLAY_WIDTH];
        uint16_t *shown = &framebuffer->transfer_pixels[row * GP100_DISPLAY_WIDTH];

        for (size_t strip = 0u; strip < STRIP_COUNT; ++strip, render += STRIP_WIDTH, shown += STRIP_WIDTH) {
            if (!same_pixels(shown, render)) {
                memcpy(shown, render, STRIP_WIDTH * sizeof(*shown));
                if (strips[strip].end == 0u || row < strips[strip].first) {
                    strips[strip].first = row;
                }
                if (row >= strips[strip].end) {
                    strips[strip].end = (uint16_t)(row + 1u);
                }
            }
        }
    }
    for (size_t strip = 0u; strip < STRIP_COUNT; ++strip) {
        if (framebuffer->dirty) {
            strips[strip] = (gp100_display_strip_t){0u, GP100_DISPLAY_HEIGHT};
        }
        covered += STRIP_WIDTH * (size_t)(strips[strip].end - strips[strip].first);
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

/* After a failure the caller retries the complete frame once the transport recovers. */
static gp100_display_flush_result_t finish(gp100_display_framebuffer_t *framebuffer, bool sent)
{
    memset(framebuffer->strips, 0, sizeof(framebuffer->strips));
    framebuffer->dirty = !sent;
    return sent ? GP100_DISPLAY_FLUSHED : GP100_DISPLAY_FLUSH_TRANSFER_FAILED;
}

static bool is_valid(const gp100_display_framebuffer_t *framebuffer, const gp100_display_hooks_t *hooks)
{
    return framebuffer != NULL && framebuffer->render_pixels != NULL &&
           framebuffer->transfer_pixels != NULL && framebuffer->packed_pixels != NULL &&
           gp100_display_hooks_are_valid(hooks);
}

bool gp100_display_is_sending(const gp100_display_framebuffer_t *framebuffer)
{
    for (size_t strip = 0u; strip < STRIP_COUNT; ++strip) {
        if (framebuffer->strips[strip].end != 0u) {
            return true;
        }
    }
    return false;
}

gp100_display_flush_result_t gp100_display_begin(
    gp100_display_framebuffer_t *framebuffer,
    const gp100_display_hooks_t *hooks)
{
    if (!is_valid(framebuffer, hooks)) {
        return GP100_DISPLAY_FLUSH_INVALID;
    }
    return find_changes(framebuffer) != 0u ? GP100_DISPLAY_SENDING : GP100_DISPLAY_UNCHANGED;
}

gp100_display_flush_result_t gp100_display_continue(
    gp100_display_framebuffer_t *framebuffer,
    const gp100_display_hooks_t *hooks)
{
    if (!is_valid(framebuffer, hooks)) {
        return GP100_DISPLAY_FLUSH_INVALID;
    }
    for (size_t strip = 0u; strip < STRIP_COUNT; ++strip) {
        const gp100_display_strip_t rows = framebuffer->strips[strip];
        const uint16_t x = (uint16_t)(strip * STRIP_WIDTH);
        uint16_t *packed = framebuffer->packed_pixels;

        if (rows.end == 0u) {
            continue;
        }
        for (size_t row = rows.first; row < rows.end; ++row, packed += STRIP_WIDTH) {
            memcpy(packed, &framebuffer->transfer_pixels[row * GP100_DISPLAY_WIDTH + x], STRIP_WIDTH * sizeof(*packed));
        }
        if (!send(hooks, framebuffer->packed_pixels, x, STRIP_WIDTH, rows.first, (uint16_t)(rows.end - 1u))) {
            return finish(framebuffer, false);
        }
        framebuffer->strips[strip] = (gp100_display_strip_t){0u, 0u};
        return gp100_display_is_sending(framebuffer) ? GP100_DISPLAY_SENDING : finish(framebuffer, true);
    }
    return GP100_DISPLAY_UNCHANGED;
}

gp100_display_flush_result_t gp100_display_flush(
    gp100_display_framebuffer_t *framebuffer,
    const gp100_display_hooks_t *hooks)
{
    gp100_display_flush_result_t result = GP100_DISPLAY_SENDING;
    size_t covered;

    if (!is_valid(framebuffer, hooks)) {
        return GP100_DISPLAY_FLUSH_INVALID;
    }
    covered = find_changes(framebuffer);
    if (covered == 0u) {
        return GP100_DISPLAY_UNCHANGED;
    }
    if (covered > EVERYTHING_PIXELS) {
        return finish(framebuffer, send(hooks, framebuffer->transfer_pixels, 0u, GP100_DISPLAY_WIDTH,
                                        0u, GP100_DISPLAY_HEIGHT - 1u));
    }
    while (result == GP100_DISPLAY_SENDING) {
        result = gp100_display_continue(framebuffer, hooks);
    }
    return result;
}
