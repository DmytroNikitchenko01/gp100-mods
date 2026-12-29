#include "penesas.h"

#include <math.h>
#include <string.h>

/* The drive after the Klon Centaur's circuit (public schematic, ideal op-amps). Three signals meet in its summing stage:
 * the clipped one, a clean one whose level falls as Gain rises (the second half of the Gain pot), and clean lows below
 * 500 Hz at every Gain. The factory switched instead: only the clean path below Gain 16, 20 dB too quiet, only the
 * clipper from 50 up. tests/audio/effects/drive/test_penesas.c compares the response with the circuit's. */

#define SAMPLE_RATE 44100.0
#define PENESAS_MAX_NODES 6u

typedef struct penesas_part {
    int8_t from, to; /* -1: ground; 0..5: a node; INPUT_A, INPUT_B: a driven node */
    float value;     /* ohms, or farads for a capacitor */
} penesas_part_t;

enum { GROUND = -1, INPUT_A = 10, INPUT_B = 11 };

typedef struct penesas_circuit {
    const penesas_part_t *resistors;
    const penesas_part_t *capacitors;
    unsigned resistor_count, capacitor_count, node_count;
} penesas_circuit_t;

static void add_conductance(double matrix[PENESAS_MAX_NODES][PENESAS_MAX_NODES],
                            double inputs[PENESAS_MAX_NODES][2],
                            const penesas_part_t *part, double g)
{
    const int ends[2] = {part->from, part->to};
    unsigned i;
    for (i = 0u; i < 2u; ++i) {
        const int here = ends[i], there = ends[1u - i];
        if (here < 0 || here >= INPUT_A) continue;
        matrix[here][here] += g;
        if (there >= INPUT_A) inputs[here][there - INPUT_A] += g;
        else if (there >= 0) matrix[here][there] -= g;
    }
}

/* Gauss-Jordan without pivoting: a nodal conductance matrix is diagonally dominant. */
static void invert(double a[PENESAS_MAX_NODES][PENESAS_MAX_NODES], unsigned n)
{
    unsigned i, j, k;
    for (k = 0u; k < n; ++k) {
        const double pivot = 1.0 / a[k][k];
        a[k][k] = 1.0;
        for (j = 0u; j < n; ++j) a[k][j] *= pivot;
        for (i = 0u; i < n; ++i) {
            const double factor = a[i][k];
            if (i == k) continue;
            a[i][k] = 0.0;
            for (j = 0u; j < n; ++j) a[i][j] -= factor * a[k][j];
        }
    }
}

/* Trapezoidal rule. A capacitor is a conductance g = 2 C fs and a source s; its state is s' = 2 g v - s, scaled by 1/g here
 * (so a state is a voltage). outputs[k][n] weighs node n in output k. */
