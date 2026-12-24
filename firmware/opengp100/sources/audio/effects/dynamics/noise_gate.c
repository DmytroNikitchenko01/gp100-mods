#include "noise_gate.h"
#include "gp100_effect_profile.h"

#include <math.h>
#include <stdint.h>

#define GP100_GATE_THRESHOLD_SCALE 0.01f
#define GP100_GATE_DB_SPAN -100.0f
#define GP100_GATE_DECAY_E_FOLDS -2.1972f

#define GP100_GATE_CLOSE_AT 0.5f           /* of the threshold: -6 dB. A note that wavers around it does not make the gate flutter */
#define GP100_GATE_PIECE_FRAMES 64u        /* 1.45 ms */
#define GP100_GATE_LOW_COEFFICIENT 0.012741f  /* 1 - exp(-2 pi 90 / 44100): below 90 Hz is mostly hum. Twice: 50 Hz -12.6 dB, 60 Hz -10 */
#define GP100_GATE_HIGH_COEFFICIENT 0.509519f /* 1 - exp(-2 pi 5000 / 44100): above it is mostly hiss */
/* The gain falls this many times as fast (in dB) as the string does. */
#define GP100_GATE_FOLLOW 2.0f
#define GP100_GATE_FASTEST -0.0100f        /* of ln(gain) per sample: 60 dB in 16 ms, slow enough not to click */
#define GP100_GATE_SHUT 0.00003f           /* -90 dB: closed */

#define GP100_GATE_1_INCLUDED ((GP100_PROFILE_NOISE_REDUCTION & 1u) != 0u)
#define GP100_GATE_2_INCLUDED ((GP100_PROFILE_NOISE_REDUCTION & 2u) != 0u)

static bool gate_type_is_available(gp100_noise_gate_type_t type)
{
    return (GP100_GATE_1_INCLUDED && type == GP100_NOISE_GATE_1) ||
           (GP100_GATE_2_INCLUDED && type == GP100_NOISE_GATE_2);
}

static bool parameter_is_valid(float value)
{
    return value >= 0.0f && value <= 99.0f;
}

static float threshold_to_linear(float parameter)
{
    float normalized = parameter * GP100_GATE_THRESHOLD_SCALE;
    float threshold_db = (1.0f - normalized) * GP100_GATE_DB_SPAN;

    return powf(10.0f, threshold_db / 20.0f);
}

static float smoothing_coefficient(float seconds)
{
    return expf(GP100_GATE_DECAY_E_FOLDS /
                (seconds * GP100_NOISE_GATE_SAMPLE_RATE));
}

static bool configure(gp100_noise_gate_t *gate,
                      const float *parameters)
{
    float threshold;

    if (gate == NULL || parameters == NULL ||
        !parameter_is_valid(parameters[0])) {
        return false;
    }
    const bool gate_two = GP100_GATE_2_INCLUDED && gate->type == GP100_NOISE_GATE_2;
    if (gate_two &&
        (!parameter_is_valid(parameters[1]) ||
         !parameter_is_valid(parameters[2]))) {
        return false;
    }

    threshold = parameters[0];
    if (!gate->configured || gate->threshold_parameter != threshold) {
        gate->threshold_parameter = threshold;
        gate->threshold_linear = threshold_to_linear(threshold);
    }

    if (GP100_GATE_1_INCLUDED && gate->type == GP100_NOISE_GATE_1) {
        gate->attack_parameter = 0.0f;
        gate->release_parameter = 0.0f;
        /* Without knobs for them: fast enough for the pick, and slow for what dies away (a muted string closes it faster). */
        if (!gate->configured) {
            gate->attack_seconds = 0.001f;
            gate->release_seconds = 0.15f;
            gate->attack_coefficient = smoothing_coefficient(gate->attack_seconds);
            gate->release_coefficient = smoothing_coefficient(gate->release_seconds);
        }
    } else if (gate_two) {
        if (!gate->configured || gate->attack_parameter != parameters[1]) {
            gate->attack_parameter = parameters[1];
            gate->attack_seconds = parameters[1] * 0.01f * 0.019f + 0.001f;
            gate->attack_coefficient =
                smoothing_coefficient(gate->attack_seconds);
        }
        if (!gate->configured || gate->release_parameter != parameters[2]) {
            gate->release_parameter = parameters[2];
            gate->release_seconds = parameters[2] * 0.01f * 0.19f + 0.01f;
            gate->release_coefficient =
                smoothing_coefficient(gate->release_seconds);
        }
    }
    gate->configured = true;
    return true;
}

