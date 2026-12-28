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
/* Fill at the start of an audio block. The block's own 64 frames arrive when its effects are done, so the packets until
 * then come out of this. How many frames that is depends on the preset, so it is measured: the target is the most the
 * computer took before a block was written, in the last 0.4 to 0.7 s, and MARGIN more for the packet size and the clock
 * difference. While no stream runs the time the effects take is measured instead, so a stream starts with the right
 * fill: a program that also plays keeps the delay it starts with. TARGET_FRAMES is for a chain that fills its whole
 * block, or was not measured yet; TARGET_EARLY_FRAMES for the dry guitar on both sides, written right after the input
 * stage. */
#define GP100_USB_CAPTURE_TARGET_FRAMES 72u
#define GP100_USB_CAPTURE_TARGET_EARLY_FRAMES 16u
#define GP100_USB_CAPTURE_MARGIN_FRAMES 8u
#define GP100_USB_CAPTURE_WINDOW_BLOCKS 256u
/* A stream that runs short although no block took longer (the block started late) keeps this much more, up to the limit. */
#define GP100_USB_CAPTURE_RESERVE_STEP_FRAMES 4u
#define GP100_USB_CAPTURE_RESERVE_MAX_FRAMES 24u
/* ... and gives one step back after so many windows without a short packet (10 s). */
#define GP100_USB_CAPTURE_RESERVE_WINDOWS 27u
/* When the effects suddenly take longer the packets carry what is there: the sound goes on without a gap, only later.
 * After so many short packets in a row (two blocks) nothing comes any more, and the stream sends silence. */
#define GP100_USB_CAPTURE_SHORT_PACKETS_MAX 24u
#define GP100_USB_CAPTURE_PACKET_MIN_FRAMES 4u
#define GP100_USB_CAPTURE_GAIN_MIN_DB GP100_USB_AUDIO_GAIN_MIN_DB
#define GP100_USB_CAPTURE_GAIN_MAX_DB GP100_USB_AUDIO_GAIN_MAX_DB

typedef struct gp100_usb_capture_ring {
    int32_t left[GP100_USB_CAPTURE_RING_FRAMES];
    int32_t right[GP100_USB_CAPTURE_RING_FRAMES];
    size_t write_index;
    size_t read_index;
    gp100_usb_audio_rate_t rate;
    float current_gain;
    float heard_gain;       /* follows current_gain without a corner */
    uint32_t restarts;      /* times the stream ran dry or over and started again */
    uint32_t short_packets; /* packets that carried less than they should, because the block was not done */
    uint16_t target;        /* fill at the start of a block */
    uint16_t asked;         /* frames the computer took since the block began */
    uint16_t need;          /* the most of them before a block was written: in this window, and in the last one */
    uint16_t last_need;
    uint16_t window;        /* blocks in this window */
    uint16_t effects_need;  /* the last known one of a recording with effects, 0: none; kept when a stream ends */
    uint16_t reserve;
    uint16_t refill;        /* frames still to hold back, one a packet, to get to a higher target */
    uint8_t short_run;
    uint8_t calm;           /* windows since the last short packet */
    bool short_block;
    bool keep;              /* the computer plays, too: the buffer grows if it must, but does not shrink. What it would
                               give back only moves into the program's other buffer, and growing again costs a gap */
    bool grow;              /* the target went up: the next block start sees how much is missing */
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

/* Once per block while no stream runs: the frames a computer would have taken until this block was written. */
void gp100_usb_capture_idle_need(gp100_usb_capture_ring_t *capture, uint32_t frames);

/* Frames of the next packet, to be read with gp100_usb_capture_read: 5 or 6, 1 less while the buffer grows, and only what
 * is there while a block is late. */
size_t gp100_usb_capture_next_frames(gp100_usb_capture_ring_t *capture);

/* Reads the frames of one packet as they were recorded; silence until the stream has started. */
gp100_usb_capture_read_result_t gp100_usb_capture_read(
    gp100_usb_capture_ring_t *capture,
    int32_t *interleaved_stereo,
    size_t frame_count);

#ifdef __cplusplus
}
#endif

#endif
