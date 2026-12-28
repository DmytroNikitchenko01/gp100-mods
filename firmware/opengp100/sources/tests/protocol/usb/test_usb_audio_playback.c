#include "protocol/usb/usb_audio_playback.h"

#include <math.h>
#include <stdio.h>
#include <stdint.h>

static int close_enough(float actual, float expected)
{
    return fabsf(actual - expected) < 0.000001f;
}

static int test_publish(void)
{
    gp100_usb_playback_ring_t playback;
    const int32_t samples[4] = {
        8388608, -8388608,
        INT32_MAX, INT32_MIN
    };

    gp100_usb_playback_reset(&playback);
    if (!gp100_usb_playback_publish(&playback, samples, 1u, 0) ||
        playback.left[0] != 0 || playback.right[0] != 0 ||
        playback.write_index != 1u ||
        !close_enough(playback.current_gain, 0.01f)) {
        return 1;
    }

    playback.current_gain = playback.heard_gain = 10.0f;
    playback.write_index = 319u;
    if (!gp100_usb_playback_publish(&playback, samples, 2u, 20) ||
        playback.left[319] != 8388607 ||
        playback.right[319] != -8388607 ||
        playback.left[0] != 8388607 || playback.right[0] != -8388607 ||
        playback.write_index != 1u) {
        return 2;
    }
    return 0;
}

/* Silence until a block finds the target in the buffer, then the frames as the computer sent them. */
static int test_reader(void)
{
    gp100_usb_playback_ring_t playback;
    int32_t output[128];

    gp100_usb_playback_reset(&playback);
    for (size_t i = 0u; i < GP100_USB_PLAYBACK_RING_FRAMES; ++i) {
        playback.left[i] = (int32_t)i + 1;
        playback.right[i] = -(int32_t)i - 1;
    }
    playback.write_index = GP100_USB_PLAYBACK_TARGET_FRAMES - 1u;
    output[0] = 1;
    if (gp100_usb_playback_read(&playback, output, 64u) != GP100_USB_PLAYBACK_READ_BUFFERING ||
        playback.started || output[0] != 0 || playback.read_index != 0u) {
        return 1;
    }
    playback.write_index = GP100_USB_PLAYBACK_TARGET_FRAMES + 30u;
    if (gp100_usb_playback_read(&playback, output, 64u) != GP100_USB_PLAYBACK_READ_AUDIO ||
        !playback.started || output[0] != 0 || output[64] != 31 || output[65] != -31 || output[126] != 93 || playback.read_index != 94u) {
        return 2;       /* the start drops what is over the target, and fades in over its first block */
    }
    if (gp100_usb_playback_read(&playback, output, 64u) != GP100_USB_PLAYBACK_READ_BUFFERING ||
        playback.started || playback.restarts != 1u || output[0] != 92 || output[126] != 0) {
        return 3;       /* dry: start again, after a fade from the last frame */
    }
    /* ... with more in the buffer each time, up to the limit. */
    for (size_t target = 98u, dry = 0u; dry < 10u; ++dry) {
        playback.read_index = 0u;
        playback.write_index = target - 1u;
        if (playback.target != target ||
            gp100_usb_playback_read(&playback, output, 64u) != GP100_USB_PLAYBACK_READ_BUFFERING) {
            return 4;
        }
        playback.write_index = target;
        if (gp100_usb_playback_read(&playback, output, 64u) != GP100_USB_PLAYBACK_READ_AUDIO) {
            return 5;
        }
        playback.write_index = playback.read_index;
        (void)gp100_usb_playback_read(&playback, output, 64u);
        target = target + 22u < 208u ? target + 22u : 208u;
    }
    gp100_usb_playback_clear_buffer(&playback);                 /* a new stream: from the smallest again */
    if (playback.target != GP100_USB_PLAYBACK_TARGET_FRAMES) {
        return 6;
    }
    return 0;
}

