#include "compressor.h"

#include <math.h>
#include <stdint.h>
#include <string.h>

/* The two pedal compressors. Both play the string at an even level: Sustain says how quiet a note may get before it is no longer held up.
 *
 * Valeton's models had the gain follow the rectified wave itself, so it shook within every period of a low note; the pick came through up to
 * 25 dB above the note that followed it; more Sustain was quieter; and below 20 the knob did nothing. Here
 *  - the level is the highest peak of the last 16 ms: constant for a steady note, however low, and up at once with the pick;
 *  - the gain may lag behind by no more than the "pop" (a few dB): the pick stays audible, and the rest of it is cut like by the pedal's amplifier;
 *  - the knee is soft and the ratio 8:1, so that soft and hard playing still differ;
 *  - the gain after it goes with Sustain, so a string of usual level comes out equally loud;
 *  - what lies below any string is not lifted: no hiss swells up between two notes;
 *  - both channels get the same gain, so a stereo sound stays one. */

#define COMP_SLEW 0.0001f                  /* of a knob's whole way, per sample */
#define LOG2_PER_DB 0.166096405f
#define DRIVE_LEAST_DB 9.5f                /* the pedals' gain before the detector, for Sustain 0 and for 100 */
#define DRIVE_RANGE_DB 30.8f
#define THRESHOLD_DB -10.0f
#define KNEE_DB 12.0f
#define SLOPE 0.875f                       /* 8:1 */
#define USUAL_LEVEL_DB -20.0f              /* a string played as usual; its gain does not depend on Sustain */
#define LEAST_LEVEL 1.0e-6f
#define FLOOR_DB -62.0f                    /* below it there is only noise: Sustain does not lift it */
#define HUSH_OPENS 0.02f                   /* 1 ms */
#define HUSH_CLOSES 0.0001f                /* 0.2 s */
#define ROSS_POP_DB 4.5f
#define ROSS_GAIN 5.95f                    /* for the usual level, Output 100 */
#define C4_GAIN 4.80f

static const float comp4_clip_curve[100] = {
    0.0000f, 0.0000f, 0.0012f, 0.0020f, 0.0032f,
    0.0040f, 0.0052f, 0.0060f, 0.0072f, 0.0080f,
    0.0092f, 0.0104f, 0.0112f, 0.0124f, 0.0131f,
    0.0143f, 0.0151f, 0.0163f, 0.0171f, 0.0183f,
    0.0195f, 0.0203f, 0.0215f, 0.0223f, 0.0235f,
    0.0243f, 0.0256f, 0.0264f, 0.0276f, 0.0284f,
    0.0297f, 0.0309f, 0.0317f, 0.0330f, 0.0339f,
    0.0352f, 0.0361f, 0.0375f, 0.0384f, 0.0398f,
    0.0413f, 0.0423f, 0.0439f, 0.0449f, 0.0466f,
    0.0478f, 0.0496f, 0.0509f, 0.0529f, 0.0544f,
    0.0566f, 0.0591f, 0.0608f, 0.0635f, 0.0655f,
    0.0686f, 0.0709f, 0.0745f, 0.0771f, 0.0813f,
    0.0858f, 0.0891f, 0.0944f, 0.0982f, 0.1044f,
    0.1088f, 0.1159f, 0.1211f, 0.1294f, 0.1354f,
    0.1451f, 0.1557f, 0.1634f, 0.1757f, 0.1845f,
    0.1988f, 0.2091f, 0.2256f, 0.2374f, 0.2565f,
    0.2773f, 0.2921f, 0.3160f, 0.3330f, 0.3604f,
    0.3800f, 0.4114f, 0.4337f, 0.4695f, 0.4950f,
    0.5358f, 0.5799f, 0.6112f, 0.6612f, 0.6967f,
    0.7533f, 0.7934f, 0.8574f, 0.9027f, 0.9748f
};

