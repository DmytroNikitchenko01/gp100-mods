/* Host "audition" library for the effect builder: the pedal's own engine (audio/effects/builder/fx_builder.c, unchanged) plus a small
 * amp-ish pre-stage (high-pass, soft-clip drive, low-pass) so a guitar riff sounds a bit like it does after the pedal's amp.
 * Used by the app through ctypes (gp100mods/fxbuilder/audition.py). Built by `python -m gp100mods.fxbuilder.audition build`.
 * Runs at 44.1 kHz like the pedal. Not part of the firmware. */
#include "audio/effects/builder/fx_builder.h"

#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define FXA_API __declspec(dllexport)
#else
#define FXA_API __attribute__((visibility("default")))
#endif

/* gp100_crc32 lives in the firmware's preset_record.c; the engine only needs the function. */
uint32_t gp100_crc32(const void *data, size_t size)
{
    const uint8_t *b = data;
    uint32_t crc = UINT32_MAX;
    for (size_t i = 0; i < size; ++i) {
        crc ^= b[i];
        for (int k = 0; k < 8; ++k) crc = (crc >> 1) ^ (0xedb88320u & (0u - (crc & 1u)));
    }
    return ~crc;
}

typedef struct fxa {
    gp100_fx_builder_t builder;
    void *memory;
    size_t memory_bytes;
    float controls[GP100_FXB_MAX_CONTROLS];
    int control_count;
    int enabled, started;
    float effect;                                     /* how much of the effect is heard, 0 to 1: it follows `enabled` */
    int amp;
    float amp_mix;                                    /* the same for the amp */
    float drive;
    float hp_x, hp_y, lp_y1, lp_y2;
} fxa_t;

FXA_API int fxa_version(void) { return 1; }
FXA_API size_t fxa_max_blob(void) { return GP100_FXB_MAX_BLOB; }

FXA_API fxa_t *fxa_new(void)
{
    fxa_t *a = calloc(1, sizeof(*a));
    if (a) { a->enabled = 1; a->drive = 0.5f; }
    return a;
}

FXA_API void fxa_free(fxa_t *a)
{
    if (a) { free(a->memory); free(a); }
}

/* Returns the parser status (0 = ok, see gp100_fxb_status_t). controls: the knob values in their own units (NULL = the recipe's defaults).
 * Resets the engine (delay lines, filters), like selecting the effect on the pedal. */
FXA_API int fxa_load(fxa_t *a, const uint8_t *blob, size_t length, const float *controls)
{
    gp100_fxb_recipe_t *recipe = malloc(sizeof(*recipe));
    if (!recipe) return -1;
    gp100_fxb_status_t st = gp100_fxb_parse(blob, length, recipe);
    if (st == GP100_FXB_OK) {
        size_t need = gp100_fxb_recipe_memory(recipe);
        if (need > a->memory_bytes) {
            free(a->memory);
            a->memory = malloc(need);
            a->memory_bytes = a->memory ? need : 0;
            if (!a->memory) { free(recipe); return -1; }
        }
        a->control_count = recipe->control_count;
        for (int i = 0; i < a->control_count; ++i) a->controls[i] = controls ? controls[i] : recipe->control[i].def;
        if (!gp100_fx_builder_reset(&a->builder, recipe, a->controls, a->memory, need)) st = GP100_FXB_ERR_INVALID;
    }
    free(recipe);
    a->hp_x = a->hp_y = a->lp_y1 = a->lp_y2 = 0.0f;
    return (int)st;
}

FXA_API void fxa_set_control(fxa_t *a, int index, float value)
{
    if (index >= 0 && index < GP100_FXB_MAX_CONTROLS) a->controls[index] = value;
}
/* The tempo the synced parameters follow (the pedal uses its Global BPM). */
FXA_API void fxa_set_tempo(fxa_t *a, float bpm) { gp100_fx_builder_set_tempo(&a->builder, bpm); }
FXA_API void fxa_set_enabled(fxa_t *a, int on) { a->enabled = on; }
FXA_API void fxa_set_amp(fxa_t *a, int on, float drive) { a->amp = on; a->drive = drive < 0 ? 0 : drive > 1 ? 1 : drive; }

/* A switch is a short fade: a step in the sound is heard as a click. */
enum { FADE = 256 };

static float towards(float now, int on)
{
    const float next = on ? now + 1.0f / FADE : now - 1.0f / FADE;
    return next < 0.0f ? 0.0f : next > 1.0f ? 1.0f : next;
}

/* mono in -> stereo out (interleaved). */
FXA_API void fxa_process(fxa_t *a, const float *in, float *out, int frames)
{
    const float hp = 0.9875f;                         /* about 90 Hz one-pole high-pass */
    const float lp = 0.42f;                           /* about 4 kHz two one-poles: cab-ish roll-off */
    const float gain = 1.0f + 14.0f * a->drive;
    if (!a->started) {                                /* nothing was heard before: nothing to fade from */
        a->started = 1;
        a->effect = a->enabled ? 1.0f : 0.0f;
        a->amp_mix = a->amp ? 1.0f : 0.0f;
    }
    for (int i = 0; i < frames; ++i) {
        float x = in[i];
        a->amp_mix = towards(a->amp_mix, a->amp);
        if (a->amp_mix > 0.0f) {
            float y = hp * (a->hp_y + x - a->hp_x);
            a->hp_x = x; a->hp_y = y;
            y = tanhf(y * gain) * (0.7f / (1.0f + 0.5f * a->drive));
            a->lp_y1 += lp * (y - a->lp_y1);
            a->lp_y2 += lp * (a->lp_y1 - a->lp_y2);
            x += (a->lp_y2 - x) * a->amp_mix;
        } else a->hp_x = a->hp_y = a->lp_y1 = a->lp_y2 = 0.0f;
        out[2 * i] = out[2 * i + 1] = x;
    }
    while (frames > 0 && a->effect != (a->enabled ? 1.0f : 0.0f)) {
        float dry[2 * FADE];
        const int n = frames < FADE ? frames : FADE;
        memcpy(dry, out, sizeof(float) * 2 * (size_t)n);
        gp100_fx_builder_process(&a->builder, a->controls, out, (size_t)n, true);
        for (int i = 0; i < n; ++i) {
            a->effect = towards(a->effect, a->enabled);
            for (int side = 0; side < 2; ++side) out[2 * i + side] = dry[2 * i + side] + (out[2 * i + side] - dry[2 * i + side]) * a->effect;
        }
        if (a->effect == 0.0f) gp100_fx_builder_restart(&a->builder);           /* no old echo when it comes back, as on the pedal */
        out += 2 * n;
        frames -= n;
    }
    if (frames > 0) gp100_fx_builder_process(&a->builder, a->controls, out, (size_t)frames, a->enabled != 0);
}
