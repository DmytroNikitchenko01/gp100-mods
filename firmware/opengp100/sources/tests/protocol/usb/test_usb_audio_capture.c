#include "protocol/usb/usb_audio_capture.h"

#include <math.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>

static int close_enough(float actual, float expected)
{
    return fabsf(actual - expected) < 0.000001f;
}

static int test_gain_table(void)
{
    float gain;

    if (!gp100_usb_capture_gain_for_db(-20, &gain) ||
        !close_enough(gain, 0.1f) ||
        !gp100_usb_capture_gain_for_db(0, &gain) ||
        gain != 1.0f ||
        !gp100_usb_capture_gain_for_db(20, &gain) ||
        gain != 10.0f ||
        gp100_usb_capture_gain_for_db(-21, &gain) ||
        gp100_usb_capture_gain_for_db(21, &gain) ||
        gp100_usb_capture_gain_for_db(0, NULL)) {
        return 1;
    }
    return 0;
}

static int test_gain_table_against_artifact(const char *artifact_path)
{
    FILE *artifact = fopen(artifact_path, "rb");
    int16_t db;

    if (artifact == NULL) {
        return 1;
    }
    for (db = GP100_USB_CAPTURE_GAIN_MIN_DB;
         db <= GP100_USB_CAPTURE_GAIN_MAX_DB;
         ++db) {
        const long table_index =
            (long)(db - GP100_USB_CAPTURE_GAIN_MIN_DB) *
            (long)sizeof(uint32_t);
        uint32_t input_bits;
        uint32_t usb_bits;
        uint32_t reference_bits;
        float gain;

        if (fseek(artifact, 0x1cb760L + table_index, SEEK_SET) != 0 ||
            fread(&input_bits, sizeof(input_bits), 1u, artifact) != 1u ||
            fseek(artifact, 0x1cbe0cL + table_index, SEEK_SET) != 0 ||
            fread(&usb_bits, sizeof(usb_bits), 1u, artifact) != 1u ||
            !gp100_usb_capture_gain_for_db(db, &gain)) {
            fclose(artifact);
            return 2;
        }
        memcpy(&reference_bits, &gain, sizeof(reference_bits));
        if (reference_bits != input_bits || reference_bits != usb_bits) {
            fclose(artifact);
            return 3;
        }
    }
    fclose(artifact);
    return 0;
}

static int test_gain_slew_and_sample_conversion(void)
{
    gp100_usb_capture_ring_t capture;
    const int32_t samples[4] = {
        8388608, -8388608,
        8388608, -8388608
    };

    gp100_usb_capture_reset(&capture);
    if (!gp100_usb_capture_publish(&capture, samples, 2u, 0) ||
        capture.left[0] != 0 || capture.right[0] != 0 ||
        capture.left[1] != 83886 || capture.right[1] != -83886 ||
        capture.write_index != 2u ||
        !close_enough(capture.current_gain, 0.02f)) {
        return 1;
    }
    return 0;
}

static int test_source_selection(void)
{
    int32_t dry[4] = {1, 2, 3, 4};
    const int32_t effect[4] = {10, 20, 30, 40};
    int32_t output[4] = {0};

    if (!gp100_usb_capture_select_sources(
            dry, effect, output, 2u,
            GP100_USB_RECORD_SOURCE_DRY,
            GP100_USB_RECORD_SOURCE_EFFECT) ||
        output[0] != 1 || output[1] != 20 ||
        output[2] != 3 || output[3] != 40 ||
        !gp100_usb_capture_select_sources(
            dry, effect, dry, 2u,
            GP100_USB_RECORD_SOURCE_EFFECT,
            GP100_USB_RECORD_SOURCE_DRY) ||
        dry[0] != 10 || dry[1] != 2 || dry[2] != 30 || dry[3] != 4) {
        return 1;
    }
    if (gp100_usb_capture_select_sources(
            NULL, effect, output, 1u,
            GP100_USB_RECORD_SOURCE_DRY,
            GP100_USB_RECORD_SOURCE_EFFECT) ||
        gp100_usb_capture_select_sources(
            dry, effect, output, 1u,
            (gp100_usb_record_source_t)2,
            GP100_USB_RECORD_SOURCE_EFFECT) ||
        !gp100_usb_capture_select_sources(
            NULL, NULL, NULL, 0u,
            GP100_USB_RECORD_SOURCE_DRY,
            GP100_USB_RECORD_SOURCE_EFFECT)) {
        return 2;
    }
    return 0;
}

