#include "cabinet_shape.h"
#include "cabinet.h"

#include <math.h>
#include <string.h>

#define RATE 44100.0f
#define PI 3.14159265358979f

enum { LOW_CUT, HIGH_CUT, CONE_SHELF, CONE_BELL, CLOSE_BASS };

/* Knobs move an eighth of the rest per block, at least this much: a full turn takes 50 ms. */
#define GLIDE 0.125f
#define GLIDE_STEP 0.5f

static float follow(float now, float target)
{
    const float step = (target - now) * GLIDE;
    if (fabsf(target - now) <= GLIDE_STEP) {
        return target;
    }
    return now + (fabsf(step) > GLIDE_STEP ? step : target > now ? GLIDE_STEP : -GLIDE_STEP);
}

float gp100_cabinet_low_cut_hz(float knob)
{
    return knob > 0.0f ? 20.0f * powf(25.0f, knob * (1.0f / 99.0f)) : 0.0f;
}

float gp100_cabinet_high_cut_hz(float knob)
{
    return knob > 0.0f ? 20000.0f * powf(0.05f, knob * (1.0f / 99.0f)) : 0.0f;
}

unsigned gp100_cabinet_second_choice(float knob)
{
    const float rounded = knob + 0.5f;
    return rounded >= 1.0f && rounded < (float)GP100_CABINET_COUNT + 1.0f ? (unsigned)rounded : 0u;
}

/* g = tan(pi f / rate), damping = 1 / Q */
static void set_filter(gp100_cabinet_filter_t *filter, float g, float damping, float m0, float m1, float m2)
{
    filter->now[0] = 1.0f / (1.0f + g * (g + damping));
    filter->now[1] = g * filter->now[0];
    filter->now[2] = g * filter->now[1];
    filter->now[3] = m0;
    filter->now[4] = m1;
    filter->now[5] = m2;
}

/* 12 dB per octave, Butterworth */
static void set_cut(gp100_cabinet_filter_t *filter, float knob, bool high)
{
    const float damping = 1.41421356f;
    const float hz = high ? gp100_cabinet_high_cut_hz(knob) : gp100_cabinet_low_cut_hz(knob);
    const float g = tanf(PI / RATE * hz);
    if (high) {
        set_filter(filter, g, damping, 0.0f, 0.0f, 1.0f);
    } else {
        set_filter(filter, g, damping, 1.0f, -damping, -1.0f);
    }
}

/* From the middle of the cone to its edge a close microphone loses treble from about 2 kHz up, most around 4 kHz. This is that
 * difference as an equalizer, not a recording from another place. */
static void set_cone(gp100_cabinet_shape_t *shape, float knob)
{
    const float shelf = powf(10.0f, knob * (6.0f / 50.0f / 40.0f));     /* +-6 dB from 2.5 kHz up */
    const float bell = powf(10.0f, knob * (3.0f / 50.0f / 40.0f));      /* and 3 more at 4 kHz */
    const float damping = 1.41421356f;
    const float width = 1.0f / (0.9f * bell);

    set_filter(&shape->filters[CONE_SHELF], tanf(PI / RATE * 2500.0f) * sqrtf(shelf), damping, shelf * shelf,
               damping * (1.0f - shelf) * shelf, 1.0f - shelf * shelf);
    set_filter(&shape->filters[CONE_BELL], tanf(PI / RATE * 4000.0f), width, 1.0f, width * (bell * bell - 1.0f), 0.0f);
}

/* A close directional microphone lifts the bass (proximity effect): with the distance that goes, up to 9 dB below 200 Hz. */
static void set_distance(gp100_cabinet_shape_t *shape, float knob)
{
    const float shelf = powf(10.0f, knob * (-9.0f / 99.0f / 40.0f));
    const float damping = 1.8f;

    set_filter(&shape->filters[CLOSE_BASS], tanf(PI / RATE * 200.0f) / sqrtf(shelf), damping, 1.0f,
               damping * (shelf - 1.0f), shelf * shelf - 1.0f);
}

