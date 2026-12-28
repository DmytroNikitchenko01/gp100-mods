/* Host tool of clicks.py, which builds and runs it: moves every knob of every effect and switches it on and off while it plays, and measures the step in the sound.
 *
 *   clicks PART PARTS FLASH.bin CAPTURE.a2f FAMILIES [ALGORITHM] [KNOB]     (FAMILIES: "0,1,2"; CAPTURE and FLASH: "-" for none)
 *
 * One line per event: family algorithm set knob event signal from to click size over range
 *   click  largest second difference in the 80 ms after the event, dB over the largest of the steady sound before and after it
 *   size   that second difference itself, dBFS
 *   over   largest sample against the largest steady one before or after, dB (a thump that a second difference does not see)
 *   range  largest minus smallest sample from before to after, dBFS: for silence, where every movement is a noise
 * GP100_CLICKS_WAV=FILE writes the output of the last run as raw stereo float. */
#include "audio/effects/effect_catalog.h"
#include "audio/effects/effect_processor.h"
#include "audio/effects/nam/nam.h"

#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define FRAMES 64u
#define BLOCKS 3000u
#define HOLD 140u               /* blocks from event to event: 0.2 s */
#define START 350u              /* blocks before the first event */
#define WINDOW (55u * FRAMES)   /* the event: 80 ms */

#define CHORD 66150u             /* from chord to chord */

typedef struct { unsigned block; int knob; float value; char kind; float from; } event_t;     /* knob -1: on/off */

static uint8_t *g_flash;
static uint8_t g_capture[16384] __attribute__((aligned(8)));
static size_t g_capture_size;
static float g_in[5][BLOCKS * FRAMES];
static float g_out[2u * BLOCKS * FRAMES];
static const char *const g_signal[] = {"sine100", "sine233", "chord", "silence", "dc"};

static bool read_flash(void *context, uint32_t offset, uint8_t *to, size_t size)
{
    (void)context;
    if (g_flash == NULL || offset + size > 0x800000u) return false;
    memcpy(to, g_flash + offset, size);
    return true;
}

static const uint8_t *read_capture(uint8_t slot, size_t *size)
{
    *size = g_capture_size;
    return slot < 2u && g_capture_size != 0u ? g_capture : NULL;
}

static void make_signals(void)
{
    static const double chord[] = {82.41, 123.47, 164.81, 207.65, 246.94, 329.63};
    for (size_t i = 0; i < BLOCKS * FRAMES; ++i) {
        const double t = (double)i / 44100.0;
        g_in[0][i] = (float)(0.2 * sin(2 * M_PI * 100.3 * t));
        g_in[1][i] = (float)(0.05 * sin(2 * M_PI * 233.08 * t));
        for (int s = 0; s < 6; ++s) {
            const double at = fmod(t, (double)CHORD / 44100.0) - 0.012 * s;
            if (at < 0) continue;
            for (int h = 1; h < 14; ++h) {
                g_in[2][i] += (float)(0.09 / h * sin(M_PI * h * 0.17) * exp(-at * (1.5 + 0.9 * h)) * (1 - exp(-at * 900))
                                      * sin(2 * M_PI * chord[s] * h * (1 + 0.00005 * h * h) * at));
            }
        }
        g_in[4][i] = 0.003f;
    }
}

static bool rule_of(gp100_effect_family_t f, size_t a, size_t k, const float *p, gp100_parameter_rule_t *rule)
{
    return gp100_effect_parameter_rule(f, a, k, p, rule);
}

static void base_set(gp100_effect_family_t f, size_t a, int set, float *p)
{
    for (size_t k = 0; k < gp100_effect_parameter_count(f, a); ++k) {
        gp100_parameter_rule_t rule;
        if (!rule_of(f, a, k, p, &rule)) continue;
        float value = rule.default_value;
        if (rule.maximum - rule.minimum > 5.0f) {
            if (set == 1) value = rintf(rule.minimum + 0.8f * (rule.maximum - rule.minimum));
            if (set == 2) value = rintf(rule.minimum + 0.2f * (rule.maximum - rule.minimum));
        }
        if (f == GP100_EFFECT_PRE_FX && a == GP100_PRE_FX_NAM && k == GP100_NAM_CAPTURE) value = 1.0f;
        if (f == GP100_EFFECT_CABINET && k == GP100_CABINET_SECOND) value = set == 0 ? 0.0f : 9.0f;
        (void)gp100_effect_apply_parameter_change(f, a, k, value, p, NULL);
    }
}