static int test_saturation_wrap_and_validation(void)
{
    gp100_usb_capture_ring_t capture;
    const int32_t samples[4] = {
        INT32_MAX, INT32_MIN,
        8388608, -8388608
    };

    gp100_usb_capture_reset(&capture);
    capture.current_gain = 10.0f;
    capture.write_index = GP100_USB_CAPTURE_RING_FRAMES - 1u;
    if (!gp100_usb_capture_publish(&capture, samples, 2u, 20) ||
        capture.left[319] != 8388607 || capture.right[319] != -8388607 ||
        capture.left[0] != 8388607 || capture.right[0] != -8388607 ||
        capture.write_index != 1u ||
        gp100_usb_capture_publish(NULL, samples, 2u, 0) ||
        gp100_usb_capture_publish(&capture, NULL, 2u, 0) ||
        gp100_usb_capture_publish(&capture, samples, SIZE_MAX, 0) ||
        gp100_usb_capture_publish(&capture, samples, 2u, 21) ||
        !gp100_usb_capture_publish(&capture, NULL, 0u, 0)) {
        return 1;
    }

    capture.write_index = GP100_USB_CAPTURE_RING_FRAMES;
    if (gp100_usb_capture_publish(&capture, samples, 2u, 0)) {
        return 2;
    }
    return 0;
}

/* Silence until a block starts with the target in the buffer, then the frames as they were recorded. */
static int test_reader(void)
{
    gp100_usb_capture_ring_t capture;
    int32_t output[12];

    gp100_usb_capture_reset(&capture);
    for (size_t i = 0u; i < GP100_USB_CAPTURE_RING_FRAMES; ++i) {
        capture.left[i] = (int32_t)i + 1;
        capture.right[i] = -(int32_t)i - 1;
    }
    capture.write_index = GP100_USB_CAPTURE_TARGET_FRAMES - 1u;
    gp100_usb_capture_block_start(&capture, false);
    output[0] = 1;
    if (capture.started || gp100_usb_capture_read(&capture, output, 6u) != GP100_USB_CAPTURE_READ_BUFFERING ||
        output[0] != 0 || capture.read_index != 0u) {
        return 1;
    }
    capture.write_index = GP100_USB_CAPTURE_TARGET_FRAMES + 20u;
    gp100_usb_capture_block_start(&capture, false);
    if (!capture.started || capture.read_index != 20u ||        /* the start drops what is over the target */
        gp100_usb_capture_read(&capture, output, 6u) != GP100_USB_CAPTURE_READ_AUDIO ||
        output[0] != 21 || output[1] != -21 || output[10] != 26 || capture.read_index != 26u) {
        return 2;
    }
    capture.read_index = 318u;                                  /* across the end of the ring */
    capture.write_index = 5u;
    if (gp100_usb_capture_read(&capture, output, 6u) != GP100_USB_CAPTURE_READ_AUDIO ||
        output[0] != 319 || output[2] != 320 || output[4] != 1 || capture.read_index != 4u) {
        return 3;
    }
    if (gp100_usb_capture_read(&capture, output, 6u) != GP100_USB_CAPTURE_READ_BUFFERING ||  /* dry: start again */
        capture.started || capture.restarts != 1u || output[0] != 0) {
        return 4;
    }
    return 0;
}

/* The fill at the start of a block steers the pace; a reader that went away does not leave old sound behind. */
static int test_steering_and_overrun(void)
{
    static gp100_usb_capture_ring_t capture;
    static const int32_t silence[128];

    gp100_usb_capture_reset(&capture);
    capture.started = true;
    capture.write_index = GP100_USB_CAPTURE_TARGET_FRAMES + 3u;
    for (unsigned block = 0u; block < 500u; ++block) {
        gp100_usb_capture_block_start(&capture, false);
    }
    if (capture.rate.step <= GP100_USB_RATE_NOMINAL_Q16) {
        return 1;
    }
    capture.write_index = GP100_USB_CAPTURE_TARGET_FRAMES - 3u;
    for (unsigned block = 0u; block < 500u; ++block) {
        gp100_usb_capture_block_start(&capture, false);
    }
    if (capture.rate.step >= GP100_USB_RATE_NOMINAL_Q16) {
        return 2;
    }
    for (unsigned block = 0u; block < 4u; ++block) {
        if (!gp100_usb_capture_publish(&capture, silence, 64u, 0)) {
            return 3;
        }
    }
    return !capture.started && capture.restarts == 1u &&
           gp100_usb_capture_available(&capture) < GP100_USB_CAPTURE_RING_FRAMES - 64u ? 0 : 4;
}

