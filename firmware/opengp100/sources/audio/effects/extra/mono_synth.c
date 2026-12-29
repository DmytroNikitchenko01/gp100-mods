#include "audio/effects/extra/extra_effect.h"

#include <math.h>

#include "audio/dsp/knob_follow_internal.h"
#include "audio/effects/extra/pitch_track.h"

/* A guitar synthesizer for single notes, after the voices of the EHX Micro Synth: an oscillator (saw or square, with an octave
 * below) plays the note the guitar plays, through a four-stage low-pass that every new note opens and lets fall again. One
 * voice from both sides together, the same on both; the dry signal keeps its sides. Until the pitch is known (5 to 25 ms), and
 * for a chord, the guitar itself goes through the filter, so an attack is never late. The filter is the simplified Moog
 * ladder of Valimaki and Huovilainen (2006). */

enum { WAVE, CUTOFF, RESONANCE, SWEEP, DECAY, SUSTAIN, MIX, LEVEL, KNOBS };

#define STRIDE 16u
#define PITCH_GLIDE 0.0443f    /* per STRIDE: 8 ms */
#define PEAK_ATTACK 0.114f     /* 3 ms */
#define PEAK_RELEASE 0.00452f  /* 80 ms */
#define FAST_RELEASE 0.0356f   /* 10 ms */
#define SLOW_FOLLOW 0.0060f    /* 60 ms */
#define NOTE_REST 165u         /* strides before another note can start: 60 ms */
#define PITCH_HOLD 110u        /* strides the oscillator plays on without a pitch: 40 ms */
#define FLOOR 0.0015f          /* -56 dB: the voice fades out below twice that */

typedef struct mono_synth {
    gp100_pitch_track_t track;
    float phase, sub_phase, speed; /* cycles, cycles per sample */
    float note_speed;              /* of the note that opened the filter last */
    float peak, fast, slow;
    uint32_t since_note, without_pitch;
    float open;                    /* the filter's envelope, 1 .. 0 */
    float opening;                 /* the same without a step at the start */
    float locked;                  /* 1: the oscillator, 0: the guitar */
    float amplitude, gain, feedback, saw, sub, dry, wet; /* on their way */
    float stage[4], stage_in[4], out;
    float cutoff;              /* on its way to the knob */
} mono_synth_t;

typedef struct targets {
    float feedback, saw, sub, dry, wet;
} targets_t;

static targets_t targets_of(const float *knobs)
{
    const int wave = (int)knobs[WAVE];
    const float level = powf(10.0f, knobs[LEVEL] * 0.05f), mix = knobs[MIX] * 0.01f;
    return (targets_t){.feedback = knobs[RESONANCE] * 0.038f, .saw = (wave & 1) == 0 ? 1.0f : 0.0f,
                       .sub = wave >= 2 ? 0.7f : 0.0f, .dry = level * (1.0f - mix), .wet = level * mix};
}

/* What rounds a step of the wave between two samples. */
static float edge(float phase, float speed)
{
    if (phase < speed) {
        const float t = phase / speed;
        return t + t - t * t - 1.0f;
    }
    if (phase > 1.0f - speed) {
        const float t = (phase - 1.0f) / speed;
        return t * t + t + t + 1.0f;
    }
    return 0.0f;
}

static float square(float phase, float speed)
{
    const float half = phase < 0.5f ? phase + 0.5f : phase - 0.5f;
    return (phase < 0.5f ? 1.0f : -1.0f) + edge(phase, speed) - edge(half, speed);
}

static void reset(void *state, const float *knobs)
{
    mono_synth_t *synth = state;
    const targets_t to = targets_of(knobs);
    gp100_pitch_track_reset(&synth->track);
    synth->phase = synth->sub_phase = 0.0f;
    synth->speed = synth->note_speed = 0.0f;
    synth->peak = synth->fast = synth->slow = 0.0f;
    synth->since_note = NOTE_REST;
    synth->without_pitch = PITCH_HOLD;
    synth->open = synth->opening = synth->locked = 0.0f;
    synth->amplitude = synth->gain = synth->out = 0.0f;
    synth->cutoff = knobs[CUTOFF];
    synth->feedback = to.feedback;
    synth->saw = to.saw;
    synth->sub = to.sub;
    synth->dry = to.dry;
    synth->wet = to.wet;
    for (size_t k = 0u; k < 4u; ++k) {
        synth->stage[k] = 0.0f;
        synth->stage_in[k] = 0.0f;
    }
}

