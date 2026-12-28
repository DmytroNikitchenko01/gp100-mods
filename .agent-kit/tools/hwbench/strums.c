/* What the tuner's code (view All strings, standard tuning) says to a strum: `strums SOUND.f32` prints the cents of six strings. Built by strums.py.
 * A step only every fourth block: the pace of the pedal's main loop. */
#include "tuner/strum_pitch.h"

#include <stdio.h>

static const float strings[6] = {82.4069f, 110.0f, 146.8324f, 195.9977f, 246.9417f, 329.6276f};
static float sound[400000];
static gp100_tuner_pitch_t pitch;
static gp100_strum_t strum;

int main(int count, char **words)
{
    FILE *file = count > 1 ? fopen(words[1], "rb") : NULL;
    const size_t frames = file != NULL ? fread(sound, sizeof(float), 400000u, file) : 0u;
    gp100_strum_result_t result = {0};

    gp100_tuner_pitch_reset(&pitch);
    gp100_strum_reset(&strum);
    for (size_t i = 0u; i + 64u <= frames; i += 64u) {
        float hz = 0.0f;
        bool attack = false;

        gp100_tuner_pitch_feed(&pitch, &sound[i], 64u, 1u);
        (void)gp100_tuner_pitch_read(&pitch, &hz, &attack);
        gp100_strum_take(&strum, &pitch, attack);
        if (i / 64u % 4u == 0u && gp100_strum_step(&strum, strings, 6u, &result)) {
            for (int s = 0; s < 6; ++s) {
                printf("%f ", (double)result.cents[s]);
            }
            return 0;
        }
    }
    return 1;
}