/* Dry on both sides: a small fill, more after every time it ran dry, never more than the full block; a change of the
 * source starts the stream again with the other fill. */
static int test_early_target(void)
{
    static gp100_usb_capture_ring_t capture;
    int32_t output[12];

    gp100_usb_capture_reset(&capture);
    capture.write_index = GP100_USB_CAPTURE_TARGET_EARLY_FRAMES;
    gp100_usb_capture_block_start(&capture, true);
    if (!capture.started || capture.target != GP100_USB_CAPTURE_TARGET_EARLY_FRAMES) {
        return 1;
    }
    for (unsigned dry = 1u; dry <= 20u; ++dry) {
        const unsigned expected = GP100_USB_CAPTURE_TARGET_EARLY_FRAMES + dry * GP100_USB_CAPTURE_TARGET_STEP_FRAMES;
        capture.read_index = capture.write_index = 0u;
        (void)gp100_usb_capture_read(&capture, output, 6u);
        if (capture.started || capture.restarts != dry ||
            capture.target != (expected < GP100_USB_CAPTURE_TARGET_FRAMES ? expected : GP100_USB_CAPTURE_TARGET_FRAMES)) {
            return 2;
        }
        capture.write_index = capture.target;
        gp100_usb_capture_block_start(&capture, true);
        if (!capture.started) {
            return 3;
        }
    }
    gp100_usb_capture_clear_buffer(&capture);           /* the next stream tries the small fill again */
    capture.write_index = GP100_USB_CAPTURE_TARGET_EARLY_FRAMES + 5u;
    gp100_usb_capture_block_start(&capture, true);
    if (!capture.started || capture.read_index != 5u) {
        return 4;
    }
    gp100_usb_capture_block_start(&capture, false);
    if (capture.started || capture.target != GP100_USB_CAPTURE_TARGET_FRAMES || capture.restarts != 20u) {
        return 5;
    }
    return 0;
}

static int test_clear_live_buffer(void)
{
    gp100_usb_capture_ring_t capture;
    const int32_t first_frame[] = {2000, -2000};
    size_t index;

    gp100_usb_capture_reset(&capture);
    capture.current_gain = 0.5f;
    capture.left[319] = 1;
    capture.right[319] = -1;
    capture.write_index = 23u;
    capture.read_index = 5u;
    capture.rate.step = 5u;
    capture.restarts = 3u;
    capture.started = true;
    gp100_usb_capture_clear_buffer(&capture);
    if (capture.write_index != 0u || capture.read_index != 0u ||
        capture.rate.step != GP100_USB_RATE_NOMINAL_Q16 || capture.started || capture.restarts != 3u ||
        capture.current_gain != 0.5f) {
        return 1;
    }
    for (index = 0u; index < GP100_USB_CAPTURE_RING_FRAMES; ++index) {
        if (capture.left[index] != 0 || capture.right[index] != 0) {
            return 2;
        }
    }
    if (!gp100_usb_capture_publish(&capture, first_frame, 1u, 0) ||
        capture.left[0] != 999 || capture.right[0] != -999) {
        return 3;
    }
    return 0;
}

/* While no host streams, the callback only advances the gain: it must end where publish leaves it, to the bit,
 * across level changes, partial blocks and long settled stretches. */
