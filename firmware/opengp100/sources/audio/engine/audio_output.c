#include "audio_output.h"
#include "protocol/usb/usb_audio_level.h"

#include <math.h>

#define GP100_AUDIO_OUTPUT_MAX_PERCENT 100u
#define GP100_AUDIO_INPUT_MIN_DB (-20)
#define GP100_AUDIO_INPUT_MAX_DB 20
#define GP100_AUDIO_INPUT_MAX_GAIN 10.0f
#define GP100_AUDIO_INPUT_GAIN_STEP 0.01f
#define GP100_AUDIO_BALANCE_STEP 0.05f

void gp100_audio_mix_output(
    float *interleaved_stereo, const int32_t *drums, size_t frame_count,
    float drum_scale, gp100_output_source_t left, gp100_output_source_t right)
{
    const bool chain_left = left != GP100_OUTPUT_DRUMS;
    const bool chain_right = right != GP100_OUTPUT_DRUMS;
    const bool drums_left = left != GP100_OUTPUT_CHAIN;
    const bool drums_right = right != GP100_OUTPUT_CHAIN;

    if (chain_left && chain_right && (drums == NULL || (!drums_left && !drums_right))) {
        return;
    }
    for (size_t frame = 0u; frame < frame_count; ++frame) {
        const size_t sample = frame * 2u;
        const float drum = drums != NULL ? (float)drums[frame] * drum_scale : 0.0f;
        const float left_chain = chain_left ? interleaved_stereo[sample] : 0.0f;
        const float right_chain = chain_right ? interleaved_stereo[sample + 1u] : 0.0f;
        interleaved_stereo[sample] = drums_left ? left_chain + drum : left_chain;
        interleaved_stereo[sample + 1u] = drums_right ? right_chain + drum : right_chain;
    }
}

float gp100_audio_fade_curve(unsigned position, unsigned length)
{
    const float x = (float)position / (float)length;
    return x * x * (3.0f - 2.0f * x);
}

void gp100_audio_mix_fade_reset(gp100_audio_mix_fade_t *fade)
{
    *fade = (gp100_audio_mix_fade_t){.position = GP100_AUDIO_MIX_FADE_FRAMES};
}

bool gp100_audio_mix_fade_set(gp100_audio_mix_fade_t *fade, const float gains[GP100_AUDIO_MIX_BUS_COUNT])
{
    bool changed = false;

    for (size_t bus = 0u; bus < GP100_AUDIO_MIX_BUS_COUNT; ++bus) {
        changed |= fade->to[bus] != gains[bus];
    }
    if (changed) {
        const float done = fade->started ? gp100_audio_fade_curve(fade->position, GP100_AUDIO_MIX_FADE_FRAMES) : 1.0f;

        for (size_t bus = 0u; bus < GP100_AUDIO_MIX_BUS_COUNT; ++bus) {
            fade->from[bus] += (fade->to[bus] - fade->from[bus]) * done;
            fade->to[bus] = gains[bus];
        }
        fade->position = fade->started ? 0u : GP100_AUDIO_MIX_FADE_FRAMES;
    }
    fade->started = true;
    return fade->position < GP100_AUDIO_MIX_FADE_FRAMES;
}

void gp100_audio_mix_fade_process(gp100_audio_mix_fade_t *fade, float *interleaved_stereo,
                                  const int32_t *loop_stereo, const int32_t *drums_mono,
                                  size_t frame_count, float pcm_scale)
{
    for (size_t frame = 0u; frame < frame_count; ++frame) {
        float gain[GP100_AUDIO_MIX_BUS_COUNT];
        const float drum = drums_mono != NULL ? (float)drums_mono[frame] * pcm_scale : 0.0f;

        if (fade->position < GP100_AUDIO_MIX_FADE_FRAMES) {
            ++fade->position;
        }
        const float done = gp100_audio_fade_curve(fade->position, GP100_AUDIO_MIX_FADE_FRAMES);
        for (size_t bus = 0u; bus < GP100_AUDIO_MIX_BUS_COUNT; ++bus) {
            gain[bus] = fade->from[bus] + (fade->to[bus] - fade->from[bus]) * done;
        }
        for (size_t side = 0u; side < 2u; ++side) {
            float *sample = &interleaved_stereo[2u * frame + side];
            const float loop = loop_stereo != NULL ? (float)loop_stereo[2u * frame + side] * pcm_scale : 0.0f;

            *sample = (*sample + loop * gain[GP100_AUDIO_MIX_LOOP]) * gain[GP100_AUDIO_MIX_CHAIN_LEFT + side] +
                      drum * gain[GP100_AUDIO_MIX_DRUMS_LEFT + side];
        }
    }
}