static __attribute__((noinline)) void prepare_network(gp100_penesas_network_t *network, const penesas_circuit_t *circuit,
                            const double outputs[2][PENESAS_MAX_NODES])
{
    double matrix[PENESAS_MAX_NODES][PENESAS_MAX_NODES] = {{0.0}};
    double inputs[PENESAS_MAX_NODES][2] = {{0.0}};
    double from_state[PENESAS_MAX_NODES][GP100_PENESAS_MAX_CAPS];
    double from_input[PENESAS_MAX_NODES][2];
    const unsigned nodes = circuit->node_count, caps = circuit->capacitor_count;
    unsigned i, j, k;

    for (i = 0u; i < circuit->resistor_count; ++i)
        add_conductance(matrix, inputs, &circuit->resistors[i], 1.0 / (double)circuit->resistors[i].value);
    for (i = 0u; i < caps; ++i)
        add_conductance(matrix, inputs, &circuit->capacitors[i],
                        2.0 * SAMPLE_RATE * (double)circuit->capacitors[i].value);
    invert(matrix, nodes);
    for (i = 0u; i < nodes; ++i) {
        for (k = 0u; k < caps; ++k) {
            const penesas_part_t *cap = &circuit->capacitors[k];
            const double g = 2.0 * SAMPLE_RATE * (double)cap->value;
            from_state[i][k] = (cap->from >= 0 && cap->from < INPUT_A ? matrix[i][cap->from] * g : 0.0) -
                               (cap->to >= 0 && cap->to < INPUT_A ? matrix[i][cap->to] * g : 0.0);
        }
        for (k = 0u; k < 2u; ++k) {
            from_input[i][k] = 0.0;
            for (j = 0u; j < nodes; ++j) from_input[i][k] += matrix[i][j] * inputs[j][k];
        }
    }
    memset(network, 0, sizeof(*network));
    for (i = 0u; i < caps; ++i) {
        const int from = circuit->capacitors[i].from, to = circuit->capacitors[i].to;
        for (k = 0u; k < caps; ++k) {
            double voltage = 0.0;
            if (from >= 0 && from < INPUT_A) voltage += from_state[from][k];
            if (to >= 0 && to < INPUT_A) voltage -= from_state[to][k];
            network->state_from_state[i][k] = (float)(2.0 * voltage - (i == k ? 1.0 : 0.0));
        }
        for (k = 0u; k < 2u; ++k) {
            double voltage = 0.0;
            if (from >= INPUT_A) voltage += from - INPUT_A == (int)k ? 1.0 : 0.0;
            else if (from >= 0) voltage += from_input[from][k];
            if (to >= INPUT_A) voltage -= to - INPUT_A == (int)k ? 1.0 : 0.0;
            else if (to >= 0) voltage -= from_input[to][k];
            network->state_from_input[i][k] = (float)(2.0 * voltage);
        }
    }
    for (j = 0u; j < 2u; ++j) {
        for (i = 0u; i < nodes; ++i) {
            for (k = 0u; k < caps; ++k)
                network->output_from_state[j][k] += (float)(outputs[j][i] * from_state[i][k]);
            for (k = 0u; k < 2u; ++k)
                network->output_from_input[j][k] += (float)(outputs[j][i] * from_input[i][k]);
        }
    }
}

static float pot(float resistance)
{
    return fmaxf(resistance, 1.0f);
}

/* Everything the Gain pot changes: both of its halves and the gain stage. */
static __attribute__((noinline)) void update_gain(gp100_penesas_t *effect)
{
    const float up = pot(100000.0f * effect->gain);
    const float down = pot(100000.0f * (1.0f - effect->gain));
    /* C3 100n into R6 10k || C5 68n and the first half of the pot; R7 1.5k, C16 1u: the clean lows.
     * Nodes: 0 after C3, 1 the gain stage's input, 2 on C16. */
    const penesas_part_t input_resistors[] = {
        {0, 1, 10000.0f}, {1, GROUND, up}, {0, 2, 1500.0f}, {2, GROUND, 15000.0f}};
    static const penesas_part_t input_capacitors[] = {
        {0, INPUT_A, 100.0e-9f}, {1, 0, 68.0e-9f}, {2, GROUND, 1.0e-6f}};
    const penesas_circuit_t input_circuit = {input_resistors, input_capacitors, 4u, 3u, 3u};
    static const double input_outputs[2][PENESAS_MAX_NODES] = {{0.0, 1.0}, {0.0, 0.0, 1.0}};
    /* The clean path through the second half of the pot (R5, R8, C4, C6, R9) and the clipped one (C10, R16, C11, R15), into
     * the summing stage's virtual ground. Nodes: 0 before the pot, 1 on C6, 2 the wiper, 3 after C10, 4 on C11, 5 on C12.
     * INPUT_A is the guitar, INPUT_B the diodes. */
    const penesas_part_t mix_resistors[] = {
        {INPUT_A, 0, 5100.0f}, {0, GROUND, 1500.0f}, {1, GROUND, 1000.0f}, {0, 2, up}, {2, GROUND, down},
        {4, 2, 22000.0f}, {GROUND, 2, 27000.0f}, {5, 2, 12000.0f}, {GROUND, 3, 47000.0f}};
    static const penesas_part_t mix_capacitors[] = {
        {0, INPUT_A, 68.0e-9f}, {0, 1, 390.0e-9f}, {3, INPUT_B, 1.0e-6f}, {3, 4, 2.2e-9f}, {5, GROUND, 27.0e-9f}};
    const penesas_circuit_t mix_circuit = {mix_resistors, mix_capacitors, 9u, 5u, 6u};
    /* The current into the virtual ground times 392k; what flows through C12 comes through its 12k. */
    static const double mix_outputs[2][PENESAS_MAX_NODES] = {
        {0.0, 0.0, 392.0 / 27.0 + 392.0 / 12.0, 392.0 / 47.0, 0.0, -392.0 / 12.0}};

    prepare_network(&effect->input_network, &input_circuit, input_outputs);
    prepare_network(&effect->mix_network, &mix_circuit, mix_outputs);
    effect->stage_conductance = 1.0f / (2000.0f + down + 1.0f / (1.0f / 15000.0f + 88200.0f * 82.0e-9f));
}