static void run_filter(gp100_cabinet_filter_t *filter, float *mono)
{
    const float a1 = filter->now[0], a2 = filter->now[1], a3 = filter->now[2];
    const float m0 = filter->now[3], m1 = filter->now[4], m2 = filter->now[5];
    float band = filter->band;
    float low = filter->low;

    for (size_t i = 0u; i < GP100_CABINET_FRAMES; ++i) {
        const float in = mono[i];
        const float rest = in - low;
        const float v1 = a1 * band + a2 * rest;
        const float v2 = low + a2 * band + a3 * rest;
        band = 2.0f * v1 - band;
        low = 2.0f * v2 - low;
        mono[i] = m0 * in + m1 * v1 + m2 * v2;
    }
    filter->band = band;
    filter->low = low;
}

static void run_moving_filter(gp100_cabinet_filter_t *filter, float *mono)
{
    float at[6], step[6];
    float band = filter->band;
    float low = filter->low;

    for (size_t n = 0u; n < 6u; ++n) {
        at[n] = filter->last[n];
        step[n] = (filter->now[n] - filter->last[n]) * (1.0f / (float)GP100_CABINET_FRAMES);
        filter->last[n] = filter->now[n];
    }
    for (size_t i = 0u; i < GP100_CABINET_FRAMES; ++i) {
        for (size_t n = 0u; n < 6u; ++n) {
            at[n] += step[n];
        }
        const float in = mono[i];
        const float rest = in - low;
        const float v1 = at[0] * band + at[1] * rest;
        const float v2 = low + at[1] * band + at[2] * rest;
        band = 2.0f * v1 - band;
        low = 2.0f * v2 - low;
        mono[i] = at[3] * in + at[4] * v1 + at[5] * v2;
    }
    filter->band = band;
    filter->low = low;
}

/* A filter that is not there, for the way into it and out of it */
static void set_through(float *numbers)
{
    numbers[3] = 1.0f;
    numbers[4] = numbers[5] = 0.0f;
}

bool gp100_cabinet_shape_needed(const gp100_cabinet_shape_t *shape, const float *knobs)
{
    return shape->filters_on != 0u || shape->room_on || shape->room_dirty != 0u || shape->choice != 0u ||
           knobs[GP100_CABINET_LOW_CUT] != 0.0f || knobs[GP100_CABINET_HIGH_CUT] != 0.0f ||
           knobs[GP100_CABINET_MIC] != 0.0f || knobs[GP100_CABINET_DISTANCE] != 0.0f || knobs[GP100_CABINET_ROOM] != 0.0f;
}

void gp100_cabinet_shape_input(gp100_cabinet_shape_t *shape, const float *knobs, float *mono)
{
    static const uint8_t knob_of[] = {GP100_CABINET_LOW_CUT, GP100_CABINET_HIGH_CUT, GP100_CABINET_MIC, GP100_CABINET_DISTANCE};
    static const uint8_t filters_of[] = {1u << LOW_CUT, 1u << HIGH_CUT, 1u << CONE_SHELF | 1u << CONE_BELL, 1u << CLOSE_BASS};

    for (size_t k = 0u; k < sizeof(knob_of); ++k) {
        const float target = knobs[knob_of[k]];
        float *now = &shape->now[knob_of[k]];
        const bool on = (shape->filters_on & filters_of[k]) != 0u;

        if (*now == target && on == (target != 0.0f)) {
            continue;
        }
        const bool leaving = *now == 0.0f && target == 0.0f;
        *now = shape->settled ? follow(*now, target) : target;
        if (!leaving && *now != 0.0f) {
            switch (knob_of[k]) {
            case GP100_CABINET_LOW_CUT: set_cut(&shape->filters[LOW_CUT], *now, false); break;
            case GP100_CABINET_HIGH_CUT: set_cut(&shape->filters[HIGH_CUT], *now, true); break;
            case GP100_CABINET_MIC: set_cone(shape, *now); break;
            default: set_distance(shape, *now); break;
            }
        }
        for (size_t f = 0u; f < GP100_CABINET_FILTERS; ++f) {
            gp100_cabinet_filter_t *filter = &shape->filters[f];
            if ((filters_of[k] >> f & 1u) == 0u) {
                continue;
            }
            if (leaving) {
                filter->band = filter->low = 0.0f;      /* faded out in the last block: next time it starts from rest */
                continue;
            }
            if (*now == 0.0f) {
                set_through(filter->now);
            } else if (!on || !shape->settled) {
                memcpy(filter->last, filter->now, sizeof(filter->last));
                if (shape->settled) {
                    set_through(filter->last);
                }
            }
        }
        if (leaving) {
            shape->filters_on &= (uint8_t)~filters_of[k];
        } else {
            shape->filters_on |= filters_of[k];
            shape->filters_moving |= filters_of[k];
        }
    }
    for (size_t f = 0u; f < GP100_CABINET_FILTERS; ++f) {
        if ((shape->filters_on >> f & 1u) == 0u) {
            continue;
        }
        if ((shape->filters_moving >> f & 1u) != 0u) {
            run_moving_filter(&shape->filters[f], mono);
        } else {
            run_filter(&shape->filters[f], mono);
        }
    }
    shape->filters_moving = 0u;
}