/* The gains below move one step per block. A step at the block's start is a jump that a pedal swell turns into a
 * 689 Hz buzz, so a moving gain goes there in a straight line and reaches the new value on the last frame. */
static __attribute__((noinline)) void apply_gain(float *interleaved_stereo, size_t frame_count,
                                                 float before, float after)
{
    size_t frame;

    if (before == after) {
        if (after == 1.0f) {
            return; /* times 1 changes no sample, infinite ones and NaN included */
        }
        for (frame = 0u; frame < frame_count * 2u; ++frame) {
            interleaved_stereo[frame] *= after;
        }
        return;
    }
    const float step = (after - before) / (float)frame_count;
    for (frame = 0u; frame < frame_count; ++frame) {
        const float gain = before + step * (float)(frame + 1u);
        interleaved_stereo[frame * 2u] *= gain;
        interleaved_stereo[frame * 2u + 1u] *= gain;
    }
}

void gp100_audio_output_level_reset(
    gp100_audio_output_level_t *level)
{
    if (level != NULL) {
        level->current_percent = 0.0f;
        level->target_percent = GP100_AUDIO_OUTPUT_MAX_PERCENT;
    }
}

bool gp100_audio_output_level_set_target(
    gp100_audio_output_level_t *level,
    uint8_t target_percent)
{
    if (level == NULL ||
        target_percent > GP100_AUDIO_OUTPUT_MAX_PERCENT) {
        return false;
    }
    level->target_percent = target_percent;
    return true;
}

bool gp100_audio_output_level_apply(
    gp100_audio_output_level_t *level,
    float *interleaved_stereo,
    size_t frame_count)
{
    float target;
    float before;

    if (level == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u ||
        level->target_percent > GP100_AUDIO_OUTPUT_MAX_PERCENT ||
        level->current_percent < 0.0f ||
        level->current_percent >
            (float)GP100_AUDIO_OUTPUT_MAX_PERCENT ||
        level->current_percent != level->current_percent) {
        return false;
    }
    target = (float)level->target_percent;
    before = level->current_percent / (float)GP100_AUDIO_OUTPUT_MAX_PERCENT;
    if (level->current_percent != target) {
        if (level->current_percent <= target) {
            level->current_percent += 1.0f;
        } else {
            level->current_percent -= 1.0f;
        }
    }
    apply_gain(interleaved_stereo, frame_count, before,
               level->current_percent / (float)GP100_AUDIO_OUTPUT_MAX_PERCENT);
    return true;
}

void gp100_audio_volume_pedal_reset(gp100_audio_volume_pedal_t *pedal)
{
    if (pedal != NULL) {
        pedal->current_gain = 0u;
        pedal->target_percent = GP100_AUDIO_OUTPUT_MAX_PERCENT;
    }
}

static bool step_integer_gain(gp100_audio_volume_pedal_t *level,
                              const float *interleaved_stereo,
                              size_t frame_count)
{
    unsigned target;

    if (level == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u ||
        level->target_percent > GP100_AUDIO_OUTPUT_MAX_PERCENT) {
        return false;
    }
    target = level->target_percent * UINT8_MAX / GP100_AUDIO_OUTPUT_MAX_PERCENT;
    if (level->current_gain < target) {
        ++level->current_gain;
    } else if (level->current_gain > target) {
        --level->current_gain;
    }
    return true;
}

static bool apply_integer_gain(gp100_audio_volume_pedal_t *level,
                               float *interleaved_stereo,
                               size_t frame_count,
                               float divisor)
{
    const unsigned before = level != NULL ? level->current_gain : 0u;

    if (!step_integer_gain(level, interleaved_stereo, frame_count)) {
        return false;
    }
    apply_gain(interleaved_stereo, frame_count, (float)before / divisor,
               (float)level->current_gain / divisor);
    return true;
}

bool gp100_audio_volume_pedal_apply(
    gp100_audio_volume_pedal_t *pedal,
    float *interleaved_stereo,
    size_t frame_count)
{
    return apply_integer_gain(pedal, interleaved_stereo, frame_count, UINT8_MAX);
}

/* Largest |pcm| whose product with gain 255 still fits in int32_t. */
#define GP100_PCM_GAIN_SAFE_MAX INT32_C(8421504)