/* Treble: C14 3.9n from the 10k pot into the inverting tone stage. */
static void update_tone(gp100_penesas_t *effect)
{
    const float in = 1.0f / (1800.0f + 10000.0f * (1.0f - effect->tone));
    const float back = 1.0f / (4700.0f + 10000.0f * effect->tone);
    const float leak = 1.0e-5f * (in + back);
    const float cap = 2.0f * (float)SAMPLE_RATE * 3.9e-9f;
    const float scale = 1.0f / (leak + cap * (1.0e-5f + back));
    effect->tone_b0 = (leak + cap * (1.0e-5f + in)) * scale;
    effect->tone_b1 = (leak - cap * (1.0e-5f + in)) * scale;
    effect->tone_a1 = (leak - cap * (1.0e-5f + back)) * scale;
}

/* Factory sqrt taper: two leading zeros, 251 active intervals. */
static float control_curve(uint8_t raw)
{
    const unsigned index = (unsigned)((float)raw * 2.55f);
    if (index <= 2u) return 0.0f;
    if (index >= 253u) return 1.0f;
    return sqrtf((float)(index - 2u) / 251.0f);
}

/* Gain follows the factory's taper from 50 up and a straight line below: the factory's crossfade to the clean path, which
 * made the lower half gentler, is gone, and this way 30 and 40 keep the gain they had. */
static float gain_curve(uint8_t raw)
{
    return raw < 50u ? (float)raw * (0.7057f / 50.0f) : control_curve(raw);
}

static float tone_curve(uint8_t raw)
{
    return control_curve(raw) * 0.99f + 0.01f;
}

/* One sample through a network: outputs from the old states, then the new states. */
static inline float run_network(const gp100_penesas_network_t *network, float *state, unsigned caps,
                                float a, float b, float *second)
{
    float next[GP100_PENESAS_MAX_CAPS];
    float output = network->output_from_input[0][0] * a + network->output_from_input[0][1] * b;
    unsigned i, k;
    if (second != NULL) {
        float other = network->output_from_input[1][0] * a + network->output_from_input[1][1] * b;
        for (k = 0u; k < caps; ++k) other += network->output_from_state[1][k] * state[k];
        *second = other;
    }
    #pragma GCC unroll 5
    for (k = 0u; k < caps; ++k) output += network->output_from_state[0][k] * state[k];
    #pragma GCC unroll 5
    for (i = 0u; i < caps; ++i) {
        float sum = network->state_from_input[i][0] * a + network->state_from_input[i][1] * b;
        #pragma GCC unroll 5
        for (k = 0u; k < caps; ++k) sum += network->state_from_state[i][k] * state[k];
        next[i] = sum;
    }
    #pragma GCC unroll 5
    for (i = 0u; i < caps; ++i) state[i] = next[i];
    return output;
}

/* The germanium pair behind 1k: 0.2 V at 0.3 V, 0.35 V at 1.3 V, 0.41 V at the op-amp's rails. */
static float clip_stage(gp100_penesas_t *effect, float input)
{
    float points[5], shaped[4], railed[4];
    size_t i;
    gp100_upsample_four(&effect->upsampler, input, points);
    gp100_exp_clip_four(&effect->upsampler, points, 1.0f / 0.33f, 0.33f, 1.0f / 0.33f, 0.33f, shaped);
    gp100_hard_clip_four(points, 4.5f, railed);
    for (i = 0u; i < 4u; ++i) shaped[i] += 0.018f * railed[i];
    return gp100_decimate_four_ring(&effect->oversample_history, shaped);
}