/* The gains of both cabinets on both sides. Alone in the middle each is as loud as the first cabinet by itself; so is any mix of
 * them (`likeness` says how much they add up). At the ends of Blend one cabinet is left, and it stays in the middle. */
static void set_gains(const gp100_cabinet_shape_t *shape, float first[2], float second[2])
{
    const float part = shape->now[GP100_CABINET_BLEND] * 0.01f + 0.5f;
    const float spread = shape->now[GP100_CABINET_SPREAD] * (1.0f / 99.0f) * (1.0f - fabsf(2.0f * part - 1.0f));
    const float both = 2.0f * shape->likeness;
    float power;

    first[0] = 1.0f - part;
    first[1] = (1.0f - part) * (1.0f - spread);
    second[0] = part * (1.0f - spread);
    second[1] = part;
    power = first[0] * first[0] + second[0] * second[0] + both * first[0] * second[0] +
            first[1] * first[1] + second[1] * second[1] + both * first[1] * second[1];
    power = sqrtf(2.0f / power);
    for (size_t side = 0u; side < 2u; ++side) {
        first[side] *= power;
        second[side] *= power;
    }
}

/* The room: a loudspeaker at the wall of a studio of 5.6 x 4.2 x 2.8 m and two microphones 2.5 m in front of it, 1.4 m apart. The
 * first eight arrivals at each (straight and off the walls, floor and ceiling) are worked out from those places: samples after the
 * close microphone and how loud. What comes later is a short reverb of four lines, 0.3 s to -60 dB. */
#define ARRIVALS 8u
static const uint16_t s_arrival[2][ARRIVALS] = {
    {323u, 375u, 487u, 523u, 578u, 615u, 643u, 774u},
    {350u, 401u, 580u, 631u, 639u, 642u, 661u, 839u},
};
static const float s_loud[2][ARRIVALS] = {
    {1.0f, 0.673f, 0.517f, 0.376f, 0.436f, 0.410f, 0.306f, 0.326f},
    {1.0f, 0.681f, 0.471f, 0.433f, 0.428f, 0.426f, 0.323f, 0.326f},
};
static const uint16_t s_tail[GP100_CABINET_TAIL_LINES] = {601u, 739u, 863u, 997u};
static const float s_tail_gain[GP100_CABINET_TAIL_LINES] = {0.731f, 0.680f, 0.637f, 0.594f};
#define TAIL_IN 900u            /* where the reverb takes the sound from */
#define ROOM_FADE 256u
#define ROOM_FULL 0.62f         /* Room at 99: about as loud as the close microphone */

/* `count` samples of a ring from `delay` samples ago, times `gain`, added to out. */
static void add_from(const float *ring, uint32_t size, uint32_t position, uint32_t delay, float gain, float *out)
{
    uint32_t at = (position - delay) & (size - 1u);
    size_t done = 0u;
    while (done < GP100_CABINET_FRAMES) {
        const size_t part = size - at < GP100_CABINET_FRAMES - done ? size - at : GP100_CABINET_FRAMES - done;
        const float *from = ring + at;
        for (size_t i = 0u; i < part; ++i) {
            out[done + i] += gain * from[i];
        }
        done += part;
        at = 0u;
    }
}