bool gp100_audio_volume_pedal_apply_pcm(
    gp100_audio_volume_pedal_t *pedal,
    float *interleaved_stereo,
    size_t frame_count)
{
    const unsigned before = pedal != NULL ? pedal->current_gain : 0u;

    if (!step_integer_gain(pedal, interleaved_stereo, frame_count)) {
        return false;
    }
    const bool moving = pedal->current_gain != before;
    for (size_t sample = 0u; sample < frame_count * 2u; ++sample) {
        const float scaled = interleaved_stereo[sample] * 0x1p23f;
        int32_t pcm;
        if (!isfinite(scaled)) {
            pcm = 0;
        } else if (scaled >= 0x1p31f) {
            pcm = INT32_MAX;
        } else if (scaled <= -0x1p31f) {
            pcm = INT32_MIN;
        } else {
            pcm = (int32_t)scaled;
        }
        if (moving) {
            interleaved_stereo[sample] = (float)pcm * 0x1p-23f;
            continue; /* finite and in range now; the ramp follows */
        }
        if (pcm > GP100_PCM_GAIN_SAFE_MAX || pcm < -GP100_PCM_GAIN_SAFE_MAX) {
            /* pcm * 255 would overflow 32 bits: the stock MUL wrapped these hot
             * samples into noise (hard picks into a hot chain). Scale in float. */
            interleaved_stereo[sample] = (float)pcm * 0x1p-23f *
                ((float)pedal->current_gain / 255.0f);
        } else {
            /* In range: the stock integer result (32-bit, hardware divide). */
            interleaved_stereo[sample] =
                (float)((pcm * (int32_t)pedal->current_gain) / 255) * 0x1p-23f;
        }
    }
    if (moving) {
        apply_gain(interleaved_stereo, frame_count, (float)before / 255.0f,
                   (float)pedal->current_gain / 255.0f);
    }
    return true;
}

void gp100_audio_master_level_reset(gp100_audio_master_level_t *level)
{
    gp100_audio_volume_pedal_reset(level);
}

bool gp100_audio_master_level_apply(
    gp100_audio_master_level_t *level,
    float *interleaved_stereo,
    size_t frame_count)
{
    return apply_integer_gain(level, interleaved_stereo, frame_count, 256.0f);
}

const char gp100_fine_master_marker[] = "GP100-FINE-MASTER-1";

#define GP100_AUDIO_MASTER_FINE_STEP 197u      /* same full-ramp time as the stock +-1 of 255 per block */

uint32_t gp100_audio_master_fine_gain(uint8_t percent)
{
    const uint32_t p = percent > GP100_AUDIO_OUTPUT_MAX_PERCENT ? GP100_AUDIO_OUTPUT_MAX_PERCENT : percent;
    return (p * p * (p + 60u)) >> 5;
}

void gp100_audio_master_fine_reset(gp100_audio_master_fine_t *level)
{
    if (level != NULL) {
        level->current_gain = 0u;
        level->target_percent = GP100_AUDIO_OUTPUT_MAX_PERCENT;
    }
}

static float master_fine_scale(uint32_t gain)
{
    /* 255/256 = the stock level at MASTER 100, so the loudest setting is unchanged. */
    return ((float)gain / (float)GP100_AUDIO_MASTER_FINE_MAX) * (255.0f / 256.0f);
}

bool gp100_audio_master_fine_apply(
    gp100_audio_master_fine_t *level,
    float *interleaved_stereo,
    size_t frame_count)
{
    uint32_t target;
    uint32_t current;
    float before;

    if (level == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u ||
        level->target_percent > GP100_AUDIO_OUTPUT_MAX_PERCENT) {
        return false;
    }
    target = gp100_audio_master_fine_gain(level->target_percent);
    current = level->current_gain;
    before = master_fine_scale(current);
    if (current + GP100_AUDIO_MASTER_FINE_STEP <= target) {
        current += GP100_AUDIO_MASTER_FINE_STEP;
    } else if (current >= target + GP100_AUDIO_MASTER_FINE_STEP) {
        current -= GP100_AUDIO_MASTER_FINE_STEP;
    } else {
        current = target;
    }
    level->current_gain = (uint16_t)current;
    apply_gain(interleaved_stereo, frame_count, before, master_fine_scale(current));
    return true;
}

void gp100_audio_balance_reset(gp100_audio_balance_t *balance)
{
    *balance = (gp100_audio_balance_t){1.0f, 1.0f, 1.0f, 1.0f};
}

bool gp100_audio_balance_gains(int16_t half_db, float *left, float *right)
{
    if (half_db < -GP100_AUDIO_BALANCE_MAX_HALF_DB || half_db > GP100_AUDIO_BALANCE_MAX_HALF_DB) {
        return false;
    }
    *left = half_db > 0 ? powf(10.0f, (float)-half_db / 40.0f) : 1.0f;
    *right = half_db < 0 ? powf(10.0f, (float)half_db / 40.0f) : 1.0f;
    return true;
}