/* Volts at digital full scale, and the pedal's output back to it: set so that Gain 50 clips and sounds as loud as before. */
#define PENESAS_INPUT_VOLTS 1.6f
#define PENESAS_OUTPUT_SCALE 0.31f

static inline __attribute__((always_inline)) float process_sample(gp100_penesas_t *effect, float input)
{
    /* The gain stage: 1 + (R12 422k || C8 390p) / (R10 2k + pot + R11 15k || C7 82n). */
    static const float low_cap = 88200.0f * 82.0e-9f;
    static const float low_resistance = 1.0f / (1.0f / 15000.0f + 88200.0f * 82.0e-9f);
    static const float stage_b = 422000.0f / (1.0f + 88200.0f * 422000.0f * 390.0e-12f);
    static const float stage_a =
        (88200.0f * 422000.0f * 390.0e-12f - 1.0f) / (1.0f + 88200.0f * 422000.0f * 390.0e-12f);
    /* R20 392k || C13 820p around the summing stage. */
    static const float sum_b = 1.0f / (1.0f + 88200.0f * 392000.0f * 820.0e-12f);
    static const float sum_a = (88200.0f * 392000.0f * 820.0e-12f - 1.0f) / (1.0f + 88200.0f * 392000.0f * 820.0e-12f);
    const float volts = input * PENESAS_INPUT_VOLTS;
    float lows, driven, output, sum, current;

    driven = run_network(&effect->input_network, effect->input_state, 3u, volts, 0.0f, &lows);
    current = (driven - effect->low_source * low_resistance) * effect->stage_conductance;
    effect->low_source = 2.0f * low_cap * low_resistance * (current + effect->low_source) - effect->low_source;
    effect->stage_y = stage_b * (current + effect->stage_x) + stage_a * effect->stage_y;
    effect->stage_x = current;
    output = driven + effect->stage_y;
    output = clip_stage(effect, output);
    /* The clean paths wait for the clipped one, or the sum combs. */
    output = run_network(&effect->mix_network, effect->mix_state, 5u,
                         gp100_dry_delay(&effect->clean_delay, volts, GP100_CLIP_PATH_DELAY), output, NULL) +
             gp100_dry_delay(&effect->low_delay, lows, GP100_CLIP_PATH_DELAY) * (392.0f / 15.0f);
    sum = sum_b * (output + effect->sum_x) + sum_a * effect->sum_y;
    effect->sum_x = output;
    effect->sum_y = sum;
    output = effect->tone_b0 * sum + effect->tone_b1 * effect->tone_x - effect->tone_a1 * effect->tone_y;
    effect->tone_x = sum;
    effect->tone_y = output;
    return output * PENESAS_OUTPUT_SCALE;
}

static float move_toward(float current, float target, float step)
{
    if (current < target) return fminf(current + step, target);
    if (current > target) return fmaxf(current - step, target);
    return target;
}

static bool parameters_valid(uint8_t gain, uint8_t tone, uint8_t volume)
{
    return gain <= 99u && tone <= 99u && volume <= 99u;
}

/* `now` = the way from one network to the next, `part` of it done. */
static void blend_network(gp100_penesas_network_t *now, const gp100_penesas_network_t *from,
                          const gp100_penesas_network_t *to, float part)
{
    const size_t count = sizeof(*now) / sizeof(float);
    float *out = (float *)now; /* nothing but floats in it */
    const float *a = (const float *)from, *b = (const float *)to;

    for (size_t i = 0u; i < count; ++i) out[i] = a[i] + part * (b[i] - a[i]);
}

/* A block in which Gain or Tone moves: in steps of 8 samples, for a step a block buzzes at 690 Hz. The networks cost too much to
 * be worked out that often, so they are blended from the last ones to the new ones. */
