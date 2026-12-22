/* Host tool: run a WAV file through one OpenGP100 effect algorithm, the same code as on the pedal (built for the PC).
 *
 *   render FAMILY ALGORITHM IN.wav OUT.wav [index=value ...] [@SECONDS index=value ...]
 *
 * Parameters are set by index (the order of opengp100_params.json, the pedal's units); "@2.5 0=7" changes parameter 0 to 7
 * at 2.5 s. Input: 16-bit PCM or 32-bit float WAV, mono or stereo, at 44.1 kHz; the left channel feeds the pedal's mono
 * input path the way the pedal does (both channels carry the guitar). Output: 32-bit float stereo WAV.
 * Prints the slot's state size and the time the effect took per 64-frame block on this PC. */
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define FRAMES 64u
#define MAX_CHANGES 8192

typedef struct { double at; int index; float value; } change_t;

static float *read_wav(const char *path, size_t *frames)
{
    FILE *f = fopen(path, "rb");
    uint8_t h[12];
    uint16_t format = 0, channels = 0, bits = 0;
    uint32_t rate = 0;
    float *out = NULL;

    if (!f || fread(h, 1, 12, f) != 12 || memcmp(h, "RIFF", 4) || memcmp(h + 8, "WAVE", 4)) {
        fprintf(stderr, "%s: not a WAV file\n", path);
        exit(2);
    }
    for (;;) {
        uint8_t c[8];
        uint32_t size;
        if (fread(c, 1, 8, f) != 8) {
            fprintf(stderr, "%s: no data chunk\n", path);
            exit(2);
        }
        size = (uint32_t)c[4] | (uint32_t)c[5] << 8 | (uint32_t)c[6] << 16 | (uint32_t)c[7] << 24;
        if (!memcmp(c, "fmt ", 4)) {
            uint8_t fmt[40] = {0};
            if (size > sizeof(fmt) || fread(fmt, 1, size, f) != size) exit(2);
            format = (uint16_t)(fmt[0] | fmt[1] << 8);
            channels = (uint16_t)(fmt[2] | fmt[3] << 8);
            rate = (uint32_t)fmt[4] | (uint32_t)fmt[5] << 8 | (uint32_t)fmt[6] << 16 | (uint32_t)fmt[7] << 24;
            bits = (uint16_t)(fmt[14] | fmt[15] << 8);
            if (format == 0xFFFE && size >= 26) format = (uint16_t)(fmt[24] | fmt[25] << 8);
        } else if (!memcmp(c, "data", 4)) {
            size_t bytes_per = (size_t)channels * (bits / 8u);
            size_t n = bytes_per ? size / bytes_per : 0, i;
            uint8_t *raw = malloc(size ? size : 1);
            if (rate != 44100u || !(format == 1 && bits == 16) && !(format == 3 && bits == 32) || !channels) {
                fprintf(stderr, "%s: need 44.1 kHz, 16-bit PCM or 32-bit float (got %u Hz, format %u, %u bit)\n",
                        path, rate, format, bits);
                exit(2);
            }
            if (fread(raw, 1, size, f) != size) n = 0;
            out = malloc((n ? n : 1) * sizeof(float));
            for (i = 0; i < n; ++i) {
                const uint8_t *s = raw + i * bytes_per;       /* left (first) channel */
                if (format == 1) {
                    out[i] = (float)(int16_t)(s[0] | s[1] << 8) / 32768.0f;
                } else {
                    memcpy(&out[i], s, 4);
                }
            }
            free(raw);
            *frames = n;
            fclose(f);
            return out;
        } else {
            fseek(f, (long)(size + (size & 1u)), SEEK_CUR);
        }
    }
}

static void put32(FILE *f, uint32_t v) { uint8_t b[4] = {v, v >> 8, v >> 16, v >> 24}; fwrite(b, 1, 4, f); }
static void put16(FILE *f, uint16_t v) { uint8_t b[2] = {v, v >> 8}; fwrite(b, 1, 2, f); }

static void write_wav(const char *path, const float *stereo, size_t frames)
{
    FILE *f = fopen(path, "wb");
    uint32_t data = (uint32_t)(frames * 8u);
    if (!f) {
        perror(path);
        exit(2);
    }
    fwrite("RIFF", 1, 4, f); put32(f, 36u + data); fwrite("WAVEfmt ", 1, 8, f);
    put32(f, 16); put16(f, 3); put16(f, 2); put32(f, 44100); put32(f, 44100u * 8u); put16(f, 8); put16(f, 32);
    fwrite("data", 1, 4, f); put32(f, data);
    fwrite(stereo, sizeof(float), frames * 2u, f);
    fclose(f);
}