static float balance_step(float gain, float target)
{
    const float change = target - gain;
    return change > GP100_AUDIO_BALANCE_STEP ? gain + GP100_AUDIO_BALANCE_STEP
           : change < -GP100_AUDIO_BALANCE_STEP ? gain - GP100_AUDIO_BALANCE_STEP : target;
}

void gp100_audio_balance_apply(gp100_audio_balance_t *balance, float *interleaved_stereo, size_t frame_count)
{
    float left = balance->left;
    float right = balance->right;
    const float next_left = balance_step(left, balance->target_left);
    const float next_right = balance_step(right, balance->target_right);

    if (frame_count == 0u || (left == 1.0f && right == 1.0f && next_left == 1.0f && next_right == 1.0f)) {
        return;
    }
    const float slope_left = (next_left - left) / (float)frame_count;
    const float slope_right = (next_right - right) / (float)frame_count;
    for (size_t frame = 0u; frame < frame_count; ++frame) {
        left += slope_left;
        right += slope_right;
        interleaved_stereo[2u * frame] *= left;
        interleaved_stereo[2u * frame + 1u] *= right;
    }
    balance->left = next_left;          /* exactly, whatever the ramp's rounding */
    balance->right = next_right;
}

void gp100_audio_input_level_reset(
    gp100_audio_input_level_t *level)
{
    if (level != NULL) {
        level->current_gain = 0.0f;
        level->applied_gain = 0.0f;
        level->target_db = 0;
    }
}

bool gp100_audio_input_level_set_target(
    gp100_audio_input_level_t *level,
    int16_t target_db)
{
    if (level == NULL || target_db < GP100_AUDIO_INPUT_MIN_DB ||
        target_db > GP100_AUDIO_INPUT_MAX_DB) {
        return false;
    }
    level->target_db = target_db;
    return true;
}

bool gp100_audio_input_level_apply(
    gp100_audio_input_level_t *level,
    float *interleaved_stereo,
    size_t frame_count)
{
    float target_gain;
    size_t frame;

    if (level == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u ||
        level->target_db < GP100_AUDIO_INPUT_MIN_DB ||
        level->target_db > GP100_AUDIO_INPUT_MAX_DB ||
        level->current_gain < 0.0f ||
        level->current_gain > GP100_AUDIO_INPUT_MAX_GAIN ||
        level->current_gain != level->current_gain ||
        !gp100_usb_audio_gain_for_db(
            level->target_db, &target_gain)) {
        return false;
    }
    /* The factory performs two comparisons, preserving its near-target
     * no-progress quirk when the remaining difference is below 0.01. */
    float before = level->applied_gain;
    for (frame = 0u; frame < frame_count; ++frame) {
        const float gain = level->current_gain;

        if (level->current_gain < target_gain) {
            level->current_gain += GP100_AUDIO_INPUT_GAIN_STEP;
        }
        if (level->current_gain > target_gain) {
            level->current_gain -= GP100_AUDIO_INPUT_GAIN_STEP;
        }
        if (level->current_gain == gain) {
            break;      /* settled: every further frame leaves it there */
        }
    }
    /* Its walk is over in 12 frames for 1 dB, a corner that ticks at every step of the knob. What plays follows it, a
     * quarter of the way per block, and lands on it. */
    if (before != level->current_gain) {
        const float rest = level->current_gain - before;
        const float after = fabsf(rest) <= 0.0005f * level->current_gain ? level->current_gain : before + 0.25f * rest;
        const float step = frame_count != 0u ? (after - before) / (float)frame_count : 0.0f;

        for (frame = 0u; frame < frame_count; ++frame) {
            const float gain = before + step * (float)(frame + 1u);
            for (size_t side = 0u; side < 2u; ++side) {
                const float sample = interleaved_stereo[frame * 2u + side] * gain;
                interleaved_stereo[frame * 2u + side] = sample > 1.0f ? 1.0f : sample < -1.0f ? -1.0f : sample;
            }
        }
        level->applied_gain = frame_count != 0u ? after : before;
        return true;
    }
    for (frame = 0u; frame < frame_count * 2u; ++frame) {
        const float sample = interleaved_stereo[frame] * before;
        interleaved_stereo[frame] = sample > 1.0f ? 1.0f : sample < -1.0f ? -1.0f : sample;
    }
    return true;
}