static void process(void *state, const float *knobs, float *audio, size_t frame_count, bool on)
{
    mono_synth_t *synth = state;
    const targets_t to = targets_of(knobs);
    const float fall = expf(-(float)STRIDE / (44.1f * knobs[DECAY]));
    const float bend = 1.0f - 0.007f * knobs[SUSTAIN];

    (void)on;
    gp100_pitch_track_process(&synth->track, audio, frame_count);
    const float speed_target = synth->track.period > 0.0f ? 1.0f / synth->track.period : 0.0f;
    /* The loudness of the voice: that of the guitar, held up by Sustain, and silent below the floor. */
    const float above = synth->peak * (1.0f / FLOOR) - 1.0f;
    const float loudness = above <= 0.0f ? 0.0f
        : 0.2f * powf(synth->peak * 5.0f, bend) * (above < 1.0f ? above : 1.0f);
    const float amplitude_slope = (loudness - synth->amplitude) / (float)frame_count;

    for (size_t start = 0u; start < frame_count; start += STRIDE) {
        const size_t frames = frame_count - start < STRIDE ? frame_count - start : STRIDE;
        const float per_frame = 1.0f / (float)frames;
        float peak = 0.0f;

        for (size_t i = start; i < start + frames; ++i) {
            const float level = 0.5f * fabsf(audio[2u * i] + audio[2u * i + 1u]);
            peak = level > peak ? level : peak;
        }
        synth->peak += (peak > synth->peak ? PEAK_ATTACK : PEAK_RELEASE) * (peak - synth->peak);
        synth->fast = peak > synth->fast ? peak : synth->fast + FAST_RELEASE * (peak - synth->fast);
        synth->slow += SLOW_FOLLOW * (synth->fast - synth->slow);

        synth->without_pitch = synth->track.valid ? 0u : synth->without_pitch + (synth->without_pitch < PITCH_HOLD);
        const bool locked = synth->without_pitch < PITCH_HOLD && speed_target > 0.0f;
        synth->since_note += synth->since_note < NOTE_REST;
        const bool struck = synth->fast > 1.6f * synth->slow + 2.0f * FLOOR;
        const bool moved = locked && synth->track.valid && fabsf(speed_target - synth->note_speed) > 0.04f * synth->note_speed;
        if (synth->since_note >= NOTE_REST && (struck || moved)) {
            synth->since_note = 0u;
            synth->open = 1.0f;
        }
        if (moved) {
            synth->note_speed = speed_target;
        }
        if (synth->locked == 0.0f) {
            synth->speed = speed_target; /* the first note does not slide up from the last */
        }
        synth->speed += PITCH_GLIDE * (speed_target - synth->speed);
        synth->locked += locked ? 0.12f : -0.12f;
        synth->locked = synth->locked > 1.0f ? 1.0f : synth->locked < 0.0f ? 0.0f : synth->locked;
        synth->opening += 0.17f * (synth->open - synth->opening); /* 2 ms */
        synth->open *= fall;

        /* The filter: its corner, then the gain of a stage for it. */
        const float octaves = 0.04f * knobs[SWEEP] * synth->opening;
        synth->cutoff = gp100_knob_follow(synth->cutoff, knobs[CUTOFF]);
        float corner = synth->cutoff * exp2f(octaves) * (6.2831853f / 44100.0f);
        corner = corner > 1.7f ? 1.7f : corner; /* 12 kHz */
        const float gain = corner * (0.9892f + corner * (-0.4342f + corner * (0.1381f - corner * 0.0202f)));
        const float gain_slope = (gain - synth->gain) * per_frame;
        const float feedback_slope = 0.2f * (to.feedback - synth->feedback) * per_frame;
        const float dry_slope = 0.2f * (to.dry - synth->dry) * per_frame;
        const float wet_slope = 0.2f * (to.wet - synth->wet) * per_frame;
        synth->saw += 0.2f * (to.saw - synth->saw);
        synth->sub += 0.2f * (to.sub - synth->sub);

        const float speed = synth->speed, sub_speed = 0.5f * synth->speed, lock = synth->locked;
        for (size_t i = start; i < start + frames; ++i) {
            float voice = (1.0f - lock) * 0.5f * (audio[2u * i] + audio[2u * i + 1u]);
            synth->amplitude += amplitude_slope;
            if (lock > 0.0f) {
                float wave = synth->sub * square(synth->sub_phase, sub_speed);
                if (synth->saw > 0.001f) {
                    wave += synth->saw * (2.0f * synth->phase - 1.0f - edge(synth->phase, speed));
                }
                if (synth->saw < 0.999f) {
                    wave += (1.0f - synth->saw) * 0.7f * square(synth->phase, speed);
                }
                voice += lock * synth->amplitude * wave;
                synth->phase += speed;
                synth->phase -= synth->phase >= 1.0f ? 1.0f : 0.0f;
                synth->sub_phase += sub_speed;
                synth->sub_phase -= synth->sub_phase >= 1.0f ? 1.0f : 0.0f;
            }

            synth->gain += gain_slope;
            synth->feedback += feedback_slope;
            synth->dry += dry_slope;
            synth->wet += wet_slope;
            float in = voice * (1.0f + 0.5f * synth->feedback) - synth->feedback * synth->out;
            in /= sqrtf(1.0f + in * in);
            #pragma GCC unroll 4
            for (size_t k = 0u; k < 4u; ++k) {
                const float mixed = 0.7692308f * in + 0.2307692f * synth->stage_in[k];
                synth->stage_in[k] = in;
                synth->stage[k] += synth->gain * (mixed - synth->stage[k]);
                in = synth->stage[k];
            }
            synth->out = in;
            for (size_t side = 0u; side < 2u; ++side) {
                audio[2u * i + side] = synth->dry * audio[2u * i + side] + synth->wet * in;
            }
        }
    }
}