static __attribute__((noinline)) void process_moving(gp100_penesas_t *effect, float next_gain, float next_tone,
                                                     float *audio, size_t frame_count)
{
    const gp100_penesas_network_t input_from = effect->input_network, mix_from = effect->mix_network;
    const float conductance_from = effect->stage_conductance, tone_from = effect->tone;
    const bool gain_moves = next_gain != effect->gain;

    if (gain_moves) {
        effect->gain = next_gain;
        update_gain(effect);
    }
    const gp100_penesas_network_t input_to = effect->input_network, mix_to = effect->mix_network;
    const float conductance_to = effect->stage_conductance;

    for (size_t start = 0u; start < frame_count; start += 8u) {
        const size_t end = frame_count - start > 8u ? start + 8u : frame_count;
        const float part = (float)end / (float)frame_count;

        if (gain_moves) {
            blend_network(&effect->input_network, &input_from, &input_to, part);
            blend_network(&effect->mix_network, &mix_from, &mix_to, part);
            effect->stage_conductance = conductance_from + part * (conductance_to - conductance_from);
        }
        effect->tone = tone_from + part * (next_tone - tone_from);
        update_tone(effect);
        for (size_t frame = start; frame < end; ++frame) {
            effect->output_level = move_toward(effect->output_level, effect->output_level_target, 0.0008f);
            const float output = process_sample(effect, audio[frame * 2u]) * effect->output_level;
            audio[frame * 2u] = output;
            audio[frame * 2u + 1u] = output;
        }
    }
    effect->input_network = input_to;
    effect->mix_network = mix_to;
    effect->stage_conductance = conductance_to;
    effect->tone = next_tone;
    update_tone(effect);
}

bool gp100_penesas_reset(gp100_penesas_t *effect,
                              uint8_t gain,
                              uint8_t tone,
                              uint8_t volume)
{
    if (effect == NULL || !parameters_valid(gain, tone, volume)) {
        return false;
    }
    memset(effect, 0, sizeof(*effect));
    effect->gain = effect->gain_target = gain_curve(gain);
    effect->tone = effect->tone_target = tone_curve(tone);
    effect->output_level = effect->output_level_target = (float)volume * 0.01f;
    update_gain(effect);
    update_tone(effect);
    effect->configured = true;
    return true;
}

bool gp100_penesas_process(gp100_penesas_t *effect,
                                uint8_t gain,
                                uint8_t tone,
                                uint8_t volume,
                                float *interleaved_stereo,
                                size_t frame_count,
                                bool enabled)
{
    float next_gain, next_tone;
    size_t frame;

    if (effect == NULL || !effect->configured ||
        !parameters_valid(gain, tone, volume) ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        frame_count > SIZE_MAX / 2u) {
        return false;
    }
    effect->gain_target = gain_curve(gain);
    effect->tone_target = tone_curve(tone);
    effect->output_level_target = (float)volume * 0.01f;
    /* Gain and Tone move once a block, a full turn in 58 ms (Gain) and 29 ms; off: straight to their targets. */
    next_gain = enabled ? move_toward(effect->gain, effect->gain_target, 0.025f) : effect->gain_target;
    next_tone = enabled ? move_toward(effect->tone, effect->tone_target, 0.05f) : effect->tone_target;
    if (enabled && frame_count != 0u && (next_gain != effect->gain || next_tone != effect->tone)) {
        process_moving(effect, next_gain, next_tone, interleaved_stereo, frame_count);
        return true;
    }
    if (next_gain != effect->gain) {
        effect->gain = next_gain;
        update_gain(effect);
    }
    if (next_tone != effect->tone) {
        effect->tone = next_tone;
        update_tone(effect);
    }
    if (!enabled) {
        effect->output_level = effect->output_level_target;
        return true;
    }
    for (frame = 0u; frame < frame_count; ++frame) {
        float output;
        /* VOL: a full turn in 28 ms. */
        effect->output_level = move_toward(effect->output_level, effect->output_level_target, 0.0008f);
        output = process_sample(effect, interleaved_stereo[frame * 2u]) *
                 effect->output_level;
        interleaved_stereo[frame * 2u] = output;
        interleaved_stereo[frame * 2u + 1u] = output;
    }
    return true;
}