static int test_advance_gain_matches_publish(void)
{
    static gp100_usb_capture_ring_t published;
    static gp100_usb_capture_ring_t advanced;
    static int32_t block[128];
    uint32_t seed = 7u;
    size_t call;

    gp100_usb_capture_reset(&published);
    gp100_usb_capture_reset(&advanced);
    for (call = 0u; call < 20000u; ++call) {
        int16_t gain_db;
        size_t frames;

        seed = seed * 1664525u + 1013904223u;
        /* Mostly one level for a while, sometimes a new one anywhere in -20..+20 dB. */
        gain_db = (int16_t)((int32_t)((seed >> 8) % 41u) - 20);
        if ((seed >> 4) % 8u != 0u && call != 0u) {
            gain_db = (int16_t)(call / 400u % 41u) - 20;
        }
        frames = (seed >> 20) % 4u == 0u ? (seed >> 12) % 65u : 64u;
        if (!gp100_usb_capture_publish(&published, block, frames, gain_db) ||
            !gp100_usb_capture_advance_gain(&advanced, frames, gain_db)) {
            return 1;
        }
        if (memcmp(&published.current_gain, &advanced.current_gain, sizeof(float)) != 0) {
            fprintf(stderr, "call %zu: %.9g != %.9g\n", call,
                    (double)published.current_gain, (double)advanced.current_gain);
            return 2;
        }
    }
    if (gp100_usb_capture_advance_gain(NULL, 1u, 0) ||
        gp100_usb_capture_advance_gain(&advanced, 1u, 21) ||
        gp100_usb_capture_advance_gain(&advanced, SIZE_MAX, 0)) {
        return 3;
    }
    return 0;
}

static int test_reader_validation(void)
{
    gp100_usb_capture_ring_t capture;
    int32_t output[2];

    gp100_usb_capture_reset(&capture);
    if (gp100_usb_capture_read(NULL, output, 1u) !=
            GP100_USB_CAPTURE_READ_ERROR ||
        gp100_usb_capture_read(&capture, NULL, 1u) !=
            GP100_USB_CAPTURE_READ_ERROR ||
        gp100_usb_capture_read(&capture, output, SIZE_MAX) !=
            GP100_USB_CAPTURE_READ_ERROR ||
        gp100_usb_capture_read(&capture, NULL, 0u) !=
            GP100_USB_CAPTURE_READ_BUFFERING) {
        return 1;
    }
    capture.read_index = GP100_USB_CAPTURE_RING_FRAMES;
    if (gp100_usb_capture_read(&capture, output, 1u) !=
            GP100_USB_CAPTURE_READ_ERROR) {
        return 2;
    }
    return 0;
}

int main(int argc, char **argv)
{
    int result;

    if (argc != 2) {
        fprintf(stderr, "usage: %s APP_SDRAM_BIN\n", argv[0]);
        return 1;
    }
    result = test_gain_table();
    if (result != 0) {
        fprintf(stderr, "gain-table test failed: %d\n", result);
        return 10 + result;
    }
    result = test_gain_table_against_artifact(argv[1]);
    if (result != 0) {
        fprintf(stderr, "artifact-table test failed: %d\n", result);
        return 15 + result;
    }
    result = test_gain_slew_and_sample_conversion();
    if (result != 0) {
        fprintf(stderr, "gain/samples test failed: %d\n", result);
        return 20 + result;
    }
    result = test_source_selection();
    if (result != 0) {
        fprintf(stderr, "source-selection test failed: %d\n", result);
        return 25 + result;
    }
    result = test_saturation_wrap_and_validation();
    if (result != 0) {
        fprintf(stderr, "saturation/wrap test failed: %d\n", result);
        return 30 + result;
    }
    result = test_advance_gain_matches_publish();
    if (result != 0) {
        fprintf(stderr, "advance-gain test failed: %d\n", result);
        return 90 + result;
    }
    result = test_reader();
    if (result != 0) {
        fprintf(stderr, "reader test failed: %d\n", result);
        return 40 + result;
    }
    result = test_steering_and_overrun();
    if (result != 0) {
        fprintf(stderr, "steering test failed: %d\n", result);
        return 50 + result;
    }
    result = test_early_target();
    if (result != 0) {
        fprintf(stderr, "early target test failed: %d\n", result);
        return 100 + result;
    }
    result = test_reader_validation();
    if (result != 0) {
        fprintf(stderr, "reader-validation test failed: %d\n", result);
        return 60 + result;
    }
    result = test_clear_live_buffer();
    if (result != 0) {
        fprintf(stderr, "clear live buffer test failed: %d\n", result);
        return 80 + result;
    }
    return 0;
}