static bool play(gp100_effect_family_t f, size_t a, int set, const float *in, const event_t *events, size_t count, unsigned blocks)
{
    static gp100_effect_processor_t processor;
    gp100_effect_slot_state_t slot;
    const size_t bytes = gp100_effect_processor_state_size_for(f, a);
    void *arena = NULL;
    size_t next = 0;
    bool ok = posix_memalign(&arena, 64, bytes + 64u) == 0;

    memset(arena, 0, bytes);
    memset(&processor, 0, sizeof(processor));
    gp100_effect_processor_reset(&processor);
    gp100_nam_chain_reset();
    memset(&slot, 0, sizeof(slot));
    slot.enabled = slot.algorithm_loaded = true;
    slot.algorithm_index = (uint16_t)a;
    slot.family = f;
    base_set(f, a, set, slot.parameters);
    ok = ok && gp100_effect_processor_set_asset_reader(&processor, read_flash, NULL) &&
         gp100_effect_processor_bind(&processor, f, arena) && gp100_effect_processor_set_tempo_bpm(&processor, 120) &&
         gp100_effect_processor_prepare_slot(&processor, f, &slot);
    for (unsigned b = 0; ok && b < blocks; ++b) {
        float *const out = g_out + 2u * FRAMES * b;
        for (; next < count && events[next].block == b; ++next) {
            if (events[next].knob < 0) slot.enabled = events[next].value != 0.0f;
            else (void)gp100_effect_apply_parameter_change(f, a, (size_t)events[next].knob, events[next].value, slot.parameters, NULL);
        }
        for (size_t i = 0; i < FRAMES; ++i) out[2u * i] = out[2u * i + 1u] = in[FRAMES * b + i];
        const gp100_effect_processor_result_t r = gp100_effect_processor_process(&processor, f, &slot, out, FRAMES);
        ok = r == GP100_EFFECT_PROCESSOR_PROCESSED || r == GP100_EFFECT_PROCESSOR_BYPASSED;
    }
    free(arena);
    return ok;
}

typedef struct { double bend, peak, low, high; } look_t;

static look_t look(size_t from, size_t to)
{
    look_t l = {1e-9, 1e-9, 1e9, -1e9};
    for (size_t i = from; i < to; ++i) {
        for (size_t c = 0; c < 2u; ++c) {
            const double x = g_out[2u * i + c];
            l.bend = fmax(l.bend, fabs(x - 2.0 * g_out[2u * (i - 1u) + c] + g_out[2u * (i - 2u) + c]));
            l.peak = fmax(l.peak, fabs(x));
            l.low = fmin(l.low, x);
            l.high = fmax(l.high, x);
        }
    }
    return l;
}

static double db(double x) { return 20 * log10(fmax(x, 1e-9)); }

static void report(gp100_effect_family_t f, size_t a, int set, const char *name, const event_t *e, int signal, unsigned last_block,
                   unsigned end_block)
{
    const size_t at = (size_t)e->block * FRAMES, stop = (size_t)last_block * FRAMES + WINDOW;
    if (signal == 2) {                     /* the attack of the chord is no click */
        const size_t since = at % CHORD;
        if (since < WINDOW + 6000u || since + (stop - at) + 6000u > CHORD) return;
    }
    const look_t before = look(at - WINDOW, at), here = look(at, stop), after = look(stop, (size_t)end_block * FRAMES);
    double steady = fmax(before.bend, after.bend), peak = fmax(before.peak, after.peak);
    if (e->knob < 0) {                     /* the sound as it came is what the effect fades to */
        const float *const in = g_in[signal];
        for (size_t i = at - WINDOW; i < stop; ++i) {
            steady = fmax(steady, fabs((double)in[i] - 2.0 * in[i - 1u] + in[i - 2u]));
            peak = fmax(peak, fabs(in[i]));
        }
    }
    printf("%d %zu %d %s %c %s %g %g %.1f %.1f %.1f %.1f\n", (int)f, a, set, name, e->kind, g_signal[signal], e->from, e->value,
           db(here.bend / steady), db(here.bend), db(here.peak / peak),
           db(fmax(here.high, fmax(before.high, after.high)) - fmin(here.low, fmin(before.low, after.low))));
}

