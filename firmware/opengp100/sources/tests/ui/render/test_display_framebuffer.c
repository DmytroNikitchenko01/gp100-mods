#include "ui/render/display_framebuffer.h"

#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define CHECK(condition) \
    do { if (!(condition)) { fprintf(stderr, "line %d: %s\n", __LINE__, #condition); return 1; } } while (0)

/* A panel: keeps what was sent to it, and how. */
typedef struct panel {
    uint16_t pixels[GP100_DISPLAY_HEIGHT][GP100_DISPLAY_WIDTH];
    uint16_t x_start, x_end, y_start, y_end;
    const void *cleaned;
    size_t cleaned_bytes;
    size_t windows;
    size_t sent;                    /* pixels */
    bool window_succeeds;
    unsigned transfers_until_failure;
    bool arguments_valid;
} panel_t;

static uint16_t render[GP100_DISPLAY_PIXEL_COUNT];
static uint16_t transfer[GP100_DISPLAY_PIXEL_COUNT];
static uint16_t packed[GP100_DISPLAY_PIXEL_COUNT];
static panel_t panel;
static gp100_display_framebuffer_t framebuffer;

static void clean_data_cache(void *opaque, const void *address, size_t byte_count)
{
    panel_t *p = opaque;
    p->cleaned = address;
    p->cleaned_bytes = byte_count;
}

static bool set_window(void *opaque, uint16_t x_start, uint16_t x_end, uint16_t y_start, uint16_t y_end)
{
    panel_t *p = opaque;
    p->arguments_valid &= x_start <= x_end && x_end < GP100_DISPLAY_WIDTH && y_start <= y_end && y_end < GP100_DISPLAY_HEIGHT;
    p->x_start = x_start;
    p->x_end = x_end;
    p->y_start = y_start;
    p->y_end = y_end;
    ++p->windows;
    return p->window_succeeds;
}

static bool transfer_blocking(void *opaque, const uint16_t *pixels, size_t pixel_count)
{
    panel_t *p = opaque;
    const size_t width = (size_t)p->x_end - p->x_start + 1u;

    p->arguments_valid &= pixels == p->cleaned && pixel_count * sizeof(*pixels) == p->cleaned_bytes &&
                          pixel_count == width * ((size_t)p->y_end - p->y_start + 1u) &&
                          (uintptr_t)(pixels - (pixels < transfer + GP100_DISPLAY_PIXEL_COUNT && pixels >= transfer ? transfer : packed)) % 16u == 0u;
    if (p->transfers_until_failure-- == 0u) {
        return false;
    }
    for (size_t i = 0u; i < pixel_count; ++i) {
        p->pixels[p->y_start + i / width][p->x_start + i % width] = pixels[i];
    }
    p->sent += pixel_count;
    return true;
}

static const gp100_display_hooks_t hooks = {&panel, clean_data_cache, set_window, transfer_blocking};

/* The panel's memory and ours start different; the first flush sends everything. */
static int start(void)
{
    memset(render, 0, sizeof(render));
    memset(transfer, 0, sizeof(transfer));
    memset(&panel, 0xa5, sizeof(panel));
    panel.windows = panel.sent = 0u;
    panel.window_succeeds = panel.arguments_valid = true;
    panel.transfers_until_failure = 1000000u;
    framebuffer = (gp100_display_framebuffer_t){render, transfer, packed, true, {{0u, 0u}}};
    CHECK(gp100_display_flush(&framebuffer, &hooks) == GP100_DISPLAY_FLUSHED);
    CHECK(panel.windows == 1u && panel.sent == GP100_DISPLAY_PIXEL_COUNT && !framebuffer.dirty);
    CHECK(memcmp(panel.pixels, render, sizeof(render)) == 0);
    panel.windows = panel.sent = 0u;
    return 0;
}

static int test_initialization_script(void)
{
    const gp100_display_init_command_t *positive_gamma = &gp100_display_init_commands[11];
    const gp100_display_init_command_t *negative_gamma = &gp100_display_init_commands[12];

    CHECK(gp100_display_init_commands[0].command == 0x11u && gp100_display_init_commands[0].delay_after_ms == 120u);
    CHECK(positive_gamma->command == 0xe0u && positive_gamma->data_length == 16u && positive_gamma->data[4] == 0x3fu);
    CHECK(negative_gamma->command == 0xe1u && negative_gamma->data[6] == 0x2au);
    CHECK(gp100_display_init_commands[15].command == 0x2cu);
    return 0;
}

static int test_changes_only(void)
{
    if (start() != 0) {
        return 1;
    }
    CHECK(gp100_display_flush(&framebuffer, &hooks) == GP100_DISPLAY_UNCHANGED && panel.windows == 0u);

    /* One pixel: one strip, one row. The corners: two strips with one row each. */
    render[37u * GP100_DISPLAY_WIDTH + 70u] = 0x1234u;
    CHECK(gp100_display_flush(&framebuffer, &hooks) == GP100_DISPLAY_FLUSHED);
    CHECK(panel.windows == 1u && panel.sent == 16u && memcmp(panel.pixels, render, sizeof(render)) == 0);
    render[0] = 0x1111u;
    render[GP100_DISPLAY_PIXEL_COUNT - 1u] = 0xabcdu;
    CHECK(gp100_display_flush(&framebuffer, &hooks) == GP100_DISPLAY_FLUSHED);
    CHECK(panel.windows == 3u && panel.sent == 48u && memcmp(panel.pixels, render, sizeof(render)) == 0);

    /* Everything: one transfer. */
    memset(render, 0x77, sizeof(render));
    panel.windows = panel.sent = 0u;
    CHECK(gp100_display_flush(&framebuffer, &hooks) == GP100_DISPLAY_FLUSHED);
    CHECK(panel.windows == 1u && panel.sent == GP100_DISPLAY_PIXEL_COUNT);
    CHECK(memcmp(panel.pixels, render, sizeof(render)) == 0 && panel.arguments_valid && !framebuffer.dirty);
    return 0;
}

/* Any sequence of pictures: the panel always shows the last one. */
static int test_random_pictures(void)
{
    uint32_t seed = 7u;

    if (start() != 0) {
        return 1;
    }
    for (unsigned picture = 0u; picture < 3000u; ++picture) {
        uint32_t r[5];
        for (unsigned i = 0u; i < 5u; ++i) {
            seed = seed * 1664525u + 1013904223u;
            r[i] = seed >> 8;
        }
        const size_t x = r[0] % GP100_DISPLAY_WIDTH, y = r[1] % GP100_DISPLAY_HEIGHT;
        const size_t width = 1u + r[2] % (GP100_DISPLAY_WIDTH - x), height = 1u + r[3] % (GP100_DISPLAY_HEIGHT - y);
        for (size_t row = y; row < y + height; ++row) {
            for (size_t column = x; column < x + width; ++column) {
                render[row * GP100_DISPLAY_WIDTH + column] = (uint16_t)(r[4] + (picture & 1u ? column * row : 0u));
            }
        }
        panel.sent = 0u;
        const gp100_display_flush_result_t result = gp100_display_flush(&framebuffer, &hooks);
        CHECK(result == GP100_DISPLAY_FLUSHED || result == GP100_DISPLAY_UNCHANGED);
        CHECK(panel.sent == GP100_DISPLAY_PIXEL_COUNT || panel.sent <= (width + 30u) * height);
        CHECK(memcmp(panel.pixels, render, sizeof(render)) == 0);
    }
    CHECK(panel.arguments_valid);
    return 0;
}

/* As the main loop sends: a strip at a time, no more than one of them between two looks at the controls. */
static int test_one_strip_at_a_time(void)
{
    if (start() != 0) {
        return 1;
    }
    CHECK(!gp100_display_is_sending(&framebuffer) && gp100_display_continue(&framebuffer, &hooks) == GP100_DISPLAY_UNCHANGED);
    CHECK(gp100_display_begin(&framebuffer, &hooks) == GP100_DISPLAY_UNCHANGED);
    memset(render, 0x55, sizeof(render));
    CHECK(gp100_display_begin(&framebuffer, &hooks) == GP100_DISPLAY_SENDING && panel.windows == 0u);
    for (unsigned strip = 0u; strip < 8u; ++strip) {
        CHECK(gp100_display_is_sending(&framebuffer));
        CHECK(gp100_display_continue(&framebuffer, &hooks) == (strip < 7u ? GP100_DISPLAY_SENDING : GP100_DISPLAY_FLUSHED));
        CHECK(panel.windows == strip + 1u && panel.sent == (strip + 1u) * 16u * GP100_DISPLAY_HEIGHT);
    }
    CHECK(!gp100_display_is_sending(&framebuffer) && memcmp(panel.pixels, render, sizeof(render)) == 0);

    /* A second picture taken over while strips wait, and one sent at once: nothing is lost. */
    render[5] = 1u;
    render[GP100_DISPLAY_PIXEL_COUNT - 3u] = 2u;
    CHECK(gp100_display_begin(&framebuffer, &hooks) == GP100_DISPLAY_SENDING);
    CHECK(gp100_display_continue(&framebuffer, &hooks) == GP100_DISPLAY_SENDING);
    render[70] = 3u;
    render[9u * GP100_DISPLAY_WIDTH + 5u] = 4u;
    CHECK(gp100_display_begin(&framebuffer, &hooks) == GP100_DISPLAY_SENDING);
    CHECK(gp100_display_continue(&framebuffer, &hooks) == GP100_DISPLAY_SENDING);
    CHECK(gp100_display_flush(&framebuffer, &hooks) == GP100_DISPLAY_FLUSHED);
    CHECK(!gp100_display_is_sending(&framebuffer) && memcmp(panel.pixels, render, sizeof(render)) == 0);

    /* A strip that fails: everything again. */
    render[5] = 9u;
    CHECK(gp100_display_begin(&framebuffer, &hooks) == GP100_DISPLAY_SENDING);
    panel.transfers_until_failure = 0u;
    CHECK(gp100_display_continue(&framebuffer, &hooks) == GP100_DISPLAY_FLUSH_TRANSFER_FAILED && framebuffer.dirty);
    CHECK(!gp100_display_is_sending(&framebuffer));
    panel.transfers_until_failure = 1000000u;
    memset(&panel.pixels, 0, sizeof(panel.pixels));
    CHECK(gp100_display_begin(&framebuffer, &hooks) == GP100_DISPLAY_SENDING);
    while (gp100_display_continue(&framebuffer, &hooks) == GP100_DISPLAY_SENDING) {
    }
    CHECK(!framebuffer.dirty && memcmp(panel.pixels, render, sizeof(render)) == 0);
    return 0;
}

/* A transfer that breaks off: the next flush sends everything, also when the picture is the same. */
static int test_failed_transfer_is_retried(void)
{
    if (start() != 0) {
        return 1;
    }
    for (unsigned good = 0u; good < 3u; ++good) {
        for (size_t x = 0u; x < GP100_DISPLAY_WIDTH; x += 40u) {
            render[(5u + good) * GP100_DISPLAY_WIDTH + x] ^= 0xffffu;
        }
        panel.transfers_until_failure = good;
        CHECK(gp100_display_flush(&framebuffer, &hooks) == GP100_DISPLAY_FLUSH_TRANSFER_FAILED && framebuffer.dirty);
        panel.transfers_until_failure = 1000000u;
        panel.windows = panel.sent = 0u;
        CHECK(gp100_display_flush(&framebuffer, &hooks) == GP100_DISPLAY_FLUSHED && !framebuffer.dirty);
        CHECK(panel.windows == 1u && panel.sent == GP100_DISPLAY_PIXEL_COUNT);
        CHECK(memcmp(panel.pixels, render, sizeof(render)) == 0);
    }
    render[9] ^= 1u;
    panel.window_succeeds = false;
    CHECK(gp100_display_flush(&framebuffer, &hooks) == GP100_DISPLAY_FLUSH_TRANSFER_FAILED && framebuffer.dirty);
    return 0;
}

static int test_invalid_arguments(void)
{
    gp100_display_framebuffer_t none = {0};
    gp100_display_framebuffer_t not_packed = {render, transfer, NULL, false, {{0u, 0u}}};
    gp100_display_hooks_t no_hooks = {0};

    CHECK(gp100_display_flush(NULL, &hooks) == GP100_DISPLAY_FLUSH_INVALID);
    CHECK(gp100_display_flush(&none, &hooks) == GP100_DISPLAY_FLUSH_INVALID);
    CHECK(gp100_display_flush(&not_packed, &hooks) == GP100_DISPLAY_FLUSH_INVALID);
    CHECK(gp100_display_flush(&framebuffer, &no_hooks) == GP100_DISPLAY_FLUSH_INVALID);
    CHECK(!gp100_display_hooks_are_valid(NULL) && !gp100_display_hooks_are_valid(&no_hooks));
    return 0;
}

int main(void)
{
    return test_initialization_script() || test_changes_only() || test_one_strip_at_a_time() || test_random_pictures() ||
           test_failed_transfer_is_retried() || test_invalid_arguments();
}
