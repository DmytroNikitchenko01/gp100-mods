/* Input Level, the global input gain as a block. */
#include "audio/effects/extra/extra_effects.h"
#include "audio/engine/audio_output.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#define BLOCK 64u
#define CHECK(condition) do { if (!(condition)) { fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #condition); return 1; } } while (0)

extern const gp100_extra_effect_t gp100_extra_input_level;
static const gp100_extra_effect_t *const effect = &gp100_extra_input_level;
static _Alignas(16) unsigned char state[64];

static void tone(float *audio, float level)
{
    for (size_t i = 0u; i < BLOCK; ++i) {
        audio[2u * i] = level * sinf((float)i * 0.4f);
        audio[2u * i + 1u] = -0.5f * audio[2u * i];
    }
}

static int test_zero_changes_nothing(void)
{
    const float knob = 0.0f;
    float audio[2u * BLOCK], before[2u * BLOCK];

    effect->reset(state, &knob);
    tone(audio, 1.7f);                          /* louder than full scale too */
    memcpy(before, audio, sizeof(audio));
    effect->process(state, &knob, audio, BLOCK, true);
    CHECK(memcmp(before, audio, sizeof(audio)) == 0);
    return 0;
}

/* The global one settles only to within 0.01 of its gain. */
static int test_sounds_like_the_global_one(void)
{
    for (int db = -20; db <= 20; db += 5) {
        const float knob = (float)db;
        const float gain = powf(10.0f, knob / 20.0f);
        gp100_audio_input_level_t global;

        gp100_audio_input_level_reset(&global);
        CHECK(gp100_audio_input_level_set_target(&global, (int16_t)db));
        effect->reset(state, &knob);
        for (int block = 0; block < 40; ++block) {
            float ours[2u * BLOCK], theirs[2u * BLOCK], dry[2u * BLOCK];

            tone(dry, 0.3f);
            memcpy(ours, dry, sizeof(dry));
            memcpy(theirs, dry, sizeof(dry));
            effect->process(state, &knob, ours, BLOCK, true);
            CHECK(gp100_audio_input_level_apply(&global, theirs, BLOCK));
            for (size_t i = 0u; i < 2u * BLOCK; ++i) {
                CHECK(fabsf(ours[i] - fmaxf(-1.0f, fminf(1.0f, dry[i] * gain))) < 1e-5f);
                CHECK(fabsf(ours[i]) <= 1.0f);
                CHECK(block < 39 || fabsf(ours[i] - theirs[i]) < 0.004f);
            }
        }
    }
    return 0;
}

static int test_the_knob_does_not_click(void)
{
    static const float turns[] = {0.0f, 20.0f, -20.0f, 0.0f, 0.0f};
    const float level = 0.05f;
    float last = level;

    effect->reset(state, &turns[0]);
    for (size_t t = 0u; t < sizeof(turns) / sizeof(turns[0]); ++t) {
        float audio[2u * BLOCK];

        for (size_t i = 0u; i < 2u * BLOCK; ++i) {
            audio[i] = level;
        }
        effect->process(state, &turns[t], audio, BLOCK, true);
        for (size_t i = 0u; i < BLOCK; ++i) {
            CHECK(fabsf(audio[2u * i] - last) < level * 10.0f / (float)BLOCK);        /* the largest turn, spread over the block */
            last = audio[2u * i];
        }
        CHECK(fabsf(last - level * powf(10.0f, turns[t] / 20.0f)) < 1e-5f);
    }
    return 0;
}

int main(void)
{
    CHECK(effect->state_bytes <= sizeof(state));
    return test_zero_changes_nothing() || test_sounds_like_the_global_one() || test_the_knob_does_not_click();
}