/* Too little in the buffer asks the computer for more, too much for less. */
static int test_steering_and_overrun(void)
{
    static gp100_usb_playback_ring_t playback;
    static const int32_t silence[96];
    int32_t output[128];

    gp100_usb_playback_reset(&playback);
    playback.started = true;
    for (unsigned block = 0u; block < 500u; ++block) {
        playback.read_index = 0u;
        playback.write_index = GP100_USB_PLAYBACK_TARGET_FRAMES - 4u;
        (void)gp100_usb_playback_read(&playback, output, 64u);
    }
    if (playback.rate.step <= GP100_USB_RATE_NOMINAL_Q16) {
        return 1;
    }
    for (unsigned block = 0u; block < 500u; ++block) {
        playback.read_index = 0u;
        playback.write_index = GP100_USB_PLAYBACK_TARGET_FRAMES + 4u;
        (void)gp100_usb_playback_read(&playback, output, 64u);
    }
    if (playback.rate.step >= GP100_USB_RATE_NOMINAL_Q16) {
        return 2;
    }
    for (unsigned packet = 0u; packet < 8u; ++packet) {         /* nobody reads: old sound does not stay behind */
        if (!gp100_usb_playback_publish(&playback, silence, 48u, 0)) {
            return 3;
        }
    }
    return !playback.started && playback.restarts == 1u && playback.rate.step == GP100_USB_RATE_NOMINAL_Q16 ? 0 : 4;
}

static int test_clear_live_buffer(void)
{
    gp100_usb_playback_ring_t playback;
    const int32_t first_frame[] = {2000, -2000};
    size_t index;

    gp100_usb_playback_reset(&playback);
    playback.current_gain = playback.heard_gain = 0.5f;
    playback.left[319] = 1;
    playback.right[319] = -1;
    playback.write_index = 23u;
    playback.read_index = 5u;
    playback.rate.step = 5u;
    playback.restarts = 3u;
    playback.started = true;
    gp100_usb_playback_clear_buffer(&playback);
    if (playback.write_index != 0u || playback.read_index != 0u ||
        playback.rate.step != GP100_USB_RATE_NOMINAL_Q16 || playback.started || playback.restarts != 3u ||
        playback.current_gain != 0.5f) {
        return 1;
    }
    for (index = 0u; index < GP100_USB_PLAYBACK_RING_FRAMES; ++index) {
        if (playback.left[index] != 0 || playback.right[index] != 0) {
            return 2;
        }
    }
    if (!gp100_usb_playback_publish(&playback, first_frame, 1u, 0) ||
        playback.left[0] != 999 || playback.right[0] != -999) {
        return 3;
    }
    return 0;
}

static int test_validation(void)
{
    gp100_usb_playback_ring_t playback;
    const int32_t input[2] = {0, 0};
    int32_t output[2];

    gp100_usb_playback_reset(&playback);
    if (gp100_usb_playback_publish(NULL, input, 1u, 0) ||
        gp100_usb_playback_publish(&playback, NULL, 1u, 0) ||
        gp100_usb_playback_publish(&playback, input, SIZE_MAX, 0) ||
        gp100_usb_playback_publish(&playback, input, 1u, 21) ||
        gp100_usb_playback_read(NULL, output, 1u) !=
            GP100_USB_PLAYBACK_READ_ERROR ||
        gp100_usb_playback_read(&playback, NULL, 1u) !=
            GP100_USB_PLAYBACK_READ_ERROR ||
        gp100_usb_playback_read(&playback, output, SIZE_MAX) !=
            GP100_USB_PLAYBACK_READ_ERROR) {
        return 1;
    }
    playback.read_index = GP100_USB_PLAYBACK_RING_FRAMES;
    if (gp100_usb_playback_read(&playback, output, 1u) !=
            GP100_USB_PLAYBACK_READ_ERROR) {
        return 2;
    }
    return 0;
}

int main(void)
{
    int result = test_publish();
    if (result != 0) {
        fprintf(stderr, "publish test failed: %d\n", result);
        return 10 + result;
    }
    result = test_reader();
    if (result != 0) {
        fprintf(stderr, "reader test failed: %d\n", result);
        return 20 + result;
    }
    result = test_steering_and_overrun();
    if (result != 0) {
        fprintf(stderr, "steering test failed: %d\n", result);
        return 30 + result;
    }
    result = test_validation();
    if (result != 0) {
        fprintf(stderr, "validation test failed: %d\n", result);
        return 40 + result;
    }
    result = test_clear_live_buffer();
    if (result != 0) {
        fprintf(stderr, "clear live buffer test failed: %d\n", result);
        return 60 + result;
    }
    return 0;
}