static void run_room(gp100_cabinet_shape_t *shape, gp100_cabinet_extras_t *extras, const float *dry,
                     float wet[2][GP100_CABINET_FRAMES])
{
    const uint32_t position = shape->room_position;
    float *const line = &extras->room[position & (GP100_CABINET_ROOM_SAMPLES - 1u)];
    float feed[GP100_CABINET_FRAMES] = {0.0f};
    float out[GP100_CABINET_TAIL_LINES][GP100_CABINET_FRAMES] = {{0.0f}};
    float low = shape->room_low;
    float high = shape->room_high;

    /* The walls swallow treble (from 5 kHz), and a small room carries no deep bass (150 Hz). */
    for (size_t i = 0u; i < GP100_CABINET_FRAMES; ++i) {
        low += 0.02115f * (dry[i] - low);
        high += 0.5095f * (dry[i] - low - high);
        line[i] = high;
    }
    if (position < ROOM_FADE) {
        /* Switched on in the middle of a note: without this its start would come back as a click from every wall. */
        for (size_t i = 0u; i < GP100_CABINET_FRAMES; ++i) {
            line[i] *= (float)(position + i) * (1.0f / (float)ROOM_FADE);
        }
    }
    shape->room_low = low;
    shape->room_high = high;
    for (size_t side = 0u; side < 2u; ++side) {
        for (size_t a = 0u; a < ARRIVALS; ++a) {
            add_from(extras->room, GP100_CABINET_ROOM_SAMPLES, position, s_arrival[side][a], s_loud[side][a], wet[side]);
        }
    }
    add_from(extras->room, GP100_CABINET_ROOM_SAMPLES, position, TAIL_IN, 0.35f, feed);
    for (size_t l = 0u; l < GP100_CABINET_TAIL_LINES; ++l) {
        float damp = shape->tail_damp[l];
        add_from(extras->tail[l], GP100_CABINET_TAIL_SAMPLES, position, s_tail[l], s_tail_gain[l], out[l]);
        for (size_t i = 0u; i < GP100_CABINET_FRAMES; ++i) {
            damp += 0.45f * (out[l][i] - damp);
            out[l][i] = damp;
        }
        shape->tail_damp[l] = damp;
    }
    float *const tail[GP100_CABINET_TAIL_LINES] = {
        &extras->tail[0][position & (GP100_CABINET_TAIL_SAMPLES - 1u)],
        &extras->tail[1][position & (GP100_CABINET_TAIL_SAMPLES - 1u)],
        &extras->tail[2][position & (GP100_CABINET_TAIL_SAMPLES - 1u)],
        &extras->tail[3][position & (GP100_CABINET_TAIL_SAMPLES - 1u)],
    };
    for (size_t i = 0u; i < GP100_CABINET_FRAMES; ++i) {
        const float a = out[0][i], b = out[1][i], c = out[2][i], d = out[3][i];
        const float mean = 0.5f * (a + b + c + d);      /* Householder: each line's sound goes on in all four */
        tail[0][i] = feed[i] + a - mean;
        tail[1][i] = b - mean - feed[i];
        tail[2][i] = feed[i] + c - mean;
        tail[3][i] = feed[i] + d - mean;
        wet[0][i] += a - c + 0.5f * (b + d);
        wet[1][i] += b - d + 0.5f * (a + c);
    }
    /* Round every ring, but never back to where the fade is. */
    shape->room_position = position + GP100_CABINET_FRAMES == 2u * GP100_CABINET_ROOM_SAMPLES
        ? GP100_CABINET_ROOM_SAMPLES : position + GP100_CABINET_FRAMES;
}

/* The memory is cleared in the blocks to come, not in one: see gp100_cabinet_shape_output. */
#define ROOM_PARTS 8u

static void clear_room(gp100_cabinet_shape_t *shape)
{
    shape->room_dirty = ROOM_PARTS;
    memset(shape->tail_damp, 0, sizeof(shape->tail_damp));
    shape->room_low = shape->room_high = 0.0f;
    shape->room_position = 0u;
}

