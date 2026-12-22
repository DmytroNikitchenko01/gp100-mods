#ifndef GP100_USB_AUDIO_CAPTURE_H
#define GP100_USB_AUDIO_CAPTURE_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "usb_audio_level.h"
#include "usb_audio_rate.h"
#include "protocol/midi/sysex/vendor_sysex_system.h"

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_USB_CAPTURE_RING_FRAMES 320u
/* Fill at the start of an audio block. The block's own 64 frames arrive when its effects are done, so the packets of
 * up to a whole block come out of this; 8 more frames cover the packet size and the clock difference. */
#define GP100_USB_CAPTURE_TARGET_FRAMES 72u
/* The same when both sides record the dry guitar: it is written right after the input stage, a few percent into the
 * block, so only the packets until then come out of the buffer. A stream that still runs dry (the block started late)
 * goes on with GP100_USB_CAPTURE_TARGET_STEP_FRAMES more each time, up to the full block above. */
#define GP100_USB_CAPTURE_TARGET_EARLY_FRAMES 16u
#define GP100_USB_CAPTURE_TARGET_STEP_FRAMES 8u
#define GP100_USB_CAPTURE_GAIN_MIN_DB GP100_USB_AUDIO_GAIN_MIN_DB
#define GP100_USB_CAPTURE_GAIN_MAX_DB GP100_USB_AUDIO_GAIN_MAX_DB

typedef struct gp100_usb_capture_ring {
    int32_t left[GP100_USB_CAPTURE_RING_FRAMES];
    int32_t right[GP100_USB_CAPTURE_RING_FRAMES];
    size_t write_index;
    size_t read_index;
    gp100_usb_audio_rate_t rate;
    float current_gain;
    uint32_t restarts;      /* times the stream ran dry or over and started again */
    uint16_t target;        /* fill at the start of a block */
    bool early;             /* the block is written at its start, not when the effects are done */
    bool started;
} gp100_usb_capture_ring_t;

typedef enum gp100_usb_capture_read_result {
    GP100_USB_CAPTURE_READ_ERROR = -1,
    GP100_USB_CAPTURE_READ_BUFFERING = 0,
    GP100_USB_CAPTURE_READ_AUDIO = 1
} gp100_usb_capture_read_result_t;

void gp100_usb_capture_reset(
    gp100_usb_capture_ring_t *capture);

/* Clear a live stream's history while keeping its product-level gain slew. */
void gp100_usb_capture_clear_buffer(
    gp100_usb_capture_ring_t *capture);

bool gp100_usb_capture_gain_for_db(
    int16_t gain_db,
    float *gain);

/* Publishes interleaved signed samples in the factory's 24-bit value domain. */
bool gp100_usb_capture_publish(
    gp100_usb_capture_ring_t *capture,
    const int32_t *interleaved_stereo,
    size_t frame_count,
    int16_t gain_db);

/* Moves the gain as gp100_usb_capture_publish would for frame_count frames, without writing the ring: for the
 * blocks no host reads (the ring is cleared when a stream starts, the gain is kept). */
bool gp100_usb_capture_advance_gain(
    gp100_usb_capture_ring_t *capture,
    size_t frame_count,
    int16_t gain_db);
/* Builds the device-to-host stereo stream from the independently selectable
 * factory Dry/Effect sources. The output may alias either input. */
bool gp100_usb_capture_select_sources(
    const int32_t *dry_interleaved_stereo,
    const int32_t *effect_interleaved_stereo,
    int32_t *output_interleaved_stereo,
    size_t frame_count,
    gp100_usb_record_source_t left_source,
    gp100_usb_record_source_t right_source);

size_t gp100_usb_capture_available(
    const gp100_usb_capture_ring_t *capture);

/* At the start of every audio block: starts the stream once the target is reached, then keeps it there. `early`: this
 * block is published right away (dry guitar on both sides), not after its effects. */
void gp100_usb_capture_block_start(gp100_usb_capture_ring_t *capture, bool early);

/* Reads the frames of one packet as they were recorded; silence until the stream has started. */
gp100_usb_capture_read_result_t gp100_usb_capture_read(
    gp100_usb_capture_ring_t *capture,
    int32_t *interleaved_stereo,
    size_t frame_count);

#ifdef __cplusplus
}
#endif

#endif
