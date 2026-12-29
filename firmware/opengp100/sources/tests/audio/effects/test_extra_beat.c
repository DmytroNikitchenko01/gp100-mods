/* process_beat: a user effect that does its own timing gets the length of a beat from extra_run. */
#include "audio/effects/extra/extra_run.h"

#include <stdio.h>
#include <string.h>

#define FRAMES 64u
#define CHECK(condition) do { if (!(condition)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); return 1; } } while (0)

static unsigned beat_calls, plain_calls;
static uint16_t last_beat;
static bool last_on, last_silent;

static void reset(void *state, const float *knobs)
{
    (void)state;
    (void)knobs;
}

static void note(float *audio, size_t frames, bool on)
{
    last_on = on;
    last_silent = true;
    for (size_t i = 0u; i < 2u * frames; ++i) {
        last_silent = last_silent && audio[i] == 0.0f;
        audio[i] += 0.25f;
    }
}

static void with_beat(void *state, const float *knobs, float *audio, size_t frames, bool on, uint16_t beat_ms)
{
    (void)state;
    (void)knobs;
    ++beat_calls;
    last_beat = beat_ms;
    note(audio, frames, on);
}

static void plain(void *state, const float *knobs, float *audio, size_t frames, bool on)
{
    (void)state;
    (void)knobs;
    ++plain_calls;
    note(audio, frames, on);
}

static const gp100_extra_parameter_t trail_knob[] = {{.name = "Trail", .minimum = 0.0f, .maximum = 1.0f}};

static gp100_effect_processor_t processor;
static gp100_delay_processor_state_t memory;

/* One block of 0.5 through the effect. */
static bool run(const gp100_extra_effect_t *effect, bool enabled, float trail, float *audio)
{
    gp100_effect_slot_state_t slot = {.enabled = enabled, .family = GP100_EFFECT_DELAY};

    for (size_t i = 0u; i < 2u * FRAMES; ++i) {
        audio[i] = 0.5f;
    }
    return gp100_extra_run(&processor, GP100_EFFECT_DELAY, &slot, effect, &trail, audio, FRAMES, false, false);
}

int main(void)
{
    gp100_extra_effect_t effect = {
        .name = "Beat", .short_name = "Beat", .flags = 0u, .parameter_count = 1u,
        .parameters = trail_knob, .reset = reset, .process_beat = with_beat,
    };
    float audio[2u * FRAMES];

    gp100_effect_processor_reset(&processor);
    processor.delay = &memory;
    CHECK(gp100_effect_processor_set_tempo_bpm(&processor, 120u));
    CHECK(run(&effect, true, 0.0f, audio));
    CHECK(beat_calls == 1u && last_beat == 500u && last_on && audio[0] == 0.75f);
    CHECK(gp100_effect_processor_set_tempo_bpm(&processor, 250u));
    CHECK(run(&effect, true, 0.0f, audio) && last_beat == 240u);
    CHECK(gp100_effect_processor_set_tempo_bpm(&processor, 40u));
    CHECK(run(&effect, true, 0.0f, audio) && last_beat == 1500u);

    /* Off, the Trail rings on: called with silence as if on, and added to the dry signal. */
    CHECK(gp100_effect_processor_set_tempo_bpm(&processor, 100u));
    beat_calls = 0u;
    CHECK(run(&effect, false, 1.0f, audio));
    CHECK(beat_calls == 1u && last_beat == 600u && last_on && last_silent && audio[0] == 0.75f);

    /* Off without Trail: not called. */
    beat_calls = 0u;
    CHECK(run(&effect, false, 0.0f, audio) && beat_calls == 0u && audio[0] == 0.5f);

    /* ALWAYS_RUNS: called while off, with on = false. */
    effect.flags = GP100_EXTRA_ALWAYS_RUNS;
    CHECK(run(&effect, false, 0.0f, audio));
    CHECK(beat_calls == 1u && last_beat == 600u && !last_on && !last_silent);

    /* An effect with only `process` is called as before. */
    effect.flags = 0u;
    effect.process = plain;
    effect.process_beat = NULL;
    beat_calls = 0u;
    CHECK(run(&effect, true, 0.0f, audio));
    CHECK(plain_calls == 1u && beat_calls == 0u && audio[0] == 0.75f);
    return 0;
}