bool gp100_noise_gate_reset(
    gp100_noise_gate_t *gate,
    gp100_noise_gate_type_t type,
    const float *parameters)
{
    size_t piece;

    if (gate == NULL || !gate_type_is_available(type)) {
        return false;
    }

    gate->type = type;
    gate->threshold_parameter = 0.0f;
    gate->attack_parameter = 0.0f;
    gate->release_parameter = 0.0f;
    gate->threshold_linear = 0.0f;
    gate->attack_seconds = 0.0f;
    gate->release_seconds = 0.0f;
    gate->attack_coefficient = 0.0f;
    gate->release_coefficient = 0.0f;
    gate->gain = 0.0f;
    for (piece = 0u; piece < GP100_NOISE_GATE_PIECES; ++piece) {
        gate->peak[piece] = 0.0f;
    }
    gate->piece_peak = 0.0f;
    gate->low_1 = gate->low_2 = gate->high = 0.0f;
    gate->closing = 1.0f;
    gate->piece_frames = 0u;
    gate->open = false;
    gate->configured = false;
    return configure(gate, parameters);
}

/* A piece of the detector is complete: does the gate close, and how fast? */
static void finish_piece(gp100_noise_gate_t *gate)
{
    float before = 0.0f;
    float now = gate->piece_peak;
    float speed;
    size_t piece;

    /* The highest peak of the last pieces, and of those that end one piece earlier. */
    for (piece = 0u; piece < GP100_NOISE_GATE_PIECES - 1u; ++piece) {
        before = fmaxf(before, gate->peak[piece]);
        gate->peak[piece] = gate->peak[piece + 1u];
        now = fmaxf(now, gate->peak[piece]);
    }
    before = fmaxf(before, gate->peak[GP100_NOISE_GATE_PIECES - 1u]);
    gate->peak[GP100_NOISE_GATE_PIECES - 1u] = gate->piece_peak;
    gate->piece_peak = 0.0f;
    gate->piece_frames = 0u;

    if (gate->open) {
        if (now >= gate->threshold_linear * GP100_GATE_CLOSE_AT) {
            return;
        }
        gate->open = false;
        gate->closing = gate->release_coefficient;
    }
    if (gate->gain == 0.0f || now >= before) {
        return;
    }
    /* As fast as the string stops. It keeps the highest speed: when only the noise is left, that does not fall any more. */
    speed = GP100_GATE_FOLLOW / (float)GP100_GATE_PIECE_FRAMES * logf(fmaxf(now, 1.0e-9f) / before);
    gate->closing = fminf(gate->closing, expf(fmaxf(speed, GP100_GATE_FASTEST)));
}

bool gp100_noise_gate_process(
    gp100_noise_gate_t *gate,
    const float *parameters,
    float *interleaved_stereo,
    const float *detector_interleaved,
    size_t frame_count,
    bool enabled)
{
    size_t frame = 0u;

    if (gate == NULL || parameters == NULL || !gate->configured ||
        !gate_type_is_available(gate->type) ||
        (frame_count != 0u &&
         (interleaved_stereo == NULL || detector_interleaved == NULL)) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    if (!enabled || frame_count == 0u) {
        return true;
    }
    if (!configure(gate, parameters)) {
        return false;
    }

    const float threshold = gate->threshold_linear;
    const float attack = gate->attack_coefficient;

    while (frame < frame_count) {
        size_t end = frame + (GP100_GATE_PIECE_FRAMES - gate->piece_frames);
        /* In locals: the stores to the audio buffer may alias the gate's fields. */
        float low_1 = gate->low_1;
        float low_2 = gate->low_2;
        float high = gate->high;
        float gain = gate->gain;
        float peak = gate->piece_peak;
        bool open = gate->open;
        const float closing = gate->closing;

        if (end > frame_count) {
            end = frame_count;
        }
        gate->piece_frames = (uint16_t)(gate->piece_frames + (end - frame));
        for (; frame < end; ++frame) {
            const size_t sample = frame * 2u;
            float x = detector_interleaved[sample + 1u];

            low_1 += GP100_GATE_LOW_COEFFICIENT * (x - low_1);
            x -= low_1;
            low_2 += GP100_GATE_LOW_COEFFICIENT * (x - low_2);
            x -= low_2;
            high += GP100_GATE_HIGH_COEFFICIENT * (x - high);
            x = fabsf(high);
            if (x > peak) {
                peak = x;
            }
            if (x >= threshold) {
                open = true;
            }
            gain = open ? 1.0f - attack * (1.0f - gain) : gain * closing;
            interleaved_stereo[sample] *= gain;
            interleaved_stereo[sample + 1u] *= gain;
        }
        gate->low_1 = low_1;
        gate->low_2 = low_2;
        gate->high = high;
        gate->gain = !open && gain < GP100_GATE_SHUT ? 0.0f : gain;
        gate->piece_peak = peak;
        gate->open = open;
        if (gate->piece_frames >= GP100_GATE_PIECE_FRAMES) {
            finish_piece(gate);
        }
    }
    return true;
}
