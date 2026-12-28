#include "usb_audio_capture.h"

#include <string.h>

#define GP100_USB_CAPTURE_GAIN_STEP 0.01f
#define GP100_AUDIO24_SCALE_IN (1.0f / 8388608.0f)
#define GP100_AUDIO24_SCALE_OUT 8388607.0f

static uint16_t capture_target(uint16_t need, uint16_t reserve)
{
    const uint16_t target = (uint16_t)(need + GP100_USB_CAPTURE_MARGIN_FRAMES + reserve);

    return target > GP100_USB_CAPTURE_TARGET_EARLY_FRAMES ? target : GP100_USB_CAPTURE_TARGET_EARLY_FRAMES;
}

static void capture_start_target(gp100_usb_capture_ring_t *capture)
{
    capture->target = capture->early ? GP100_USB_CAPTURE_TARGET_EARLY_FRAMES :
        capture->effects_need == 0u ? GP100_USB_CAPTURE_TARGET_FRAMES :
        capture_target(capture->effects_need, 0u);
    capture->last_need = (uint16_t)(capture->target - GP100_USB_CAPTURE_MARGIN_FRAMES);
    capture->need = 0u;
    capture->window = 0u;
    capture->refill = 0u;
    capture->grow = false;
    capture->short_run = 0u;
    capture->short_block = false;
}

void gp100_usb_capture_reset(
    gp100_usb_capture_ring_t *capture)
{
    if (capture != NULL) {
        memset(capture, 0, sizeof(*capture));
        capture_start_target(capture);
        gp100_usb_audio_rate_reset(&capture->rate);
    }
}

void gp100_usb_capture_clear_buffer(
    gp100_usb_capture_ring_t *capture)
{
    if (capture != NULL) {
        const float gain = capture->current_gain;
        const float heard_gain = capture->heard_gain;
        const uint32_t restarts = capture->restarts;
        const uint32_t short_packets = capture->short_packets;
        const uint16_t effects_need = capture->effects_need;

        gp100_usb_capture_reset(capture);
        capture->current_gain = gain;
        capture->heard_gain = heard_gain;
        capture->restarts = restarts;
        capture->short_packets = short_packets;
        capture->effects_need = effects_need;
        capture_start_target(capture);
    }
}

bool gp100_usb_capture_gain_for_db(
    int16_t gain_db,
    float *gain)
{
    return gp100_usb_audio_gain_for_db(gain_db, gain);
}

static int32_t capture_sample(int32_t sample, float gain)
{
    float normalized = (float)sample * GP100_AUDIO24_SCALE_IN * gain;

    if (normalized > 1.0f) {
        normalized = 1.0f;
    } else if (normalized < -1.0f) {
        normalized = -1.0f;
    }
    return (int32_t)(normalized * GP100_AUDIO24_SCALE_OUT);
}

/* A block is about to be written: what the computer took since it began had to come out of the buffer. */
static void capture_measure_need(gp100_usb_capture_ring_t *capture)
{
    const uint16_t known = capture->need > capture->last_need ? capture->need : capture->last_need;
    const uint16_t need = capture->asked < GP100_USB_CAPTURE_TARGET_FRAMES ? capture->asked : GP100_USB_CAPTURE_TARGET_FRAMES;
    uint16_t target;

    if (capture->short_block && need <= known && capture->reserve < GP100_USB_CAPTURE_RESERVE_MAX_FRAMES) {
        capture->reserve += GP100_USB_CAPTURE_RESERVE_STEP_FRAMES;
    }
    if (capture->short_block) {
        capture->calm = 0u;
    }
    capture->short_block = false;
    if (need > capture->need) {
        capture->need = need;
    }
    target = capture_target(need > known ? need : known, capture->reserve);
    if (capture->keep && target < capture->target) {
        target = capture->target;
    }
    if (target > capture->target) {
        capture->grow = true;
    }
    capture->target = target;
    if (++capture->window >= GP100_USB_CAPTURE_WINDOW_BLOCKS) {
        capture->last_need = capture->need;
        if (!capture->early) {
            capture->effects_need = capture->need;
        }
        capture->need = 0u;
        capture->window = 0u;
        if (capture->reserve != 0u && ++capture->calm >= GP100_USB_CAPTURE_RESERVE_WINDOWS) {
            capture->reserve -= GP100_USB_CAPTURE_RESERVE_STEP_FRAMES;
            capture->calm = 0u;
        }
    }
}

