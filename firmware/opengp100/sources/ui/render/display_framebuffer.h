#ifndef GP100_DISPLAY_FRAMEBUFFER_H
#define GP100_DISPLAY_FRAMEBUFFER_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_DISPLAY_WIDTH 128u
#define GP100_DISPLAY_HEIGHT 160u
#define GP100_DISPLAY_PIXEL_COUNT \
    (GP100_DISPLAY_WIDTH * GP100_DISPLAY_HEIGHT)
#define GP100_DISPLAY_INIT_COMMAND_COUNT 16u
#define GP100_DISPLAY_INIT_DATA_MAX 16u

typedef struct gp100_display_init_command {
    uint8_t command;
    uint8_t data_length;
    uint16_t delay_after_ms;
    uint8_t data[GP100_DISPLAY_INIT_DATA_MAX];
} gp100_display_init_command_t;

extern const gp100_display_init_command_t
    gp100_display_init_commands[GP100_DISPLAY_INIT_COMMAND_COUNT];

typedef enum gp100_display_flush_result {
    GP100_DISPLAY_FLUSH_TRANSFER_FAILED = -2,
    GP100_DISPLAY_FLUSH_INVALID = -1,
    GP100_DISPLAY_UNCHANGED = 0,
    GP100_DISPLAY_FLUSHED = 1,
    GP100_DISPLAY_SENDING = 2       /* more strips wait: call gp100_display_continue again */
} gp100_display_flush_result_t;

/*
 * V2.1 renders into one RGB565 buffer and keeps a second DMA-visible copy.
 * A whole frame takes the panel bus 22 ms, so only what changed is sent: the
 * panel is cut into strips along its long side (each 16 lines of the
 * landscape picture), and each strip goes out from its first to its last
 * changed row. gp100_display_flush sends all of them and waits; the main loop
 * sends one per pass (begin and continue) and looks at the controls between.
 */
#define GP100_DISPLAY_STRIP_WIDTH 16u
#define GP100_DISPLAY_STRIP_COUNT (GP100_DISPLAY_WIDTH / GP100_DISPLAY_STRIP_WIDTH)

typedef struct gp100_display_strip {
    uint16_t first;                 /* rows that still have to be sent, up to but without `end`; none: both 0 */
    uint16_t end;
} gp100_display_strip_t;

typedef struct gp100_display_framebuffer {
    uint16_t *render_pixels;
    uint16_t *transfer_pixels;      /* what the panel shows */
    uint16_t *packed_pixels;        /* the changed part, row after row; GP100_DISPLAY_PIXEL_COUNT long */
    bool dirty;                     /* the panel may show something else: send everything */
    gp100_display_strip_t strips[GP100_DISPLAY_STRIP_COUNT];
} gp100_display_framebuffer_t;

typedef struct gp100_display_hooks {
    void *context;
    void (*clean_data_cache)(void *context,
                             const void *address,
                             size_t byte_count);
    bool (*set_window)(void *context,
                       uint16_t x_start,
                       uint16_t x_end,
                       uint16_t y_start,
                       uint16_t y_end);
    bool (*transfer_rgb565_blocking)(void *context,
                                     const uint16_t *pixels,
                                     size_t pixel_count);
} gp100_display_hooks_t;

bool gp100_display_hooks_are_valid(
    const gp100_display_hooks_t *hooks);

/* Takes the new picture over; gp100_display_continue sends it. SENDING, or UNCHANGED when there is nothing to send. */
gp100_display_flush_result_t gp100_display_begin(
    gp100_display_framebuffer_t *framebuffer,
    const gp100_display_hooks_t *hooks);

/* Sends one strip. SENDING: more of them wait; FLUSHED: that was the last; UNCHANGED: none was waiting. */
gp100_display_flush_result_t gp100_display_continue(
    gp100_display_framebuffer_t *framebuffer,
    const gp100_display_hooks_t *hooks);

bool gp100_display_is_sending(const gp100_display_framebuffer_t *framebuffer);

/* The whole picture at once; also what an interrupted gp100_display_begin left. */
gp100_display_flush_result_t gp100_display_flush(
    gp100_display_framebuffer_t *framebuffer,
    const gp100_display_hooks_t *hooks);

#ifdef __cplusplus
}
#endif

#endif