void gp100_cabinet_shape_output(gp100_cabinet_shape_t *shape, gp100_cabinet_extras_t *extras, const float *knobs,
                                const float *first, const float *second, float *stereo)
{
    const float inverse_frames = 1.0f / (float)GP100_CABINET_FRAMES;
    float gain_first[2] = {1.0f, 1.0f};
    float gain_second[2] = {0.0f, 0.0f};

    if (second != NULL) {
        for (unsigned k = GP100_CABINET_BLEND; k <= GP100_CABINET_SPREAD; ++k) {
            shape->now[k] = shape->settled ? follow(shape->now[k], knobs[k]) : knobs[k];
        }
        set_gains(shape, gain_first, gain_second);
        for (size_t side = 0u; side < 2u; ++side) {
            const float a_from = shape->settled ? shape->first[side] : gain_first[side];
            const float b_from = shape->settled ? shape->second[side] : gain_second[side];
            const float a_step = (gain_first[side] - a_from) * inverse_frames;
            const float b_step = (gain_second[side] - b_from) * inverse_frames;
            for (size_t i = 0u; i < GP100_CABINET_FRAMES; ++i) {
                const float at = (float)(i + 1u);
                stereo[2u * i + side] = (a_from + a_step * at) * first[i] + (b_from + b_step * at) * second[i];
            }
            shape->first[side] = gain_first[side];
            shape->second[side] = gain_second[side];
        }
    } else {
        for (size_t i = 0u; i < GP100_CABINET_FRAMES; ++i) {
            stereo[2u * i] = first[i];
            stereo[2u * i + 1u] = first[i];
        }
    }

    const float target = knobs[GP100_CABINET_ROOM];
    float *const now = &shape->now[GP100_CABINET_ROOM];
    if (shape->room_dirty != 0u) {
        const size_t part = --shape->room_dirty;
        memset(&extras->room[part * (GP100_CABINET_ROOM_SAMPLES / ROOM_PARTS)], 0, sizeof(extras->room) / ROOM_PARTS);
        memset(&extras->tail[part / 2u][part % 2u * (GP100_CABINET_TAIL_SAMPLES / 2u)], 0, sizeof(extras->tail) / ROOM_PARTS);
    } else if (target != 0.0f && !shape->room_on) {
        shape->room_on = true;
        shape->room = 0.0f;
    }
    if (shape->room_on) {
        float wet[2][GP100_CABINET_FRAMES] = {{0.0f}};
        float dry[GP100_CABINET_FRAMES];

        *now = shape->settled ? follow(*now, target) : target;
        const float gain = *now * (ROOM_FULL / 99.0f);
        const float from = shape->settled ? shape->room : gain;
        const float step = (gain - from) * inverse_frames;
        for (size_t i = 0u; i < GP100_CABINET_FRAMES; ++i) {
            dry[i] = 0.5f * (stereo[2u * i] + stereo[2u * i + 1u]);
        }
        run_room(shape, extras, dry, wet);
        for (size_t i = 0u; i < GP100_CABINET_FRAMES; ++i) {
            const float at = from + step * (float)(i + 1u);
            stereo[2u * i] += at * wet[0][i];
            stereo[2u * i + 1u] += at * wet[1][i];
        }
        shape->room = gain;
        if (gain == 0.0f && target == 0.0f) {
            shape->room_on = false;     /* silent now; what still rings is gone when it comes back */
            clear_room(shape);
        }
    }
}

void gp100_cabinet_shape_clear(gp100_cabinet_shape_t *shape, gp100_cabinet_extras_t *extras)
{
    for (size_t f = 0u; f < GP100_CABINET_FILTERS; ++f) {
        shape->filters[f].band = shape->filters[f].low = 0.0f;
    }
    if (shape->choice != 0u) {
        memset(extras->second_overlap, 0, sizeof(extras->second_overlap));
    }
    if (shape->room_on) {
        clear_room(shape);
    }
    shape->filters_on = shape->filters_moving = 0u;
    shape->room_on = false;
    shape->settled = false;
}