bool gp100_usb_capture_publish(
    gp100_usb_capture_ring_t *capture,
    const int32_t *interleaved_stereo,
    size_t frame_count,
    int16_t gain_db)
{
    float target_gain;
    size_t frame;

    if (capture == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u ||
        capture->write_index >= GP100_USB_CAPTURE_RING_FRAMES ||
        !gp100_usb_capture_gain_for_db(gain_db, &target_gain)) {
        return false;
    }
    if (capture->started && frame_count != 0u) {
        capture_measure_need(capture);
    }
    if (gp100_usb_capture_available(capture) + frame_count >= GP100_USB_CAPTURE_RING_FRAMES) {
        /* The computer stopped reading: start again with what comes now. */
        capture->read_index = capture->write_index;
        capture->restarts += capture->started ? 1u : 0u;
        capture->started = false;
    }
    for (frame = 0u; frame < frame_count; ++frame) {
        size_t sample = frame * 2u;
        size_t ring_index = capture->write_index;

        capture->left[ring_index] = capture_sample(
            interleaved_stereo[sample], capture->heard_gain);
        capture->right[ring_index] = capture_sample(
            interleaved_stereo[sample + 1u], capture->heard_gain);

        /* The shipped code performs these as two sequential comparisons. */
        if (capture->current_gain < target_gain) {
            capture->current_gain += GP100_USB_CAPTURE_GAIN_STEP;
        }
        if (capture->current_gain > target_gain) {
            capture->current_gain -= GP100_USB_CAPTURE_GAIN_STEP;
        }
        capture->heard_gain = gp100_usb_audio_gain_follow(capture->heard_gain, capture->current_gain);

        ++capture->write_index;
        if (capture->write_index >= GP100_USB_CAPTURE_RING_FRAMES) {
            capture->write_index = 0u;
        }
    }
    return true;
}

bool gp100_usb_capture_advance_gain(
    gp100_usb_capture_ring_t *capture,
    size_t frame_count,
    int16_t gain_db)
{
    float target_gain;
    size_t frame;

    if (capture == NULL ||
        frame_count > SIZE_MAX / 2u ||
        capture->write_index >= GP100_USB_CAPTURE_RING_FRAMES ||
        !gp100_usb_capture_gain_for_db(gain_db, &target_gain)) {
        return false;
    }
    for (frame = 0u; frame < frame_count; ++frame) {
        const float gain = capture->current_gain;

        /* The same two comparisons as gp100_usb_capture_publish. */
        if (capture->current_gain < target_gain) {
            capture->current_gain += GP100_USB_CAPTURE_GAIN_STEP;
        }
        if (capture->current_gain > target_gain) {
            capture->current_gain -= GP100_USB_CAPTURE_GAIN_STEP;
        }
        if (capture->current_gain == gain) {
            break;   /* settled: every further frame leaves it there */
        }
    }
    capture->heard_gain = capture->current_gain;   /* nobody listens */
    return true;
}

bool gp100_usb_capture_select_sources(
    const int32_t *dry_interleaved_stereo,
    const int32_t *effect_interleaved_stereo,
    int32_t *output_interleaved_stereo,
    size_t frame_count,
    gp100_usb_record_source_t left_source,
    gp100_usb_record_source_t right_source)
{
    size_t frame;

    if ((left_source != GP100_USB_RECORD_SOURCE_DRY &&
         left_source != GP100_USB_RECORD_SOURCE_EFFECT) ||
        (right_source != GP100_USB_RECORD_SOURCE_DRY &&
         right_source != GP100_USB_RECORD_SOURCE_EFFECT) ||
        frame_count > SIZE_MAX / 2u ||
        (frame_count != 0u &&
         (dry_interleaved_stereo == NULL ||
          effect_interleaved_stereo == NULL ||
          output_interleaved_stereo == NULL))) {
        return false;
    }
    for (frame = 0u; frame < frame_count; ++frame) {
        const size_t sample = frame * 2u;
        const int32_t left = left_source == GP100_USB_RECORD_SOURCE_EFFECT
            ? effect_interleaved_stereo[sample]
            : dry_interleaved_stereo[sample];
        const int32_t right =
            right_source == GP100_USB_RECORD_SOURCE_EFFECT
            ? effect_interleaved_stereo[sample + 1u]
            : dry_interleaved_stereo[sample + 1u];

        output_interleaved_stereo[sample] = left;
        output_interleaved_stereo[sample + 1u] = right;
    }
    return true;
}