static const gp100_biquad_coefficients_t comp_filter_coefficients[2] = {
    {
        0x1.3c6a0ap-1f, -0x1.24d2p+0f, 0x1.0d3c36p-1f,
        1.0f, -0x1.d8259cp+0f, 0x1.b0723ap-1f
    },
    {
        0x1.24d2p+0f, 0x1.7a293ap-2f, 0x1.1fad44p-7f,
        1.0f, 0x1.10921ep-7f, 0x1.48d55cp-17f
    }
};

static float move_toward(float current, float target, float way)
{
    return fabsf(target - current) <= way ? target : current + (target > current ? way : -way);
}

static float time_step(float seconds)
{
    /* 90 % of the way in this time */
    return -expm1f(-2.1972f / (seconds * 44100.0f));
}

static float process_biquad(
    gp100_biquad_channel_state_t *state,
    const gp100_biquad_coefficients_t *coefficients,
    float input)
{
    float output = input * coefficients->b0 +
                   state->x1 * coefficients->b1 +
                   state->x2 * coefficients->b2 -
                   state->y1 * coefficients->a1 -
                   state->y2 * coefficients->a2;

    state->x2 = state->x1;
    state->x1 = input;
    state->y2 = state->y1;
    state->y1 = output;
    return output;
}

static float threshold_of(float sustain)
{
    return (THRESHOLD_DB - DRIVE_LEAST_DB - DRIVE_RANGE_DB * sustain) * LOG2_PER_DB;
}

/* The gain reduction for a level, both log2. */
static float reduction_for(float level, float threshold)
{
    const float knee = KNEE_DB * LOG2_PER_DB;
    const float over = level - threshold + 0.5f * knee;

    if (over <= 0.0f) {
        return 0.0f;
    }
    return SLOPE * (over < knee ? over * over * (0.5f / knee) : over - 0.5f * knee);
}


static void core_reset(gp100_comp_core_t *core)
{
    memset(core, 0, sizeof(*core));
    memcpy(core->filter_coefficients, comp_filter_coefficients,
           sizeof(comp_filter_coefficients));
}

static void set_target(gp100_comp_core_t *core, float level)
{
    const float log_level = log2f(fmaxf(level, LEAST_LEVEL));

    core->level = level;
    core->target = reduction_for(log_level, core->threshold);
    core->hush_target = fminf(fmaxf(FLOOR_DB * LOG2_PER_DB - log_level, 0.0f), core->lifted);
}

/* SUSTAIN and OUTPUT have moved. */
static void set_gains(gp100_comp_core_t *core, float sustain, float output, float gain)
{
    core->threshold = threshold_of(sustain);
    core->lifted = reduction_for(USUAL_LEVEL_DB * LOG2_PER_DB, core->threshold);
    core->makeup = gain * output * exp2f(core->lifted);
    set_target(core, core->level);
}

static void finish_piece(gp100_comp_core_t *core)
{
    float held = core->piece_peak;
    size_t piece;

    for (piece = 0u; piece + 1u < GP100_COMP_PIECES; ++piece) {
        core->peak[piece] = core->peak[piece + 1u];
        held = fmaxf(held, core->peak[piece]);
    }
    core->peak[GP100_COMP_PIECES - 1u] = core->piece_peak;
    core->held = held;
    core->piece_peak = 0.0f;
    core->piece_frames = 0u;
    if (held != core->level) {
        set_target(core, held);
    }
}

/* One frame: `level` is what the detector hears. */
static inline __attribute__((always_inline)) void core_frame(
    gp100_comp_core_t *core, float level, float attack_step, float release_step, float pop, float makeup, float *frame)
{
    float gain;
    size_t channel;

    if (level > core->piece_peak) {
        core->piece_peak = level;
        if (level > core->level) {
            set_target(core, level);
        }
    }
    if (core->target > core->reduction) {
        core->reduction = fmaxf(core->reduction + attack_step * (core->target - core->reduction), core->target - pop);
    } else {
        core->reduction += release_step * (core->target - core->reduction);
    }
    core->hush += (core->hush_target < core->hush ? HUSH_OPENS : HUSH_CLOSES) * (core->hush_target - core->hush);
    gain = makeup * exp2f(-core->reduction - core->hush);
    for (channel = 0u; channel < 2u; ++channel) {
        float x = frame[channel] * gain;

        x = process_biquad(&core->filter_state[0][channel], &core->filter_coefficients[0], x);
        frame[channel] = process_biquad(&core->filter_state[1][channel], &core->filter_coefficients[1], x);
    }
    if (++core->piece_frames >= GP100_COMP_PIECE_FRAMES) {
        finish_piece(core);
    }
}