static float tap(const uint8_t *record, size_t index)
{
    const uint8_t *b = record + GP100_CABINET_NAME_SIZE + GP100_CABINET_RESERVED_SIZE + 4u * index;
    const uint32_t raw = (uint32_t)b[0] | (uint32_t)b[1] << 8 | (uint32_t)b[2] << 16 | (uint32_t)b[3] << 24;
    return (float)(int32_t)raw * (1.0f / 8388608.0f);
}

/* How loud a guitar is through an impulse: its energy behind a high pass at 200 Hz and a low pass at 2 kHz, both of the first order.
 * Against the K-weighted loudness of the recorded riff through seven amps and the 40 factory cabinets: 0.9 dB rms. What no fixed
 * number can follow is the amp: the best one for each cabinet leaves 0.9 dB too. */
typedef struct weighting {
    float low, high;
} weighting_t;

static float weigh(weighting_t *filter, float in)
{
    filter->low += 0.02809f * (in - filter->low);
    filter->high += 0.24797f * (in - filter->low - filter->high);
    return filter->high;
}

bool gp100_cabinet_shape_load_second(gp100_cabinet_shape_t *shape, gp100_cabinet_extras_t *extras,
                                     gp100_partitioned_convolution_t *state,
                                     const uint8_t *first_record, const uint8_t *second_record)
{
    _Static_assert(sizeof(extras->room) >= 2u * GP100_CABINET_TAP_COUNT * sizeof(float), "Both impulses fit in the room's memory");
    float *const first = extras->room;
    float *const second = extras->room + GP100_CABINET_TAP_COUNT;
    float best = 0.0f;
    int lag = 0;
    float first_power = 0.0f, second_power = 0.0f, shared = 0.0f;
    weighting_t a = {0.0f, 0.0f}, b = {0.0f, 0.0f};

    shape->choice = 0u;
    for (size_t i = 0u; i < GP100_CABINET_TAP_COUNT; ++i) {
        first[i] = tap(first_record, i);
        second[i] = tap(second_record, i);
    }
    /* Where do they agree most, the right way round or upside down? As two microphones would be moved until they are in phase. */
    for (int move = -GP100_CABINET_ALIGN_SAMPLES; move <= GP100_CABINET_ALIGN_SAMPLES; ++move) {
        const float *x = move < 0 ? first - move : first;
        const float *y = move > 0 ? second + move : second;
        const size_t count = GP100_CABINET_TAP_COUNT - (size_t)(move < 0 ? -move : move);
        float sum = 0.0f;
        for (size_t i = 0u; i < count; ++i) {
            sum += x[i] * y[i];
        }
        if (fabsf(sum) > fabsf(best)) {
            best = sum;
            lag = move;
        }
    }
    if (lag > 0) {
        for (size_t i = 0u; i < GP100_CABINET_TAP_COUNT; ++i) {
            second[i] = i + (size_t)lag < GP100_CABINET_TAP_COUNT ? second[i + (size_t)lag] : 0.0f;
        }
    } else {
        for (size_t i = GP100_CABINET_TAP_COUNT; i-- > 0u;) {
            second[i] = i >= (size_t)-lag ? second[i - (size_t)-lag] : 0.0f;
        }
    }
    for (size_t i = 0u; i < GP100_CABINET_TAP_COUNT; ++i) {
        const float x = weigh(&a, first[i]);
        const float y = weigh(&b, second[i]);
        first_power += x * x;
        second_power += y * y;
        shared += x * y;
    }
    if (!(first_power > 1e-9f) || !(second_power > 1e-9f)) {
        clear_room(shape);
        return false;       /* an empty place for a cabinet of one's own: silence, or erased flash */
    }
    const float gain = sqrtf(first_power / second_power) * (best < 0.0f ? -1.0f : 1.0f);
    for (size_t i = 0u; i < GP100_CABINET_TAP_COUNT; ++i) {
        second[i] *= gain;
    }
    shape->likeness = shared * gain / first_power;
    if (shape->likeness < -0.5f) {
        shape->likeness = -0.5f;
    }
    shape->second_active = gp100_partitioned_convolution_transform(state, second, extras->second_spectra);
    memset(extras->second_overlap, 0, sizeof(extras->second_overlap));
    clear_room(shape);
    return shape->second_active != 0u;
}