static const char *const waves[] = {"Saw", "Square", "Saw+Sub", "Sqr+Sub"};
static const gp100_extra_parameter_t parameters[KNOBS] = {
    [WAVE] = {"Wave", 0.0f, 3.0f, 2.0f, 0.0f, GP100_EXTRA_LIST, 0u, waves},
    [CUTOFF] = {"Cutoff", 80.0f, 8000.0f, 600.0f, 20.0f, GP100_EXTRA_HZ, 0u, NULL},
    [RESONANCE] = {"Reso", 0.0f, 100.0f, 40.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [SWEEP] = {"Env", 0.0f, 100.0f, 50.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [DECAY] = {"Decay", 50.0f, 2000.0f, 300.0f, 10.0f, GP100_EXTRA_MS, 0u, NULL},
    [SUSTAIN] = {"Sustain", 0.0f, 100.0f, 30.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [MIX] = {"Mix", 0.0f, 100.0f, 80.0f, 0.0f, GP100_EXTRA_NUMBER, 0u, NULL},
    [LEVEL] = {"Level", -12.0f, 12.0f, 0.0f, 0.0f, GP100_EXTRA_DB, 0u, NULL}
};

const gp100_extra_effect_t gp100_extra_mono_synth = {
    .id = UINT32_C(0x4f470237), .name = "Mono Synth", .short_name = "MSynt",
    .shelf = GP100_EXTRA_PITCH, .cost = 10u,
    .parameter_count = KNOBS, .parameters = parameters,
    .state_bytes = sizeof(mono_synth_t),
    .color = GP100_EXTRA_RGB(150, 84, 200),
    .glyph = {0x0000, 0x0421, 0x0C63, 0x14A5, 0x2529, 0x4631, 0x0421, 0x0000, 0x0000},
    .reset = reset, .process = process
};
