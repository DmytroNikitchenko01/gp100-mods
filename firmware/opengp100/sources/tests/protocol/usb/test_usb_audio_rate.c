#include "protocol/usb/usb_audio_capture.h"
#include "protocol/usb/usb_audio_playback.h"
#include "protocol/usb/usb_audio_rate.h"

#include <stdio.h>
#include <string.h>

static int test_packets(void)
{
    gp100_usb_audio_rate_t rate;
    uint32_t frames = 0u;

    gp100_usb_audio_rate_reset(&rate);
    for (unsigned packet = 0u; packet < 80000u; ++packet) {     /* ten seconds */
        const uint8_t count = gp100_usb_audio_rate_next_frames(&rate);
        if (count != 5u && count != 6u) {
            return 1;
        }
        frames += count;
    }
    if (frames < 440999u || frames > 441001u) {
        return 2;
    }
    for (unsigned block = 0u; block < 1000u; ++block) {
        gp100_usb_audio_rate_steer(&rate, 1);
    }
    if (rate.step < 361267u + 31u || rate.step > 361267u + 34u) {       /* 1 frame: 1/11025 faster */
        return 3;
    }
    for (int32_t behind = -300; behind <= 300; behind += 600) {         /* far off: still 5 or 6 frames */
        for (unsigned block = 0u; block < 1000u; ++block) {
            gp100_usb_audio_rate_steer(&rate, behind);
        }
        for (unsigned packet = 0u; packet < 8000u; ++packet) {
            const uint8_t count = gp100_usb_audio_rate_next_frames(&rate);
            if (count != 5u && count != 6u) {
                return 4;
            }
        }
    }
    return 0;
}

/* A pedal and a computer with different clocks. Time runs in microframes of the computer (USB). The pedal's blocks start
 * by its own clock; a block delivers its recording `load` of a block later, and `load` jumps between nothing and nearly
 * the whole block; with `early` (dry guitar) it always comes 3 % into the block. The computer follows the feedback `delay` microframes late. Every frame must come through once, in
 * order. The delay of the recording follows the load, at most by a block; the dry guitar's stays where it was. */
static int test_two_clocks(double pedal_ppm, unsigned delay, bool early)
{
    static gp100_usb_capture_ring_t capture;
    static gp100_usb_playback_ring_t playback;
    static uint32_t asked[1024];
    const double block_length = 64.0 / (44100.0 * (1.0 + pedal_ppm * 1e-6)) * 8000.0;   /* in microframes */
    double next_block = 3.3;
    double next_write = 1e9;
    int32_t recorded = 0;       /* counters as signals: +1 per frame, small enough for the 24-bit float conversion */
    int32_t sent = 0;
    int32_t last_captured = -1;
    int32_t last_played = -1;
    int32_t pending[128];
    uint32_t host_phase = 0u;
    uint32_t seed = 1u;
    int32_t low = 1000;
    int32_t high = -1000;
    int result = 0;

    gp100_usb_capture_reset(&capture);
    gp100_usb_playback_reset(&playback);
    capture.current_gain = playback.current_gain = 1.0f;
    capture.heard_gain = playback.heard_gain = 1.0f;
    for (size_t i = 0u; i < 1024u; ++i) {
        asked[i] = GP100_USB_RATE_NOMINAL_Q16;
    }
    for (uint32_t microframe = 0u; microframe < 8000u * 60u; ++microframe) {
        /* What the pedal does before this packet. */
        while (next_block <= microframe || next_write <= microframe) {
            if (next_write <= next_block) {
                if (!gp100_usb_capture_publish(&capture, pending, 64u, 0)) {
                    return 1;
                }
                next_write = 1e9;
                continue;
            }
            int32_t heard[128];
            gp100_usb_capture_block_start(&capture, early);
            const bool was = playback.started;
            const gp100_usb_playback_read_result_t read = gp100_usb_playback_read(&playback, heard, 64u);
            if (was && read != GP100_USB_PLAYBACK_READ_AUDIO) {
                result = 2;
            }
            /* The first block of a stream fades in. */
            for (size_t i = 0u; was && read == GP100_USB_PLAYBACK_READ_AUDIO && i < 64u; ++i) {
                if (last_played >= 0 && heard[2u * i] != (last_played + 1) % 8000000) {
                    return 3;
                }
                last_played = heard[2u * i];
            }
            for (size_t i = 0u; i < 64u; ++i) {
                pending[2u * i] = pending[2u * i + 1u] = recorded;
                recorded = (recorded + 1) % 8000000;
            }
            seed = seed * 1664525u + 1013904223u;
            const double load = early || (microframe / 4000u) % 2u == 0u ? 0.03 : 0.90 + 0.08 * (double)(seed >> 24) / 255.0;
            next_write = next_block + load * block_length;
            next_block += block_length;
        }
        /* This microframe's packets. */
        const size_t in = gp100_usb_capture_next_frames(&capture);
        int32_t frames[16];
        const gp100_usb_capture_read_result_t got = gp100_usb_capture_read(&capture, frames, in);
        if (got == GP100_USB_CAPTURE_READ_BUFFERING && last_captured >= 0) {
            result = 4;
        }
        for (size_t i = 0u; got == GP100_USB_CAPTURE_READ_AUDIO && i < in; ++i) {
            if (last_captured >= 0 && frames[2u * i] != (last_captured + 1) % 8000000) {
                return 5;
            }
            last_captured = frames[2u * i];
        }
        if (microframe % 8u == 0u) {
            asked[(microframe / 8u) % 1024u] = playback.rate.step;
        }
        host_phase += asked[(microframe / 8u + 1024u - delay / 8u) % 1024u];
        const uint32_t out = host_phase >> 16;
        host_phase &= 0xffffu;
        if (out > 8u) {
            return 6;
        }
        for (uint32_t i = 0u; i < out; ++i) {
            frames[2u * i] = frames[2u * i + 1u] = sent;
            sent = (sent + 1) % 8000000;
        }
        if (!gp100_usb_playback_publish(&playback, frames, out, 0)) {
            return 6;
        }
        if (microframe > 8000u * 5u) {
            const int32_t fill = (int32_t)(recorded - last_captured + 8000000) % 8000000;
            low = fill < low ? fill : low;
            high = fill > high ? fill : high;
        }
    }
    if (capture.restarts != 0u || playback.restarts != 0u || high - low > 64 + 6 + 8 + (early ? 0 : 64)) {
        fprintf(stderr, "ppm %g delay %u early %d: restarts %u %u, recording delay %d..%d\n", pedal_ppm, delay, (int)early,
                (unsigned)capture.restarts, (unsigned)playback.restarts, (int)low, (int)high);
        return result != 0 ? result : 7;
    }
    return result;
}

int main(void)
{
    static const double clocks[] = {0.0, 60.0, -60.0, 250.0, -250.0};
    int result = test_packets();

    if (result != 0) {
        fprintf(stderr, "packet test failed: %d\n", result);
        return result;
    }
    for (size_t i = 0u; i < sizeof(clocks) / sizeof(clocks[0]); ++i) {
        for (unsigned delay = 8u; delay <= 400u; delay *= 7u) {         /* 1, 7 and 49 ms */
            result = test_two_clocks(clocks[i], delay, false);
            result = result != 0 ? result : test_two_clocks(clocks[i], delay, true);
            if (result != 0) {
                fprintf(stderr, "two clocks (%g ppm, feedback %u microframes late) failed: %d\n", clocks[i], delay, result);
                return 10 + result;
            }
        }
    }
    return 0;
}
