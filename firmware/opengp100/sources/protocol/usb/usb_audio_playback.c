#include "usb_audio_playback.h"

#include <string.h>

#define GP100_USB_PLAYBACK_GAIN_STEP 0.01f
#define GP100_AUDIO24_SCALE_IN (1.0f / 8388608.0f)
#define GP100_AUDIO24_SCALE_OUT 8388607.0f

void gp100_usb_playback_reset(
    gp100_usb_playback_ring_t *playback)
{
    if (playback != NULL) {
        memset(playback, 0, sizeof(*playback));
        playback->target = GP100_USB_PLAYBACK_TARGET_FRAMES;
        gp100_usb_audio_rate_reset(&playback->rate);
    }
}

void gp100_usb_playback_clear_buffer(
    gp100_usb_playback_ring_t *playback)
{
    if (playback != NULL) {
        const float gain = playback->current_gain;
        const uint32_t restarts = playback->restarts;

        gp100_usb_playback_reset(playback);
        playback->current_gain = gain;
        playback->restarts = restarts;
    }
}

static int32_t playback_sample(int32_t sample, float gain)
{
    float normalized = (float)sample * GP100_AUDIO24_SCALE_IN * gain;

    if (normalized > 1.0f) {
        normalized = 1.0f;
    } else if (normalized < -1.0f) {
        normalized = -1.0f;
    }
    return (int32_t)(normalized * GP100_AUDIO24_SCALE_OUT);
}

bool gp100_usb_playback_publish(
    gp100_usb_playback_ring_t *playback,
    const int32_t *interleaved_stereo,
    size_t frame_count,
    int16_t gain_db)
{
    float target_gain;
    size_t frame;

    if (playback == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u ||
        playback->write_index >= GP100_USB_PLAYBACK_RING_FRAMES ||
        !gp100_usb_audio_gain_for_db(gain_db, &target_gain)) {
        return false;
    }
    if (gp100_usb_playback_available(playback) + frame_count >= GP100_USB_PLAYBACK_RING_FRAMES) {
        /* No audio block reads (the engine is stopped), or the computer ignores the pace: start again. */
        playback->read_index = playback->write_index;
        playback->restarts += playback->started ? 1u : 0u;
        playback->started = false;
        gp100_usb_audio_rate_reset(&playback->rate);
    }
    for (frame = 0u; frame < frame_count; ++frame) {
        size_t sample = frame * 2u;
        size_t ring_index = playback->write_index;

        playback->left[ring_index] = playback_sample(
            interleaved_stereo[sample], playback->current_gain);
        playback->right[ring_index] = playback_sample(
            interleaved_stereo[sample + 1u], playback->current_gain);

        if (playback->current_gain < target_gain) {
            playback->current_gain += GP100_USB_PLAYBACK_GAIN_STEP;
        }
        if (playback->current_gain > target_gain) {
            playback->current_gain -= GP100_USB_PLAYBACK_GAIN_STEP;
        }

        ++playback->write_index;
        if (playback->write_index >= GP100_USB_PLAYBACK_RING_FRAMES) {
            playback->write_index = 0u;
        }
    }
    return true;
}

size_t gp100_usb_playback_available(
    const gp100_usb_playback_ring_t *playback)
{
    if (playback == NULL ||
        playback->write_index >= GP100_USB_PLAYBACK_RING_FRAMES ||
        playback->read_index >= GP100_USB_PLAYBACK_RING_FRAMES) {
        return 0u;
    }
    if (playback->write_index >= playback->read_index) {
        return playback->write_index - playback->read_index;
    }
    return GP100_USB_PLAYBACK_RING_FRAMES - playback->read_index +
           playback->write_index;
}

gp100_usb_playback_read_result_t gp100_usb_playback_read(
    gp100_usb_playback_ring_t *playback,
    int32_t *interleaved_stereo,
    size_t frame_count)
{
    size_t available;
    size_t frame;

    if (playback == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / (2u * sizeof(int32_t)) ||
        playback->write_index >= GP100_USB_PLAYBACK_RING_FRAMES ||
        playback->read_index >= GP100_USB_PLAYBACK_RING_FRAMES) {
        return GP100_USB_PLAYBACK_READ_ERROR;
    }

    available = gp100_usb_playback_available(playback);
    if (playback->started && available < frame_count) {
        playback->started = false;
        ++playback->restarts;
        playback->target += GP100_USB_PLAYBACK_TARGET_STEP_FRAMES;
        if (playback->target > GP100_USB_PLAYBACK_TARGET_MAX_FRAMES) {
            playback->target = GP100_USB_PLAYBACK_TARGET_MAX_FRAMES;
        }
        gp100_usb_audio_rate_reset(&playback->rate);
    } else if (playback->started) {
        gp100_usb_audio_rate_steer(&playback->rate, (int32_t)playback->target - (int32_t)available);
    } else if (available >= playback->target) {
        /* Drop what is over the target, so the delay is the same after every start. */
        playback->read_index = (playback->read_index + available - playback->target) %
                               GP100_USB_PLAYBACK_RING_FRAMES;
        playback->started = true;
    }
    if (!playback->started) {
        if (frame_count != 0u) {
            memset(interleaved_stereo, 0, frame_count * 2u * sizeof(int32_t));
        }
        return GP100_USB_PLAYBACK_READ_BUFFERING;
    }
    for (frame = 0u; frame < frame_count; ++frame) {
        interleaved_stereo[frame * 2u] = playback->left[playback->read_index];
        interleaved_stereo[frame * 2u + 1u] = playback->right[playback->read_index];
        if (++playback->read_index >= GP100_USB_PLAYBACK_RING_FRAMES) {
            playback->read_index = 0u;
        }
    }
    return GP100_USB_PLAYBACK_READ_AUDIO;
}
