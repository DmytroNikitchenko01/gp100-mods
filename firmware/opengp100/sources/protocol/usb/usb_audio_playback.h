#ifndef GP100_USB_AUDIO_PLAYBACK_H
#define GP100_USB_AUDIO_PLAYBACK_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "usb_audio_level.h"
#include "usb_audio_rate.h"

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_USB_PLAYBACK_RING_FRAMES 320u
/* Fill when an audio block takes its 64 frames. The 12 more cover the packet size, the clock difference and an
 * interrupt that comes late. */
#define GP100_USB_PLAYBACK_TARGET_FRAMES 76u
/* A computer whose program is late now and then stops sending for a moment. Each time that empties the buffer, the
 * stream continues with half a millisecond more in it, up to about what the factory firmware always kept. */
#define GP100_USB_PLAYBACK_TARGET_STEP_FRAMES 22u
#define GP100_USB_PLAYBACK_TARGET_MAX_FRAMES 208u

typedef struct gp100_usb_playback_ring {
    int32_t left[GP100_USB_PLAYBACK_RING_FRAMES];
    int32_t right[GP100_USB_PLAYBACK_RING_FRAMES];
    size_t write_index;
    size_t read_index;
    gp100_usb_audio_rate_t rate;     /* what the feedback endpoint asks for */
    size_t target;          /* fill to keep, for this stream */
    float current_gain;
    float heard_gain;       /* follows current_gain without a corner */
    int32_t last[2];        /* the last frame that was read: from there the sound fades when the stream stops */
    uint32_t restarts;      /* times the stream ran dry or over and started again */
    bool started;
} gp100_usb_playback_ring_t;

typedef enum gp100_usb_playback_read_result {
    GP100_USB_PLAYBACK_READ_ERROR = -1,
    GP100_USB_PLAYBACK_READ_BUFFERING = 0,
    GP100_USB_PLAYBACK_READ_AUDIO = 1
} gp100_usb_playback_read_result_t;

void gp100_usb_playback_reset(
    gp100_usb_playback_ring_t *playback);

/* Clear a live stream's history while keeping its product-level gain slew. */
void gp100_usb_playback_clear_buffer(
    gp100_usb_playback_ring_t *playback);

/* Publishes converted USB OUT samples in the factory's 24-bit value domain. */
bool gp100_usb_playback_publish(
    gp100_usb_playback_ring_t *playback,
    const int32_t *interleaved_stereo,
    size_t frame_count,
    int16_t gain_db);

size_t gp100_usb_playback_available(
    const gp100_usb_playback_ring_t *playback);

/* Once per audio block: reads its frames as the computer sent them (silence until the stream has started), and
 * steers the pace asked for so that the fill stays at the target. */
gp100_usb_playback_read_result_t gp100_usb_playback_read(
    gp100_usb_playback_ring_t *playback,
    int32_t *interleaved_stereo,
    size_t frame_count);

/* In place of a read while the computer has no stream open: the end of the last one, then silence. */
void gp100_usb_playback_silence(
    gp100_usb_playback_ring_t *playback,
    int32_t *interleaved_stereo,
    size_t frame_count);

#ifdef __cplusplus
}
#endif

#endif
