#include "audio/effects/extra/extra_effect.h"

#include <math.h>
#include <string.h>

#include "audio/effects/extra/tank.h"

/* A reverb that answers your playing, after the Swell machine of the Strymon BigSky (its rise is 0.08 .. 4 s too). Wet: every note
 * fades into the reverb behind it, as if a volume pedal stood before the reverb. Dry: the note itself fades in as well, for bowed
 * chords. Duck: the reverb stands back while you play and comes up in the gaps. How a new note
 * is found is ours. The room hears both sides of the input as one. */

enum { MIX, MODE, RISE, DECAY, TONE, MODULATION, TRAIL, SYNC, KNOBS };
enum { MODE_WET, MODE_DRY, MODE_DUCK };

#define FALL (1.0f / 220.0f) /* 5 ms */

typedef struct swell_verb {
    gp100_tank_onset_t onset;
    float ramp, gain;    /* how far the swell is, 0 .. 1; what it gives */
    bool falling;
    float duck_db, duck;
    float dry, wet, direct; /* direct: how much the swell has to say about the dry signal */
    float damping;
    gp100_tank_t tank;
} swell_verb_t;

static int mode_of(const float *knobs)
{
    return (int)(knobs[MODE] + 0.5f);
}

static void reset(void *state, const float *knobs)
{
    swell_verb_t *swell = state;
    memset(swell, 0, offsetof(swell_verb_t, tank));
    gp100_tank_reset(&swell->tank);
    gp100_tank_onset_reset(&swell->onset);
    swell->duck = 1.0f;
    swell->dry = gp100_tank_dry(knobs[MIX]);
    swell->wet = gp100_tank_wet(knobs[MIX]);
    swell->direct = mode_of(knobs) == MODE_DRY ? 1.0f : 0.0f;
    swell->damping = gp100_tank_pole(knobs[TONE]);
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    swell_verb_t *swell = state;
    const int mode = mode_of(knobs);
    const float share = 1.0f / (float)frame_count;
    const float rise = 1.0f / (knobs[RISE] * 44.1f);
    const float dry = gp100_tank_follow(swell->dry, gp100_tank_dry(knobs[MIX]));
    const float wet = gp100_tank_follow(swell->wet, gp100_tank_wet(knobs[MIX]));
    const float direct = gp100_tank_follow(swell->direct, mode == MODE_DRY ? 1.0f : 0.0f);
    const float dry_slope = (dry - swell->dry) * share, wet_slope = (wet - swell->wet) * share;
    const float direct_slope = (direct - swell->direct) * share;
    float mono[64], out[2][64], duck_goal = 0.0f;

    (void)on;
    swell->damping = gp100_tank_follow(swell->damping, gp100_tank_pole(knobs[TONE]));

    for (size_t i = 0u; i < frame_count; ++i) {
        const float left = audio[2u * i], right = audio[2u * i + 1u];
        if (gp100_tank_onset(&swell->onset, left, right)) {
            swell->falling = true;
        }
        if (mode == MODE_DUCK) {
            swell->ramp = fminf(swell->ramp + FALL, 1.0f); /* open */
            swell->falling = false;
        } else if (swell->falling) {
            swell->ramp -= FALL;
            if (swell->ramp <= 0.0f) {
                swell->ramp = 0.0f;
                swell->falling = false;
            }
        } else {
            swell->ramp = fminf(swell->ramp + rise, 1.0f);
        }
        swell->gain = swell->ramp * swell->ramp * (3.0f - 2.0f * swell->ramp);
        mono[i] = 0.5f * (left + right) * swell->gain;
        swell->dry += dry_slope;
        swell->direct += direct_slope;
        const float through = swell->dry * (1.0f + swell->direct * (swell->gain - 1.0f));
        audio[2u * i] = through * left;
        audio[2u * i + 1u] = through * right;
    }

    if (mode == MODE_DUCK) { /* -15 dB from -27 dBFS on, nothing below -36 */
        duck_goal = 15.0f * fminf(fmaxf((20.0f * log10f(swell->onset.fast + 1e-6f) + 36.0f) * (1.0f / 9.0f), 0.0f), 1.0f);
    }
    swell->duck_db += (duck_goal > swell->duck_db ? 0.0922f : 0.00414f) * (duck_goal - swell->duck_db); /* 15 and 350 ms */
    const float duck = powf(10.0f, swell->duck_db * -0.05f);
    const float duck_slope = (duck - swell->duck) * share;

    gp100_tank_process(&swell->tank, mono, out[0], out[1], frame_count, knobs[DECAY] * 0.001f, swell->damping,
                       knobs[MODULATION] * 0.2f);
    for (size_t i = 0u; i < frame_count; ++i) {
        swell->wet += wet_slope;
        swell->duck += duck_slope;
        audio[2u * i] += swell->wet * swell->duck * out[0][i];
        audio[2u * i + 1u] += swell->wet * swell->duck * out[1][i];
    }
    swell->dry = dry;
    swell->wet = wet;
    swell->direct = direct;
    swell->duck = duck;
}

static const char *const modes[] = {"Wet", "Dry", "Duck"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [MIX] = {"Mix", 0.0f, 100.0f, 45.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MODE] = {"Mode", 0.0f, 2.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, modes},
    [RISE] = {"Rise", 80.0f, 4000.0f, 400.0f, 20.0f, GP100_EXTRA_MS, 1u + SYNC, NULL},
    [DECAY] = {"Decay", 500.0f, 15000.0f, 4000.0f, 100.0f, GP100_EXTRA_MS, 0u, NULL},
    [TONE] = {"Tone", 1000.0f, 12000.0f, 5000.0f, 250.0f, GP100_EXTRA_HZ, 0u, NULL},
    [MODULATION] = {"Mod", 0.0f, 100.0f, 30.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [TRAIL] = {"Trail", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL},
    [SYNC] = {"Sync", 0.0f, 1.0f, 0.0f, 0.0f, GP100_EXTRA_LIST, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_swell_verb = {
    .id = UINT32_C(0x4f470262), .name = "Swell Reverb", .short_name = "SwlVb",
    .shelf = GP100_EXTRA_REVERB, .flags = GP100_EXTRA_HAS_LINES, .cost = 12u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(swell_verb_t),
    .color = GP100_EXTRA_RGB(62, 78, 156),
    /* it opens */
    .glyph = {0x0003, 0x000C, 0x0070, 0x0780, 0x7800, 0x0780, 0x0070, 0x000C, 0x0003},
    .reset = reset, .process = process
};