static void set_parameter(int family, int algorithm, gp100_effect_slot_state_t *slot, int index, float value)
{
    if (!gp100_effect_apply_parameter_change((gp100_effect_family_t)family, (size_t)algorithm, (size_t)index, value,
                                             slot->parameters, NULL)) {
        fprintf(stderr, "parameter %d = %g refused\n", index, value);
        exit(2);
    }
}

int main(int argc, char **argv)
{
    static gp100_effect_processor_t processor;
    gp100_effect_slot_state_t slot;
    change_t changes[MAX_CHANGES];
    int count = 0, family, algorithm, i;
    double at = 0.0, seconds = 0.0;
    size_t frames, n, k, bytes;
    float *in, *out, block[FRAMES * 2u];
    void *arena;
    gp100_effect_family_t fam;

    if (argc < 5) {
        fprintf(stderr, "usage: render FAMILY ALGORITHM IN.wav OUT.wav [index=value ...] [@SECONDS index=value ...]\n");
        return 2;
    }
    family = atoi(argv[1]);
    algorithm = atoi(argv[2]);
    fam = (gp100_effect_family_t)family;
    if (!gp100_effect_available(fam, (size_t)algorithm)) {
        fprintf(stderr, "no algorithm %d in family %d\n", algorithm, family);
        return 2;
    }
    for (i = 5; i < argc && count < MAX_CHANGES; ++i) {
        if (argv[i][0] == '@') {
            at = atof(argv[i] + 1);
        } else if (strchr(argv[i], '=')) {
            changes[count].at = at;
            changes[count].index = atoi(argv[i]);
            changes[count].value = (float)atof(strchr(argv[i], '=') + 1);
            ++count;
        }
    }
    in = read_wav(argv[3], &frames);
    out = calloc(frames * 2u + 1u, sizeof(float));
    bytes = gp100_effect_processor_state_size_for(fam, (size_t)algorithm);
    arena = calloc(1, bytes);
    gp100_effect_processor_reset(&processor);
    memset(&slot, 0, sizeof(slot));
    slot.enabled = true;
    slot.algorithm_loaded = true;
    slot.algorithm_index = (uint16_t)algorithm;
    slot.family = fam;
    for (k = 0; k < gp100_effect_parameter_count(fam, (size_t)algorithm); ++k) {
        gp100_parameter_rule_t rule;
        if (gp100_effect_parameter_rule(fam, (size_t)algorithm, k, slot.parameters, &rule)) {
            set_parameter(family, algorithm, &slot, (int)k, rule.default_value);
        }
    }
    for (i = 0; i < count; ++i) {
        if (changes[i].at <= 0.0) set_parameter(family, algorithm, &slot, changes[i].index, changes[i].value);
    }
    if (!gp100_effect_processor_bind(&processor, fam, arena) || !gp100_effect_processor_set_tempo_bpm(&processor, 120) ||
        !gp100_effect_processor_prepare_slot(&processor, fam, &slot)) {
        fprintf(stderr, "the processor refused the slot\n");
        return 1;
    }
    for (n = 0; n < frames; n += FRAMES) {
        size_t len = frames - n < FRAMES ? frames - n : FRAMES;
        double t = (double)n / 44100.0;
        struct timespec t0, t1;
        for (i = 0; i < count; ++i) {
            if (changes[i].at > 0.0 && changes[i].at <= t && changes[i].at > t - (double)FRAMES / 44100.0) {
                set_parameter(family, algorithm, &slot, changes[i].index, changes[i].value);
            }
        }
        memset(block, 0, sizeof(block));
        for (k = 0; k < len; ++k) {
            block[2u * k] = block[2u * k + 1u] = in[n + k];
        }
        clock_gettime(CLOCK_MONOTONIC, &t0);
        {
            gp100_effect_processor_result_t r = gp100_effect_processor_process(&processor, fam, &slot, block, FRAMES);
            if (r != GP100_EFFECT_PROCESSOR_PROCESSED) {
                fprintf(stderr, "processing returned %d at %.3f s\n", (int)r, t);
                return 1;
            }
        }
        clock_gettime(CLOCK_MONOTONIC, &t1);
        seconds += (double)(t1.tv_sec - t0.tv_sec) + 1e-9 * (double)(t1.tv_nsec - t0.tv_nsec);
        memcpy(out + 2u * n, block, len * 2u * sizeof(float));
    }
    write_wav(argv[4], out, frames);
    printf("state %zu bytes, %.2f us per 64-frame block on this PC\n", bytes,
           frames ? 1e6 * seconds / (double)((frames + FRAMES - 1) / FRAMES) : 0.0);
    return 0;
}