__attribute__((cold)) bool gp100_comp_reset(gp100_comp_t *compressor,
                           uint8_t sustain,
                           uint8_t output)
{
    if (compressor == NULL || sustain > 99u || output > 99u) {
        return false;
    }

    memset(compressor, 0, sizeof(*compressor));
    compressor->sustain = (float)sustain * 0.01f;
    compressor->output_level = (float)output * 0.01f;
    compressor->attack_step = time_step(0.004f);
    compressor->release_step = time_step(0.24f);
    core_reset(&compressor->core);
    set_gains(&compressor->core, compressor->sustain, compressor->output_level, ROSS_GAIN);
    compressor->configured = true;
    return true;
}

bool gp100_comp_process(gp100_comp_t *compressor,
                             uint8_t sustain,
                             uint8_t output,
                             float *interleaved_stereo,
                             size_t frame_count,
                             bool enabled)
{
    size_t frame;
    float makeup;
    float makeup_step;

    if (compressor == NULL || !compressor->configured || sustain > 99u ||
        output > 99u ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    if (frame_count == 0u) {
        return true;
    }

    const float way = COMP_SLEW * (float)frame_count;
    const float sustain_before = compressor->sustain;
    const float output_before = compressor->output_level;

    compressor->sustain = move_toward(sustain_before, (float)sustain * 0.01f, way);
    compressor->output_level = move_toward(output_before, (float)output * 0.01f, way);
    makeup = compressor->core.makeup;
    if (compressor->sustain != sustain_before || compressor->output_level != output_before) {
        set_gains(&compressor->core, compressor->sustain, compressor->output_level, ROSS_GAIN);
    }
    if (!enabled) {
        return true;
    }
    makeup_step = (compressor->core.makeup - makeup) / (float)frame_count;
    for (frame = 0u; frame < frame_count; ++frame, interleaved_stereo += 2) {
        makeup += makeup_step;
        core_frame(&compressor->core,
                   fmaxf(fabsf(interleaved_stereo[0]), fabsf(interleaved_stereo[1])),
                   compressor->attack_step, compressor->release_step,
                   ROSS_POP_DB * LOG2_PER_DB, makeup, interleaved_stereo);
    }
    return true;
}

static void configure_comp4_attack(gp100_comp4_t *compressor)
{
    /* The pedal's knob sets how fast the detector's capacitor is charged again: a slower attack comes with a slower recovery. */
    const float attack_time = compressor->attack * 0.008f + 0.002f;

    compressor->attack_step = time_step(attack_time);
    compressor->release_step = time_step(attack_time * 50.0f);
    compressor->pop = (2.0f + 5.0f * compressor->attack) * LOG2_PER_DB;
}

static void configure_comp4_prefilter(gp100_comp4_t *compressor)
{
    float clip = compressor->clip;
    gp100_comp4_prefilter_coefficients_t *coefficients =
        &compressor->prefilter_coefficients;

    /* divided by the first denominator, so that the sample loop does not have to */
    const float scale = 1.0f / (clip + 0.002938661f);

    coefficients->numerator[0] = scale * (clip * 0.2938786f + 0.0010096839f);
    coefficients->numerator[1] = scale * (0.001011194f - clip * 0.29343906f);
    coefficients->numerator[2] = scale * (clip * -0.2938786f - 0.0010066637f);
    coefficients->numerator[3] = scale * (clip * 0.29343906f - 0.0010081738f);
    coefficients->denominator[0] = 1.0f;
    coefficients->denominator[1] = scale * (clip * -2.0002854f - 0.00058403675f);
    coefficients->denominator[2] = scale * (clip * 1.0515488f - 0.0029355402f);
    coefficients->denominator[3] = scale * (0.0005871577f - clip * 0.051248256f);
}

static float process_comp4_prefilter(gp100_comp4_prefilter_state_t *state,
                                     const gp100_comp4_prefilter_coefficients_t *coefficients,
                                     float input)
{
    float output = input * coefficients->numerator[0] +
                   state->input[0] * coefficients->numerator[1] +
                   state->input[1] * coefficients->numerator[2] +
                   state->input[2] * coefficients->numerator[3] -
                   state->output[0] * coefficients->denominator[1] -
                   state->output[1] * coefficients->denominator[2] -
                   state->output[2] * coefficients->denominator[3];

    state->input[2] = state->input[1];
    state->input[1] = state->input[0];
    state->input[0] = input;
    state->output[2] = state->output[1];
    state->output[1] = state->output[0];
    state->output[0] = output;
    return output;
}

__attribute__((cold)) bool gp100_comp4_reset(gp100_comp4_t *compressor,
                            uint8_t sustain,
                            uint8_t attack,
                            uint8_t output,
                            uint8_t clip)
{
    if (compressor == NULL || sustain > 99u || attack > 99u ||
        output > 99u || clip > 99u) {
        return false;
    }

    memset(compressor, 0, sizeof(*compressor));
    compressor->sustain = (float)sustain * 0.01f;
    compressor->attack = (float)attack * 0.01f;
    compressor->output_level = (float)output * 0.01f;
    compressor->clip = comp4_clip_curve[clip];
    configure_comp4_attack(compressor);
    configure_comp4_prefilter(compressor);
    core_reset(&compressor->core);
    set_gains(&compressor->core, compressor->sustain, compressor->output_level, C4_GAIN);
    compressor->configured = true;
    return true;
}

bool gp100_comp4_process(gp100_comp4_t *compressor,
                              uint8_t sustain,
                              uint8_t attack,
                              uint8_t output,
                              uint8_t clip,
                              float *interleaved_stereo,
                              size_t frame_count,
                              bool enabled)
{
    size_t frame;
    float makeup;
    float makeup_step;

    if (compressor == NULL || !compressor->configured || sustain > 99u ||
        attack > 99u || output > 99u || clip > 99u ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    if (frame_count == 0u) {
        return true;
    }

    /* The knobs move once per block, also while off, so that they are right when the compressor comes on. */
    const float way = COMP_SLEW * (float)frame_count;
    const float sustain_before = compressor->sustain;
    const float attack_before = compressor->attack;
    const float output_before = compressor->output_level;
    const float clip_before = compressor->clip;

    compressor->sustain = move_toward(sustain_before, (float)sustain * 0.01f, way);
    compressor->attack = move_toward(attack_before, (float)attack * 0.01f, way);
    compressor->output_level = move_toward(output_before, (float)output * 0.01f, way);
    compressor->clip = move_toward(clip_before, comp4_clip_curve[clip], way);
    if (compressor->attack != attack_before) {
        configure_comp4_attack(compressor);
    }
    if (compressor->clip != clip_before) {
        configure_comp4_prefilter(compressor);
    }
    makeup = compressor->core.makeup;
    if (compressor->sustain != sustain_before || compressor->output_level != output_before) {
        set_gains(&compressor->core, compressor->sustain, compressor->output_level, C4_GAIN);
    }
    if (!enabled) {
        return true;
    }
    makeup_step = (compressor->core.makeup - makeup) / (float)frame_count;
    for (frame = 0u; frame < frame_count; ++frame, interleaved_stereo += 2) {
        const float left = process_comp4_prefilter(
            &compressor->prefilter_state[0], &compressor->prefilter_coefficients, interleaved_stereo[0]);
        const float right = process_comp4_prefilter(
            &compressor->prefilter_state[1], &compressor->prefilter_coefficients, interleaved_stereo[1]);

        makeup += makeup_step;
        core_frame(&compressor->core, fmaxf(fabsf(left), fabsf(right)),
                   compressor->attack_step, compressor->release_step,
                   compressor->pop, makeup, interleaved_stereo);
    }
    return true;
}