size_t gp100_usb_capture_available(
    const gp100_usb_capture_ring_t *capture)
{
    if (capture == NULL ||
        capture->write_index >= GP100_USB_CAPTURE_RING_FRAMES ||
        capture->read_index >= GP100_USB_CAPTURE_RING_FRAMES) {
        return 0u;
    }
    if (capture->write_index >= capture->read_index) {
        return capture->write_index - capture->read_index;
    }
    return GP100_USB_CAPTURE_RING_FRAMES - capture->read_index +
           capture->write_index;
}

static void zero_frames(int32_t *interleaved_stereo, size_t frame_count)
{
    memset(interleaved_stereo, 0, frame_count * 2u * sizeof(int32_t));
}

void gp100_usb_capture_block_start(gp100_usb_capture_ring_t *capture, bool early)
{
    const size_t available = gp100_usb_capture_available(capture);

    capture->asked = 0u;
    if (capture->early != early) {
        /* The source changed: the block comes at another moment, so the stream starts again with the other fill. */
        capture->early = early;
        capture_start_target(capture);
        capture->started = false;
    }
    if (capture->started) {
        if (capture->grow) {
            /* At once, one frame a packet, not at the pace that follows the clocks. */
            capture->refill = available < capture->target ? (uint16_t)(capture->target - available) : 0u;
            capture->grow = false;
        }
        gp100_usb_audio_rate_steer(&capture->rate, (int32_t)available - (int32_t)capture->target);
    } else if (available >= capture->target) {
        /* Drop what is over the target, so the delay is the same after every start. */
        capture->read_index = (capture->read_index + available - capture->target) %
                              GP100_USB_CAPTURE_RING_FRAMES;
        gp100_usb_audio_rate_reset(&capture->rate);
        capture->started = true;
    }
}

void gp100_usb_capture_idle_need(gp100_usb_capture_ring_t *capture, uint32_t frames)
{
    const uint16_t need = frames < 64u ? (uint16_t)frames : 64u;

    if (need > capture->need) {
        capture->need = need;
    }
    if (capture->need > capture->effects_need) {
        capture->effects_need = capture->need;
    }
    if (++capture->window >= GP100_USB_CAPTURE_WINDOW_BLOCKS) {
        capture->effects_need = capture->need;
        capture->need = 0u;
        capture->window = 0u;
    }
}

size_t gp100_usb_capture_next_frames(gp100_usb_capture_ring_t *capture)
{
    size_t frames = gp100_usb_audio_rate_next_frames(&capture->rate);
    const size_t available = gp100_usb_capture_available(capture);

    if (!capture->started) {
        return frames;
    }
    if (capture->asked < UINT16_MAX - frames) {
        capture->asked = (uint16_t)(capture->asked + frames);
    }
    if (capture->refill != 0u && frames > GP100_USB_CAPTURE_PACKET_MIN_FRAMES) {
        --frames;
        --capture->refill;
    }
    if (available >= frames) {
        capture->short_run = 0u;
        return frames;
    }
    if (capture->short_run >= GP100_USB_CAPTURE_SHORT_PACKETS_MAX) {
        return frames;                  /* the read finds the buffer dry and starts the stream again */
    }
    ++capture->short_run;
    ++capture->short_packets;
    capture->short_block = true;
    return available;
}

gp100_usb_capture_read_result_t gp100_usb_capture_read(
    gp100_usb_capture_ring_t *capture,
    int32_t *interleaved_stereo,
    size_t frame_count)
{
    size_t frame;

    if (capture == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / (2u * sizeof(int32_t)) ||
        capture->write_index >= GP100_USB_CAPTURE_RING_FRAMES ||
        capture->read_index >= GP100_USB_CAPTURE_RING_FRAMES) {
        return GP100_USB_CAPTURE_READ_ERROR;
    }
    if (capture->started && gp100_usb_capture_available(capture) < frame_count) {
        capture->started = false;
        ++capture->restarts;
        capture_start_target(capture);
    }
    if (!capture->started) {
        if (frame_count != 0u) {
            zero_frames(interleaved_stereo, frame_count);
        }
        return GP100_USB_CAPTURE_READ_BUFFERING;
    }
    for (frame = 0u; frame < frame_count; ++frame) {
        interleaved_stereo[frame * 2u] = capture->left[capture->read_index];
        interleaved_stereo[frame * 2u + 1u] = capture->right[capture->read_index];
        if (++capture->read_index >= GP100_USB_CAPTURE_RING_FRAMES) {
            capture->read_index = 0u;
        }
    }
    return GP100_USB_CAPTURE_READ_AUDIO;
}