int main(int argc, char **argv)
{
    if (argc < 6) return 2;
    const int part = atoi(argv[1]), parts = atoi(argv[2]), only = argc > 6 ? atoi(argv[6]) : -1, only_knob = argc > 7 ? atoi(argv[7]) : -9;
    const int only_set = argc > 8 ? atoi(argv[8]) : -1, only_signal = argc > 9 ? atoi(argv[9]) : -1;
    int count = 0;
    FILE *file = fopen(argv[3], "rb");
    if (file) {
        g_flash = malloc(0x800000u);
        if (fread(g_flash, 1, 0x800000u, file) != 0x800000u) return 2;
        fclose(file);
    }
    if ((file = fopen(argv[4], "rb")) != NULL) {
        g_capture_size = fread(g_capture, 1, sizeof(g_capture), file);
        fclose(file);
        gp100_nam_set_user_capture_reader(read_capture);
    }
    make_signals();
    for (const char *list = argv[5]; *list; list += *list == ',') {
        const gp100_effect_family_t f = (gp100_effect_family_t)strtol(list, (char **)&list, 10);
        for (size_t a = 0; a < gp100_effect_algorithm_count(f); ++a) {
            if (f == GP100_EFFECT_CABINET && only < 0 && a != 0u && a != 7u && a != 20u && a != 38u) continue;   /* one code, other numbers */
            if (!gp100_effect_available(f, a) || (only >= 0 && (size_t)only != a) || count++ % parts != part) continue;
            const int knobs = (int)gp100_effect_parameter_count(f, a);
            bool bad = false;
            for (int set = 0; set < 3 && !bad; ++set) for (int knob = -2; knob < knobs && !bad; ++knob) for (int steps = 0; steps < (knob < 0 ? 1 : 2); ++steps) {
                event_t e[96];
                size_t n = 0;
                unsigned block = START;
                gp100_parameter_rule_t rule;
                float p[GP100_PARAMETERS_PER_FAMILY] = {0};
                char name[40] = "on/off";
                if ((only_knob != -9 && only_knob != knob) || (only_set >= 0 && only_set != set) ||
                    (steps && getenv("GP100_CLICKS_JUMPS"))) continue;
                base_set(f, a, set, p);
                if (knob == -1) {
                    for (int i = 0; i < 6; ++i, block += HOLD + 1u) e[n++] = (event_t){block, -1, (float)(i & 1), 's', (float)(1 - (i & 1))};
                } else if (knob == -2) {
                    static const unsigned gaps[] = {1, 1, 1, 1, 1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 3, 3, 3, 3, 5, 5, 5, 5, 9, 9};
                    for (size_t i = 0; i < 24u; ++i) { e[n++] = (event_t){block, -1, (float)(i & 1u), 'f', 1.0f}; block += gaps[i]; }
                    block += HOLD;
                } else {
                    if (!rule_of(f, a, (size_t)knob, p, &rule) || !(rule.maximum > rule.minimum)) continue;
                    if (f == GP100_EFFECT_CABINET && knob == GP100_CABINET_SECOND) continue;   /* waits for the next prepare */
                    snprintf(name, sizeof(name), "%d:%s", knob, gp100_effect_parameter_name(f, a, (size_t)knob));
                    for (char *c = name; *c; ++c) if (*c == ' ') *c = '_';
                    uint8_t storage = 0;
                    (void)gp100_effect_parameter_storage_slot(f, a, (size_t)knob, &storage);
                    float now = p[storage];
                    const float span = rule.maximum - rule.minimum;
                    const float step = span <= 5.0f ? 1.0f : span / roundf(span) > 0 ? 1.0f : 1.0f;
                    if (steps == 0) {
                        const float mid = rintf(rule.minimum + 0.5f * span);
                        const float to[] = {rule.minimum, rule.maximum, rule.minimum, mid, rule.maximum, mid, rule.minimum};
                        for (size_t i = 0; i < 7u; ++i) {
                            if (to[i] == now) continue;
                            e[n++] = (event_t){block, knob, to[i], 'j', now};
                            now = to[i];
                            block += HOLD + (unsigned)(i & 1u);
                        }
                    } else {
                        if (span < 8.0f) continue;
                        for (int i = 0; i < 9; ++i) {
                            const float v = i == 8 ? rule.maximum - step : rintf(rule.minimum + span * (float)i / 8.0f);
                            e[n++] = (event_t){block, knob, v, 0, now};
                            block += HOLD;
                            e[n++] = (event_t){block, knob, v + step, '1', v};
                            now = v + step;
                            block += HOLD + 1u;
                        }
                    }
                }
                for (int signal = 0; signal < 5; ++signal) {
                    if (only_signal >= 0 && only_signal != signal) continue;
                    if (steps && signal > 2) continue;
                    if (!play(f, a, set, g_in[signal], e, n, block)) {
                        printf("%d %zu FAILED\n", (int)f, a);
                        bad = true;
                        break;
                    }
                    if (getenv("GP100_CLICKS_WAV")) {
                        FILE *w = fopen(getenv("GP100_CLICKS_WAV"), "wb");
                        fwrite(g_out, 8u * FRAMES, block, w);
                        fclose(w);
                    }
                    if (knob == -2) report(f, a, set, name, &e[0], signal, e[n - 1u].block, block);
                    else for (size_t i = 0; i < n; ++i) {
                        if (e[i].kind) report(f, a, set, name, &e[i], signal, e[i].block, i + 1u < n ? e[i + 1u].block : block);
                    }
                }
            }
            fflush(stdout);
        }
    }
    return 0;
}
