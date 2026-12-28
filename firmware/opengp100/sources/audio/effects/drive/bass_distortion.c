#include "bass_distortion.h"

#include "audio/dsp/oversample_block.h"

#include "audio/effects/taper_curves.h"
#include "audio/dsp/knob_ramp_internal.h"

#include <math.h>
#include <string.h>

typedef struct bass_distortion_coefficients {
    float b[5];
    float a[5];
    size_t order;
} bass_distortion_coefficients_t;

/* The second stage: the factory's rational curve, within 0.5 dB. */
static const gp100_smooth_term_t curve[3] = {
    {0.3649f, 2.942042f, 0.0f}, {-1.2588f, 1.642845f, 0.0f}, {3.1137f, 0.6738544f, 0.0f}};

static float filter(gp100_bass_distortion_filter_t *state,
                    bass_distortion_coefficients_t c, float input)
{
    const float old_x[4] = {state->x1, state->x2, state->x3, state->x4};
    const float old_y[4] = {state->y1, state->y2, state->y3, state->y4};
    float output = c.b[0] * input;
    size_t i;
    for (i = 0u; i < c.order; ++i)
        output += c.b[i + 1u] * old_x[i] - c.a[i + 1u] * old_y[i];
    output /= c.a[0];
    state->x4 = state->x3; state->x3 = state->x2;
    state->x2 = state->x1; state->x1 = input;
    state->y4 = state->y3; state->y3 = state->y2;
    state->y2 = state->y1; state->y1 = output;
    return output;
}

static bass_distortion_coefficients_t input_coefficients(unsigned path,
                                                          float gain)
{
    float square = gain * gain;
    if (path == 0u) {
        float shared = square * -1.999667f + gain * 2.001179f + 0.374141f;
        return (bass_distortion_coefficients_t){
            {square * 17.67056f - gain * 13.13541f - 8.70982f,
             shared,
             square * -15.67089f + gain * 11.13725f + 8.332086f},
            {square + gain * 3.535147f - 5.575755f,
             shared,
             square * 0.9996666f - gain * 5.533302f + 5.198021f},
            2u};
    }
    return (bass_distortion_coefficients_t){
        {gain * 23.88749f + 0.3476386f,
         gain * -1.998489f - 0.01737911f,
         gain * -21.889f - 0.3298443f},
        {gain + 0.1462287f,
         gain * -1.998489f - 0.01737911f,
         gain * 0.9984894f - 0.1284344f},
        2u};
}

static bass_distortion_coefficients_t tone_coefficients(float bass,
                                                         float treble)
{
    float t2 = treble * treble;
    float b2 = bass * bass;
    float tb = treble * bass;
    float t2b = t2 * bass;
    float tb2 = treble * b2;
    float t2b2 = t2 * b2;
    return (bass_distortion_coefficients_t){
        {
            t2b2*.3811404f-t2b*.5348262f-t2*.7126435f-tb2*.5348262f+tb*.688512f+treble-b2*.02253194f+bass*.03161741f+.04212946f,
            t2b2*-.7740626f+t2b*1.060496f+t2*1.53975f+tb2*1.060496f-tb*1.346929f-treble*2.112584f+b2*.03423686f-bass*.0465234f-.06947934f,
            t2b2*.1305198f-t2b*.1095815f-t2*.3520827f-tb2*.1095815f+tb*.08864308f+treble*.3502678f+b2*.004163772f-bass*.009415117f-.004192862f,
            t2b2*.5365865f-t2b*.8230198f-t2*1.064797f-tb2*.8230198f+tb*1.109453f+treble*1.637632f-b2*.02378791f+bass*.03607445f+.04858579f,
            t2b2*-.2741842f+t2b*.4069316f+t2*.589774f+tb2*.4069316f-tb*.539679f-treble*.8753156f+b2*.007919218f-bass*.01175334f-.01703435f
        },
        {
            t2b2*.3811404f-t2b*.3049123f-t2*.7888715f-tb2*.3049123f+tb*.2286842f+treble*.6463428f-b2*.09876002f+bass*.09425363f+.1891645f,
            t2b2*-.7740626f+t2b*.6192501f+t2*1.694562f+tb2*.6192501f-tb*.4644376f-treble*1.386612f+b2*.1890494f-bass*.182202f-.3842766f,
            t2b2*.1305198f-t2b*.1044159f-t2*.3781867f-tb2*.1044159f+tb*.0783119f+treble*.3077701f-b2*.0219402f+bass*.02277295f+.06539092f,
            t2b2*.5365865f-t2b*.4292692f-t2*1.172115f-tb2*.4292692f+tb*.3219519f+treble*.9591553f-b2*.1311052f+bass*.1263476f+.2663029f,
            t2b2*-.2741842f+t2b*.2193473f+t2*.6446108f+tb2*.2193473f-tb*.1645105f-treble*.526656f+b2*.06275605f-bass*.06117221f-.136573f
        },
        4u};
}

/* Bass: a full turn in 28 ms (Treble keeps its 0.0001 a sample, 227 ms). */
#define BASS_DISTORTION_BASS_STEP 0.0008f

static float glide(float current, float target, float step)
{
    if (current < target) return fminf(current + step, target);
    if (current > target) return fmaxf(current - step, target);
    return target;
}

bool gp100_bass_distortion_reset(
    gp100_bass_distortion_t *effect, uint8_t gain, uint8_t blend,
    uint8_t volume, uint8_t bass, uint8_t treble)
{
    if (effect == NULL || gain > 99u || blend > 99u || volume > 99u ||
        bass > 99u || treble > 99u) return false;
    memset(effect, 0, sizeof(*effect));
    effect->gain = gp100_taper_value(gp100_taper_log_a, gain);
    effect->blend = effect->blend_target = gp100_taper_value(gp100_taper_linear, blend);
    effect->volume = effect->volume_target = gp100_taper_value(gp100_taper_log_a, volume);
    effect->bass = gp100_taper_value(gp100_taper_linear, bass);
    effect->treble = effect->treble_target = gp100_taper_value(gp100_taper_linear, treble);
    effect->configured = true;
    return true;
}

bool gp100_bass_distortion_process(
    gp100_bass_distortion_t *effect, uint8_t gain, uint8_t blend,
    uint8_t volume, uint8_t bass, uint8_t treble, float *audio,
    size_t frames, bool enabled)
{
    static const bass_distortion_coefficients_t post_clip = {
        {14.3645897f, -1.37005794f, -12.9339199f},
        {1.0f, -1.37005794f, 0.430668414f}, 2u};
    /* The factory third-order filter has a pole at z = -1, cancelled by a zero at -1: in float the cancellation
     * is inexact and leaves an undamped oscillation at Nyquist. Both factors of (1 + z^-1) are divided out: the
     * same response in exact arithmetic, one order less. */
    static const bass_distortion_coefficients_t reconstruction = {
        {0.129373103f, -0.252782285f, 0.123815700f},
        {1.0f, -1.88592207f, 0.887188494f}, 2u};
    float gain_target, bass_target;
    size_t n;
    if (effect == NULL || !effect->configured || gain > 99u || blend > 99u ||
        volume > 99u || bass > 99u || treble > 99u ||
        (frames != 0u && audio == NULL) || frames > SIZE_MAX / 2u) return false;
    gain_target = gp100_taper_value(gp100_taper_log_a, gain);
    bass_target = gp100_taper_value(gp100_taper_linear, bass);
    effect->blend_target = gp100_taper_value(gp100_taper_linear, blend);
    effect->volume_target = gp100_taper_value(gp100_taper_log_a, volume);
    effect->treble_target = gp100_taper_value(gp100_taper_linear, treble);
    effect->blend = glide(effect->blend, effect->blend_target, 0.005f);
    const float volume_before = effect->volume;
    effect->volume = glide(effect->volume, effect->volume_target, 0.005f);
    if (!enabled) {
        /* Off: Bass and Treble sit at their targets, so switching on does not fade them in. */
        effect->bass = bass_target;
        effect->treble = effect->treble_target;
        return true;
    }
    if (frames == 0u) return true;

    /* Gain latches at the start of the block. Bass glides 0.0008 a sample and Treble 0.0001, and the tone
     * filter is redone only while one of them moves. */
    const bass_distortion_coefficients_t dry_c = input_coefficients(0u, gain_target);
    const bass_distortion_coefficients_t wet_c = input_coefficients(1u, gain_target);
    bass_distortion_coefficients_t tone_c =
        tone_coefficients(effect->bass, effect->treble);
    effect->gain = gain_target;
    gp100_gain_ramp_t volume_ramp = gp100_gain_ramp(volume_before, effect->volume, frames);
    for (n = 0u; n < frames; ++n) {
        const float input = audio[n * 2u];
        audio[n * 2u + 1u] = filter(&effect->input_filter[0], dry_c, input);
        audio[n * 2u] = filter(&effect->input_filter[1], wet_c, input);
    }
    gp100_hard_clip_block(&effect->upsampler[0], &effect->oversample_history[0], 4.0f, audio, frames);
    for (n = 0u; n < frames; ++n)
        audio[n * 2u] = filter(&effect->post_clip_filter, post_clip, audio[n * 2u]);
    gp100_smooth_curve_block(&effect->upsampler[1], &effect->oversample_history[1], curve, audio, frames);
    for (n = 0u; n < frames; ++n) {
        float dry = audio[n * 2u + 1u], wet = audio[n * 2u], output;
        if (effect->bass != bass_target || effect->treble != effect->treble_target) {
            effect->bass = glide(effect->bass, bass_target, BASS_DISTORTION_BASS_STEP);
            effect->treble = glide(effect->treble, effect->treble_target, 0.0001f);
            tone_c = tone_coefficients(effect->bass, effect->treble);
        }
        wet = filter(&effect->reconstruction_filter, reconstruction, wet);
        /* In step with the two clipping stages: early, the clean path combed with the distorted one. */
        dry = gp100_dry_delay(&effect->dry_delay[0], dry, GP100_CLIP_PATH_DELAY);
        dry = gp100_dry_delay(&effect->dry_delay[1], dry, GP100_CLIP_PATH_DELAY);
        output = dry * (1.0f - effect->blend) + wet * effect->blend;
        output = filter(&effect->tone_filter, tone_c, output);
        output *= 1.5f * gp100_gain_ramp_next(&volume_ramp);
        audio[n * 2u] = output;
        audio[n * 2u + 1u] = output;
    }
    return true;
}
