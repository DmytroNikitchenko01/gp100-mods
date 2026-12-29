#include "fx_builder.h"

#include "audio/dsp/delay_line_internal.h"

#include <math.h>
#include <stddef.h>
#include <string.h>

#define FXB_SAMPLE_RATE 44100.0f
#define FXB_TWO_PI 6.2831853f
#define FXB_TIME_GLIDE 0x1.db8cdap-13f   /* of the way per frame, as in the built-in delays: a turned time bends the pitch, it does not click */
#define FXB_SUB 16u   /* frames per control update of FILTER and PAN */
#define FXB_FRAMES_PER_MS 44.1

enum { TAG_META = 1, TAG_CONTROLS = 2, TAG_BLOCKS = 3, TAG_MAPS = 4, TAG_CURVES = 5, TAG_SWITCHES = 6 };
#define UNIT_COUNT 6u
#define GROUP_COUNT 9u

static float clampf(float value, float lo, float hi)
{
    return value < lo ? lo : value > hi ? hi : value;
}

#define RUNAWAY_LEVEL 1e6f
#define RUNAWAY_CHUNKS 50u

static const gp100_fxb_block_info_t *info_for(unsigned type)
{
    return type > GP100_FXB_NONE && type < GP100_FXB_TYPE_COUNT ? &GP100_FXB_BLOCK_INFO[type] : NULL;
}

/* The parameter of a block that takes a note value (resolve_sync), or 0xff. */
__attribute__((cold)) static unsigned sync_param(unsigned type)
{
    switch (type) {
    case GP100_FXB_LFO: return 3u;
    case GP100_FXB_SH:
    case GP100_FXB_STUTTER:
    case GP100_FXB_STEP: return 1u;
    case GP100_FXB_CURVE: return 2u;
    case GP100_FXB_DELAY: return 5u;
    default: return 0xffu;
    }
}

__attribute__((cold)) bool gp100_fxb_recipe_valid(const gp100_fxb_recipe_t *recipe)
{
    uint8_t kind[GP100_FXB_MAX_BUFFERS] = {GP100_FXB_KIND_AUDIO};

    if (recipe == NULL || recipe->block_count == 0u || recipe->block_count > GP100_FXB_MAX_BLOCKS ||
        recipe->control_count > GP100_FXB_MAX_CONTROLS || recipe->map_count > GP100_FXB_MAX_MAPS) {
        return false;
    }
    for (size_t c = 0u; c < recipe->control_count; ++c) {
        const gp100_fxb_control_t *control = &recipe->control[c];
        if (!isfinite(control->min) || !isfinite(control->max) || !isfinite(control->def) ||
            !isfinite(control->max - control->min) || !(control->max > control->min) || control->def < control->min || control->def > control->max ||
            control->unit >= UNIT_COUNT) {
            return false;
        }
        if (control->options != 0u &&   /* a switch: its value is the option's number */
            (control->options < GP100_FXB_MIN_OPTIONS || control->options > GP100_FXB_MAX_OPTIONS || control->unit != 0u ||
             control->min != 0.0f || control->max != (float)(control->options - 1u) || control->def != floorf(control->def))) {
            return false;
        }
    }
    for (size_t b = 0u; b < recipe->block_count; ++b) {
        const gp100_fxb_block_t *block = &recipe->block[b];
        const gp100_fxb_block_info_t *info = info_for(block->type);

        if (info == NULL) return false;
        for (size_t p = 0u; p < GP100_FXB_BLOCK_PARAMS; ++p) {
            if (!isfinite(block->param[p])) return false;
        }
        for (size_t i = 0u; i < 2u; ++i) {
            const uint8_t in = block->in[i];
            if (in == GP100_FXB_NO_BUFFER) {
                if (info->in_required[i]) return false;
                continue;
            }
            if (info->in_kind[i] == GP100_FXB_KIND_UNSET || in >= GP100_FXB_MAX_BUFFERS ||
                kind[in] != info->in_kind[i]) {
                return false;   /* unused port wired, out of range, never written, or wrong kind */
            }
        }
        if (block->out[0] != GP100_FXB_NO_BUFFER && block->out[0] == block->out[1]) return false;
        for (size_t o = 0u; o < 2u; ++o) {
            const uint8_t out = block->out[o];
            if (out == GP100_FXB_NO_BUFFER) {
                if (info->out_required[o]) return false;
                continue;
            }
            if (info->out_kind[o] == GP100_FXB_KIND_UNSET || out >= GP100_FXB_MAX_BUFFERS ||
                (kind[out] != GP100_FXB_KIND_UNSET && kind[out] != info->out_kind[o])) {
                return false;
            }
            kind[out] = info->out_kind[o];
        }
    }
    for (size_t k = 0u, next = 0u; k < recipe->map_count; ++k) {
        const gp100_fxb_map_t *knob = &recipe->map[k];
        if (knob->control >= recipe->control_count || knob->block >= recipe->block_count ||
            knob->param >= GP100_FXB_BLOCK_PARAMS ||
            knob->param >= info_for(recipe->block[knob->block].type)->param_count ||
            /* a fixed parameter is out of reach, but for a switch setting a note value: the ring holds every option */
            ((info_for(recipe->block[knob->block].type)->fixed_mask >> knob->param & 1u) &&
             !(knob->curve == GP100_FXB_STEPS && knob->param == sync_param(recipe->block[knob->block].type))) ||
            !isfinite(knob->min) || !isfinite(knob->max) || !isfinite(knob->max - knob->min)) {
            return false;
        }
        if ((knob->curve == GP100_FXB_STEPS) != (recipe->control[knob->control].options != 0u)) return false;
        if (knob->curve == GP100_FXB_STEPS) {
            const size_t end = next + recipe->control[knob->control].options;   /* at most MAX_MAPS * MAX_OPTIONS */
            for (; next < end; ++next) {
                if (!isfinite(recipe->value[next])) return false;
            }
        } else if (knob->curve == GP100_FXB_EXPONENTIAL) {
            if (!(knob->min > 0.0f && knob->max > 0.0f)) return false;
        } else if (knob->curve != GP100_FXB_LINEAR && knob->curve != GP100_FXB_DIRECT) {
            return false;
        }
    }
    if (recipe->curve_count > GP100_FXB_MAX_CURVES) return false;
    for (size_t k = 0u; k < recipe->curve_count; ++k) {
        const gp100_fxb_points_t *points = &recipe->curve[k];
        if (points->block >= recipe->block_count || !info_for(recipe->block[points->block].type)->points ||
            points->count < 2u || points->count > GP100_FXB_MAX_POINTS ||
            points->point[0].x != 0u || points->point[points->count - 1u].x != UINT16_MAX) {
            return false;
        }
        for (size_t p = 0u; p < points->count; ++p) {
            if (points->point[p].bend < -100 || points->point[p].bend > 100 ||
                (p != 0u && points->point[p].x < points->point[p - 1u].x)) {
                return false;
            }
        }
        for (size_t other = 0u; other < k; ++other) {
            if (recipe->curve[other].block == points->block) return false;
        }
    }
    return gp100_fxb_recipe_memory(recipe) <= GP100_FXB_MEMORY_BUDGET;
}

float gp100_fxb_points_at(const gp100_fxb_points_t *points, float x)
{
    const float at = clampf(x, 0.0f, 1.0f) * 65535.0f;
    size_t i = 0u;
    float t, k, a, b;

    while (i + 1u < points->count && (float)points->point[i + 1u].x <= at) ++i;
    a = (float)points->point[i].y / 65535.0f;
    if (i + 1u >= points->count) return a;
    b = (float)points->point[i + 1u].y / 65535.0f;
    t = (at - (float)points->point[i].x) / (float)(points->point[i + 1u].x - points->point[i].x);
    k = 0.0095f * (float)points->point[i].bend;
    return a + (b - a) * (t / (t + (1.0f - t) * (1.0f + k) / (1.0f - k)));
}

__attribute__((cold)) unsigned gp100_fxb_recipe_cost(const gp100_fxb_recipe_t *recipe)
{
    unsigned tenths = 0u;

    if (recipe == NULL) return 0u;
    for (size_t b = 0u; b < recipe->block_count; ++b) {
        const gp100_fxb_block_info_t *info = info_for(recipe->block[b].type);
        if (info != NULL) {
            tenths += info->cost;
            if (info->cost_param < GP100_FXB_BLOCK_PARAMS && isfinite(recipe->block[b].param[info->cost_param])) {
                const float count = recipe->block[b].param[info->cost_param];
                tenths += (unsigned)info->cost_per * (count > 0.0f ? (unsigned)(count + 0.5f) : 0u);
            }
        }
    }
    return tenths < 10u ? 1u : (tenths + 9u) / 10u;
}

/* ------------------------------------------------------------------ delay rings */

static const float NOTE_BEATS[13] = {0.0f, 4.0f, 2.0f, 3.0f, 1.0f, 1.5f, 2.0f / 3.0f, 0.5f, 0.75f, 1.0f / 3.0f, 0.25f,
                                     1.0f / 6.0f, 0.125f};

static unsigned sync_index(float value)
{
    const float n = clampf(value, 0.0f, 12.0f) + 0.5f;
    return (unsigned)n;
}

/* The values of map `k` if it is a STEPS map (`*count` of them), else NULL. */
__attribute__((cold)) static const float *steps_of(const gp100_fxb_recipe_t *recipe, size_t k, size_t *count)
{
    size_t next = 0u;

    for (size_t i = 0u; i <= k; ++i) {
        const gp100_fxb_map_t *map = &recipe->map[i];
        const size_t n = map->curve == GP100_FXB_STEPS && map->control < recipe->control_count
            ? recipe->control[map->control].options : 0u;
        if (n > GP100_FXB_MAX_VALUES - next) break;
        if (i == k) {
            *count = n;
            return n != 0u ? &recipe->value[next] : NULL;
        }
        next += n;
    }
    return NULL;
}

/* The largest value parameter `p` of block `b` can take: its own value or any knob map on it, within the block's range. */
__attribute__((cold)) static float param_reach(const gp100_fxb_recipe_t *recipe, size_t b, size_t p)
{
    const gp100_fxb_block_info_t *info = info_for(recipe->block[b].type);
    float reach = recipe->block[b].param[p];

    for (size_t k = 0u; k < recipe->map_count; ++k) {
        const gp100_fxb_map_t *map = &recipe->map[k];
        if (map->block != b || map->param != p || map->control >= recipe->control_count) continue;
        if (map->curve == GP100_FXB_STEPS) {
            size_t count = 0u;
            const float *values = steps_of(recipe, k, &count);
            for (size_t i = 0u; values != NULL && i < count; ++i) reach = fmaxf(reach, values[i]);
        } else {
            reach = fmaxf(reach, map->curve == GP100_FXB_DIRECT ? recipe->control[map->control].max : fmaxf(map->min, map->max));
        }
    }
    return clampf(reach, info->param[p].min, info->param[p].max);
}

/* The longest note (in beats, 0 = none) that the sync parameter `p` of block `b` can ask for. A switch can put a note value
 * on it that the block's own value does not show; a knob cannot do so here: its ring is sized as before. */
__attribute__((cold)) static float note_reach(const gp100_fxb_recipe_t *recipe, size_t b, size_t p, bool *free_time)
{
    float beats = 0.0f;
    bool switched = false;

    *free_time = false;
    for (size_t k = 0u; k < recipe->map_count; ++k) {
        size_t count = 0u;
        const float *values;
        if (recipe->map[k].block != b || recipe->map[k].param != p) continue;
        values = steps_of(recipe, k, &count);
        if (values == NULL) continue;
        switched = true;   /* the last map wins, as in apply_controls */
        beats = 0.0f;
        *free_time = false;
        for (size_t i = 0u; i < count; ++i) {
            const unsigned sync = sync_index(values[i]);
            if (sync == 0u) *free_time = true;
            beats = fmaxf(beats, NOTE_BEATS[sync]);
        }
    }
    if (!switched) {
        const unsigned sync = sync_index(recipe->block[b].param[p]);
        *free_time = sync == 0u;
        beats = NOTE_BEATS[sync];
    }
    return beats;
}

__attribute__((cold)) static uint32_t frames_for_ms(double ms)
{
    return (uint32_t)ceil(ms * FXB_FRAMES_PER_MS);
}

__attribute__((cold)) static uint32_t ring_round_up(uint32_t need)
{
    uint32_t frames = GP100_FXB_RING_MIN_FRAMES;
    while (frames < need && frames < GP100_FXB_RING_MAX_FRAMES * 2u) frames <<= 1;
    return frames;
}

__attribute__((cold)) size_t gp100_fxb_ring_frames(const gp100_fxb_recipe_t *recipe, size_t b)
{
    const gp100_fxb_block_t *block;
    const gp100_fxb_block_info_t *info;
    uint32_t need;

    if (recipe == NULL || b >= recipe->block_count) return 0u;
    block = &recipe->block[b];
    info = info_for(block->type);
    if (info == NULL) return 0u;
    switch (info->ring) {
    case GP100_FXB_RING_DELAY: {
        bool free_time;
        const float beats = note_reach(recipe, b, 5, &free_time);
        const uint32_t mod = frames_for_ms((double)param_reach(recipe, b, 2));
        uint32_t synced = 0u;
        if (beats != 0.0f) {
            need = (uint32_t)ceil((double)beats * 44100.0) + mod + 2u;   /* a note value at 60 BPM */
            synced = need > GP100_FXB_RING_MAX_FRAMES ? GP100_FXB_RING_MAX_FRAMES : ring_round_up(need);
        }
        if (!free_time) return synced;
        need = frames_for_ms((double)param_reach(recipe, b, 0)) + mod + 2u;
        need = ring_round_up(need);
        return need > synced ? need : synced;
    }
    case GP100_FXB_RING_DIFFUSE:
        need = frames_for_ms((double)param_reach(recipe, b, 0)) + frames_for_ms((double)param_reach(recipe, b, 2)) + 2u;
        break;
    case GP100_FXB_RING_MULTITAP: {
        const unsigned taps = (unsigned)clampf(block->param[0] + 0.5f, 1.0f, 4.0f);
        double longest = 0.0;
        for (unsigned t = 0u; t < taps; ++t) {
            const double ms = (double)param_reach(recipe, b, 1u + t);
            if (ms > longest) longest = ms;
        }
        need = frames_for_ms(longest * (block->in[1] != GP100_FXB_NO_BUFFER ? 1.5 : 1.0)) + 2u;
        break;
    }
    case GP100_FXB_RING_PITCH:
        return GP100_FXB_PITCH_FRAMES;
    case GP100_FXB_RING_STUTTER: {
        bool free_time;
        const float beats = note_reach(recipe, b, 1, &free_time);
        need = beats != 0.0f ? (uint32_t)ceil((double)beats * 44100.0) : 0u;
        if (free_time) {
            const uint32_t length = frames_for_ms((double)param_reach(recipe, b, 0));
            if (length > need) need = length;
        }
        need += GP100_FXB_STUTTER_FADE + 2u;
        return need > GP100_FXB_RING_MAX_FRAMES ? GP100_FXB_RING_MAX_FRAMES : ring_round_up(need);
    }
    case GP100_FXB_RING_TANK:
        return GP100_FXB_TANK_FRAMES;                      /* fixed: not a power of two, the block lays its own buffers out */
    default:
        return 0u;
    }
    return ring_round_up(need);
}

__attribute__((cold)) size_t gp100_fxb_recipe_memory(const gp100_fxb_recipe_t *recipe)
{
    size_t bytes = 0u;

    if (recipe == NULL) return 0u;
    for (size_t b = 0u; b < recipe->block_count; ++b) {
        bytes += gp100_fxb_ring_frames(recipe, b) * 8u;
    }
    return bytes;
}

/* ------------------------------------------------------------------ parser */

typedef struct reader {
    const uint8_t *p;
    size_t left;
    bool bad;
} reader_t;

static uint8_t rd_u8(reader_t *r)
{
    if (r->left < 1u) { r->bad = true; return 0u; }
    --r->left;
    return *r->p++;
}

__attribute__((cold)) static float rd_f32(reader_t *r)
{
    float value = 0.0f;
    if (r->left < 4u) { r->bad = true; return 0.0f; }
    memcpy(&value, r->p, 4u);   /* little endian target and host */
    r->p += 4;
    r->left -= 4u;
    return value;
}

__attribute__((cold)) static bool rd_text(reader_t *r, char *out, size_t max)
{
    const size_t n = rd_u8(r);
    if (r->bad || n == 0u || n > max || n > r->left) { r->bad = true; return false; }
    for (size_t i = 0u; i < n; ++i) {
        const uint8_t c = r->p[i];
        if (c < 0x20u || c > 0x7eu) { r->bad = true; return false; }
        out[i] = (char)c;
    }
    out[n] = '\0';
    r->p += n;
    r->left -= n;
    return true;
}

__attribute__((cold)) static uint32_t rd_u32_at(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

/* CRC-32 (zlib) of the blob with its own CRC field (bytes 12..15) read as zero. */
__attribute__((cold)) static uint32_t crc32_zeroed_field(const uint8_t *blob, size_t length)
{
    uint32_t crc = UINT32_MAX;

    for (size_t i = 0u; i < length; ++i) {
        crc ^= (i >= 12u && i < 16u) ? 0u : blob[i];
        for (unsigned bit = 0u; bit < 8u; ++bit) crc = (crc >> 1) ^ (UINT32_C(0xedb88320) & (0u - (crc & 1u)));
    }
    return ~crc;
}

__attribute__((cold)) static bool parse_meta(reader_t r, gp100_fxb_recipe_t *out)
{
    out->group = rd_u8(&r);
    rd_text(&r, out->name, GP100_FXB_NAME_MAX);
    rd_text(&r, out->short_name, GP100_FXB_SHORT_MAX);
    return !r.bad && out->group < GROUP_COUNT;
}

__attribute__((cold)) static bool parse_controls(reader_t r, gp100_fxb_recipe_t *out)
{
    const unsigned count = rd_u8(&r);
    if (count > GP100_FXB_MAX_CONTROLS) return false;
    out->control_count = (uint8_t)count;
    for (unsigned i = 0u; i < count && !r.bad; ++i) {
        gp100_fxb_control_t *c = &out->control[i];
        rd_text(&r, c->name, GP100_FXB_CONTROL_NAME_MAX);
        c->unit = rd_u8(&r);
        c->min = rd_f32(&r);
        c->max = rd_f32(&r);
        c->def = rd_f32(&r);
    }
    return !r.bad;
}

/* Returns ERR_NEWER for an unknown block type / version, ERR_SECTION for a malformed payload, OK otherwise. */
__attribute__((cold)) static gp100_fxb_status_t parse_blocks(reader_t r, gp100_fxb_recipe_t *out)
{
    const unsigned count = rd_u8(&r);
    if (r.bad || count == 0u || count > GP100_FXB_MAX_BLOCKS) return GP100_FXB_ERR_SECTION;
    out->block_count = (uint8_t)count;
    for (unsigned i = 0u; i < count; ++i) {
        gp100_fxb_block_t *block = &out->block[i];
        const unsigned type = rd_u8(&r);
        const unsigned version = rd_u8(&r);
        const gp100_fxb_block_info_t *info = info_for(type);
        unsigned params;

        block->in[0] = rd_u8(&r);
        block->in[1] = rd_u8(&r);
        block->out[0] = rd_u8(&r);
        block->out[1] = rd_u8(&r);
        params = rd_u8(&r);
        if (r.bad) return GP100_FXB_ERR_SECTION;
        if (info == NULL || version > info->version) return GP100_FXB_ERR_NEWER;
        block->type = (uint8_t)type;
        for (size_t p = 0u; p < GP100_FXB_BLOCK_PARAMS; ++p) block->param[p] = info->param[p].def;
        for (unsigned n = 0u; n < params; ++n) {
            const unsigned id = rd_u8(&r);
            const float value = rd_f32(&r);
            if (r.bad) return GP100_FXB_ERR_SECTION;
            if (!isfinite(value)) return GP100_FXB_ERR_INVALID;
            if (id < info->param_count) {   /* ids of a newer engine are skipped */
                block->param[id] = clampf(value, info->param[id].min, info->param[id].max);
            }
        }
    }
    return GP100_FXB_OK;
}

__attribute__((cold)) static bool parse_maps(reader_t r, gp100_fxb_recipe_t *out)
{
    const unsigned count = rd_u8(&r);
    if (count > GP100_FXB_MAX_MAPS) return false;
    out->map_count = (uint8_t)count;
    for (unsigned i = 0u; i < count && !r.bad; ++i) {
        gp100_fxb_map_t *map = &out->map[i];
        map->control = rd_u8(&r);
        map->block = rd_u8(&r);
        map->param = rd_u8(&r);
        map->curve = rd_u8(&r);
        map->min = rd_f32(&r);
        map->max = rd_f32(&r);
    }
    return !r.bad;
}

__attribute__((cold)) static bool parse_curves(reader_t r, gp100_fxb_recipe_t *out)
{
    const unsigned count = rd_u8(&r);
    if (count > GP100_FXB_MAX_CURVES) return false;
    out->curve_count = (uint8_t)count;
    for (unsigned i = 0u; i < count && !r.bad; ++i) {
        gp100_fxb_points_t *points = &out->curve[i];
        points->block = rd_u8(&r);
        points->count = rd_u8(&r);
        if (points->count > GP100_FXB_MAX_POINTS) return false;
        for (unsigned p = 0u; p < points->count && !r.bad; ++p) {
            const unsigned x0 = rd_u8(&r), x1 = rd_u8(&r), y0 = rd_u8(&r), y1 = rd_u8(&r);
            points->point[p].x = (uint16_t)(x0 | x1 << 8);
            points->point[p].y = (uint16_t)(y0 | y1 << 8);
            points->point[p].bend = (int8_t)rd_u8(&r);
        }
    }
    return !r.bad;
}

/* The names are only checked here (the pedal reads them from flash when it shows one); the values are kept. */
__attribute__((cold)) static bool parse_switches(reader_t r, gp100_fxb_recipe_t *out)
{
    const unsigned count = rd_u8(&r);
    size_t next = 0u;

    if (count == 0u || count > out->control_count) return false;
    for (unsigned i = 0u; i < count; ++i) {
        const unsigned control = rd_u8(&r);
        const unsigned n = rd_u8(&r);
        char name[GP100_FXB_MAX_OPTIONS][GP100_FXB_OPTION_NAME_MAX + 1u];
        if (r.bad || control >= out->control_count || out->control[control].options != 0u ||
            n < GP100_FXB_MIN_OPTIONS || n > GP100_FXB_MAX_OPTIONS) {
            return false;
        }
        out->control[control].options = (uint8_t)n;
        for (unsigned o = 0u; o < n; ++o) {
            if (!rd_text(&r, name[o], GP100_FXB_OPTION_NAME_MAX)) return false;
            for (unsigned other = 0u; other < o; ++other) {
                if (strcmp(name[other], name[o]) == 0) return false;
            }
        }
    }
    for (size_t k = 0u; k < out->map_count; ++k) {
        const gp100_fxb_map_t *map = &out->map[k];
        unsigned n;
        if (map->curve != GP100_FXB_STEPS) continue;
        if (map->control >= out->control_count) return false;
        n = out->control[map->control].options;
        if (n == 0u) return false;
        for (unsigned o = 0u; o < n; ++o) out->value[next++] = rd_f32(&r);   /* at most MAX_MAPS * MAX_OPTIONS */
    }
    return !r.bad && r.left == 0u;
}

__attribute__((cold)) bool gp100_fxb_option_name(const uint8_t *blob, size_t length, unsigned control, unsigned option,
                                                char name[GP100_FXB_OPTION_NAME_MAX + 1u])
{
    if (blob == NULL || name == NULL || length < 16u) return false;
    for (size_t pos = 16u; length - pos >= 4u;) {
        const unsigned tag = blob[pos];
        const size_t n = (size_t)(blob[pos + 2u] | blob[pos + 3u] << 8);
        pos += 4u;
        if (n > length - pos) return false;
        if (tag == TAG_SWITCHES) {
            reader_t r = {blob + pos, n, false};
            for (unsigned i = rd_u8(&r); i != 0u && !r.bad; --i) {
                const unsigned at = rd_u8(&r);
                const unsigned count = rd_u8(&r);
                for (unsigned o = 0u; o < count; ++o) {
                    if (!rd_text(&r, name, GP100_FXB_OPTION_NAME_MAX)) return false;
                    if (at == control && o == option) return true;
                }
            }
            return false;
        }
        pos += n;
    }
    return false;
}

__attribute__((cold)) gp100_fxb_status_t gp100_fxb_parse(const uint8_t *blob, size_t length, gp100_fxb_recipe_t *recipe)
{
    const uint8_t *section[TAG_SWITCHES + 1] = {NULL};
    size_t section_length[TAG_SWITCHES + 1] = {0};
    gp100_fxb_status_t status;
    size_t pos;
    uint32_t total;

    if (recipe == NULL) return GP100_FXB_ERR_INVALID;
    memset(recipe, 0, sizeof(*recipe));
    if (blob == NULL || length < 16u || memcmp(blob, "OGFX", 4u) != 0) return GP100_FXB_ERR_MAGIC;
    if ((unsigned)(blob[4] | blob[5] << 8) != 1u) return GP100_FXB_ERR_FORMAT;
    if ((unsigned)(blob[6] | blob[7] << 8) > GP100_FXB_ENGINE_VERSION) return GP100_FXB_ERR_NEWER;
    total = rd_u32_at(blob + 8);
    if (total != length || total > GP100_FXB_MAX_BLOB) return GP100_FXB_ERR_LENGTH;
    if (crc32_zeroed_field(blob, length) != rd_u32_at(blob + 12)) return GP100_FXB_ERR_CRC;

    for (pos = 16u; pos < length;) {
        unsigned tag, flags;
        size_t n;
        if (length - pos < 4u) return GP100_FXB_ERR_SECTION;
        tag = blob[pos];
        flags = blob[pos + 1u];
        n = (size_t)(blob[pos + 2u] | blob[pos + 3u] << 8);
        pos += 4u;
        if (n > length - pos) return GP100_FXB_ERR_SECTION;
        if (tag >= TAG_META && tag <= TAG_SWITCHES) {
            if (section[tag] != NULL) return GP100_FXB_ERR_SECTION;
            section[tag] = blob + pos;
            section_length[tag] = n;
            if (n == 0u) return GP100_FXB_ERR_SECTION;
        } else if (flags & 1u) {
            return GP100_FXB_ERR_NEWER;   /* a required section this engine does not know */
        }
        pos += n;
    }
    for (unsigned tag = TAG_META; tag <= TAG_MAPS; ++tag) {
        if (section[tag] == NULL) return GP100_FXB_ERR_SECTION;
    }
    if (!parse_meta((reader_t){section[TAG_META], section_length[TAG_META], false}, recipe) ||
        !parse_controls((reader_t){section[TAG_CONTROLS], section_length[TAG_CONTROLS], false}, recipe)) {
        memset(recipe, 0, sizeof(*recipe));
        return GP100_FXB_ERR_SECTION;
    }
    status = parse_blocks((reader_t){section[TAG_BLOCKS], section_length[TAG_BLOCKS], false}, recipe);
    if (status != GP100_FXB_OK) {
        memset(recipe, 0, sizeof(*recipe));
        return status;
    }
    if (!parse_maps((reader_t){section[TAG_MAPS], section_length[TAG_MAPS], false}, recipe)) {
        memset(recipe, 0, sizeof(*recipe));
        return GP100_FXB_ERR_SECTION;
    }
    if (section[TAG_CURVES] != NULL &&   /* only there when something is drawn */
        !parse_curves((reader_t){section[TAG_CURVES], section_length[TAG_CURVES], false}, recipe)) {
        memset(recipe, 0, sizeof(*recipe));
        return GP100_FXB_ERR_SECTION;
    }
    if (section[TAG_SWITCHES] != NULL &&
        !parse_switches((reader_t){section[TAG_SWITCHES], section_length[TAG_SWITCHES], false}, recipe)) {
        memset(recipe, 0, sizeof(*recipe));
        return GP100_FXB_ERR_SECTION;
    }
    if (!gp100_fxb_recipe_valid(recipe)) {
        memset(recipe, 0, sizeof(*recipe));
        return GP100_FXB_ERR_INVALID;
    }
    return GP100_FXB_OK;
}

/* ------------------------------------------------------------------ controls */

/* Recipe parameters with the controls applied, clamped to each block's range. */
static void apply_controls(gp100_fx_builder_t *builder, const float *controls)
{
    const gp100_fxb_recipe_t *recipe = &builder->recipe;

    for (size_t b = 0u; b < recipe->block_count; ++b) {
        memcpy(builder->param[b], recipe->block[b].param, sizeof(builder->param[b]));
    }
    for (size_t k = 0u, next = 0u; k < recipe->map_count; ++k) {
        const gp100_fxb_map_t *knob = &recipe->map[k];
        const gp100_fxb_control_t *control = &recipe->control[knob->control];
        const float value = controls != NULL ? controls[knob->control] : control->def;
        const float raw = clampf(isfinite(value) ? value : control->def, control->min, control->max);
        const float t = (clampf(raw, control->min, control->max) - control->min) / (control->max - control->min);
        if (knob->curve == GP100_FXB_STEPS) {   /* raw is 0..options - 1: the nearest option */
            builder->param[knob->block][knob->param] = recipe->value[next + (unsigned)(raw + 0.5f)];
            next += control->options;
            continue;
        }
        builder->param[knob->block][knob->param] = knob->curve == GP100_FXB_DIRECT ? raw
            : knob->curve == GP100_FXB_EXPONENTIAL
            ? knob->min * powf(knob->max / knob->min, t)
            : knob->min + (knob->max - knob->min) * t;
    }
    for (size_t b = 0u; b < recipe->block_count; ++b) {
        const gp100_fxb_block_info_t *info = info_for(recipe->block[b].type);
        for (size_t p = 0u; p < info->param_count; ++p) {
            builder->param[b][p] = clampf(builder->param[b][p], info->param[p].min, info->param[p].max);
        }
    }
}

/* A turned knob moves its parameters in steps of KNOB_FRAMES, and the blocks draw straight lines between them: a jump to another
 * filter, feedback or level in one chunk clicks. What a block picks from a list (off/on, a shape) or glides by itself (the time of a
 * ring) changes at once. */
#define KNOB_FRAMES 16u
#define KNOB_FOLLOW 0.05f   /* of the way per step: 7 ms */

static bool knob_glides(unsigned type, unsigned param)
{
    if ((info_for(type)->choice_mask >> param & 1u) != 0u) return false;
    switch (type) {
    case GP100_FXB_DELAY:
    case GP100_FXB_DIFFUSE:
    case GP100_FXB_STUTTER: return param != 0u;
    case GP100_FXB_MULTITAP: return param < 1u || param > 4u;
    default: return true;
    }
}

/* Takes the parameters the controls ask for, in builder->param, and puts the ones to play next in their place. True while they are
 * on their way. */
static bool follow_knobs(gp100_fx_builder_t *builder, const float *goal)
{
    const gp100_fxb_recipe_t *recipe = &builder->recipe;
    bool moving = false;

    for (size_t k = 0u; k < recipe->map_count; ++k) {
        const gp100_fxb_map_t *map = &recipe->map[k];
        float now = goal[k];
        if (now != builder->knob[k] && knob_glides(recipe->block[map->block].type, map->param)) {
            const float next = builder->knob[k] + (now - builder->knob[k]) * KNOB_FOLLOW;
            if (next != builder->knob[k] && fabsf(now - next) > 1e-4f * fabsf(now) + 1e-6f) {
                now = next;
                moving = true;
            }
        }
        builder->before[map->block][map->param] = builder->knob[k];
        builder->knob[k] = now;
        builder->param[map->block][map->param] = now;
    }
    return moving;
}

/* The knobs have arrived: the chunks from here on start where they end. */
static void knobs_rest(gp100_fx_builder_t *builder)
{
    for (size_t k = 0u; k < builder->recipe.map_count; ++k) {
        const gp100_fxb_map_t *map = &builder->recipe.map[k];
        builder->before[map->block][map->param] = builder->param[map->block][map->param];
    }
}

/* Synced blocks: the rate (LFO, SH, STEP, CURVE) or time (DELAY, STUTTER) follows the tempo. A time whose note value does not fit its ring
 * halves the time until it does. */
static void resolve_sync(gp100_fx_builder_t *builder)
{
    const gp100_fxb_recipe_t *recipe = &builder->recipe;
    const float bpm = builder->bpm > 1.0f ? builder->bpm : GP100_FXB_DEFAULT_BPM;

    for (size_t b = 0u; b < recipe->block_count; ++b) {
        float *param = builder->param[b];
        unsigned sync;
        float seconds;

        switch (recipe->block[b].type) {
        case GP100_FXB_LFO: sync = sync_index(param[3]); break;
        case GP100_FXB_SH:
        case GP100_FXB_STUTTER:
        case GP100_FXB_STEP: sync = sync_index(param[1]); break;
        case GP100_FXB_CURVE: sync = sync_index(param[2]); break;
        case GP100_FXB_DELAY: sync = sync_index(param[5]); break;
        default: continue;
        }
        if (sync == 0u) continue;
        seconds = NOTE_BEATS[sync] * 60.0f / bpm;
        if (recipe->block[b].type == GP100_FXB_DELAY) {
            const float room = ((float)builder->ring_frames[b] - 4.0f - param[2] * 0.001f * FXB_SAMPLE_RATE) / FXB_SAMPLE_RATE;
            while (seconds > room && seconds > 0.001f) seconds *= 0.5f;
            param[0] = seconds * 1000.0f;
        } else if (recipe->block[b].type == GP100_FXB_STUTTER) {
            const float room = ((float)builder->ring_frames[b] - (float)GP100_FXB_STUTTER_FADE - 2.0f) / FXB_SAMPLE_RATE;
            while (seconds > room) seconds *= 0.5f;
            param[0] = seconds * 1000.0f;
        } else {
            param[0] = clampf(1.0f / seconds, 0.01f, 200.0f);
        }
    }
}

/* ------------------------------------------------------------------ blocks */

/* Butterworth (Q = 1/sqrt 2) sections; two in a row make the Linkwitz-Riley crossover. */
static void split_coefficients(gp100_fxb_split_state_t *split, float frequency)
{
    const float w0 = FXB_TWO_PI * frequency / FXB_SAMPLE_RATE;
    const float c = cosf(w0);
    const float alpha = sinf(w0) * 0.70710678f;   /* sin(w0) / (2 Q) */
    const float a0 = 1.0f + alpha;

    split->low = (gp100_biquad_coefficients_t){(1.0f - c) * 0.5f / a0, (1.0f - c) / a0, (1.0f - c) * 0.5f / a0,
                                                1.0f, -2.0f * c / a0, (1.0f - alpha) / a0};
    split->high = (gp100_biquad_coefficients_t){(1.0f + c) * 0.5f / a0, -(1.0f + c) / a0, (1.0f + c) * 0.5f / a0,
                                                 1.0f, -2.0f * c / a0, (1.0f - alpha) / a0};
    split->frequency = frequency;
}

static void run_split(gp100_fxb_split_state_t *split, float frequency, const float *in, float *low, float *high,
                      size_t frames)
{
    if (fabsf(frequency - split->frequency) > split->frequency * 1e-4f) split_coefficients(split, frequency);
    /* An output that is also the input is written last. */
    if (high != NULL && high != in) {
        memcpy(high, in, frames * 2u * sizeof(float));
        gp100_stereo_biquad_process(&split->high_stage[0], &split->high, high, frames);
        gp100_stereo_biquad_process(&split->high_stage[1], &split->high, high, frames);
    }
    if (low != NULL) {
        if (low != in) memcpy(low, in, frames * 2u * sizeof(float));
        gp100_stereo_biquad_process(&split->low_stage[0], &split->low, low, frames);
        gp100_stereo_biquad_process(&split->low_stage[1], &split->low, low, frames);
    }
    if (high != NULL && high == in) {
        gp100_stereo_biquad_process(&split->high_stage[0], &split->high, high, frames);
        gp100_stereo_biquad_process(&split->high_stage[1], &split->high, high, frames);
    }
}

static float lfo_wave(float phase, float wave)
{
    if (wave >= 1.5f) {
        return clampf(4.0f * sinf(FXB_TWO_PI * phase), -1.0f, 1.0f);
    }
    if (wave >= 0.5f) {
        return 4.0f * fabsf(phase - 0.5f) - 1.0f;
    }
    return sinf(FXB_TWO_PI * phase);
}

static void run_lfo(gp100_fxb_lfo_state_t *lfo, const float *param, const float *control, float *out, float *inverse, size_t frames)
{
    float step = param[0] / FXB_SAMPLE_RATE;
    const float depth_step = (param[1] - lfo->depth) / (float)frames;
    const bool modulated = control != NULL && param[4] != 0.0f;

    for (size_t f = 0u; f < frames; ++f) {
        if (modulated && f % FXB_SUB == 0u) step = param[0] * exp2f(param[4] * control[f]) / FXB_SAMPLE_RATE;
        const float depth = lfo->depth + depth_step * (float)(f + 1u);
        const float value = depth * (0.5f + 0.5f * lfo_wave(lfo->phase, param[2]));
        if (out != NULL) out[f] = value;
        if (inverse != NULL) inverse[f] = depth - value;
        lfo->phase += step;
        if (lfo->phase >= 1.0f) lfo->phase -= 1.0f;
    }
    lfo->depth = param[1];
}

static void run_vca(gp100_fxb_gain_state_t *gain, float target, const float *in, const float *control, float *out,
                    size_t frames)
{
    const float step = (target - gain->gain[0]) / (float)frames;

    for (size_t f = 0u; f < frames; ++f) {
        const float g = (gain->gain[0] + step * (float)(f + 1u)) * (control != NULL ? 1.0f - control[f] : 1.0f);
        out[2u * f] = in[2u * f] * g;
        out[2u * f + 1u] = in[2u * f + 1u] * g;
    }
    gain->gain[0] = target;
}

static void run_mix(gp100_fxb_gain_state_t *gain, const float *target, const float *a, const float *b, float *out,
                    size_t frames)
{
    const float step_a = (target[0] - gain->gain[0]) / (float)frames;
    const float step_b = (target[1] - gain->gain[1]) / (float)frames;

    for (size_t f = 0u; f < frames; ++f) {
        const float ga = gain->gain[0] + step_a * (float)(f + 1u);
        const float gb = gain->gain[1] + step_b * (float)(f + 1u);
        for (size_t c = 0u; c < 2u; ++c) {
            const size_t i = 2u * f + c;
            out[i] = a[i] * ga + (b != NULL ? b[i] * gb : 0.0f);
        }
    }
    gain->gain[0] = target[0];
    gain->gain[1] = target[1];
}

/* RBJ cookbook. mode 0 LP, 1 HP, 2 BP (0 dB peak), 3 peaking EQ. */
static void filter_coefficients(gp100_biquad_coefficients_t *out, float mode, float frequency, float q, float gain_db)
{
    const float f = clampf(frequency, 20.0f, 0.45f * FXB_SAMPLE_RATE);
    const float w0 = FXB_TWO_PI * f / FXB_SAMPLE_RATE;
    const float c = cosf(w0);
    const float alpha = sinf(w0) / (2.0f * q);
    float b0, b1, b2, a0, a1, a2;

    if (mode >= 2.5f) {
        const float amp = powf(10.0f, gain_db / 40.0f);
        b0 = 1.0f + alpha * amp; b1 = -2.0f * c; b2 = 1.0f - alpha * amp;
        a0 = 1.0f + alpha / amp; a1 = -2.0f * c; a2 = 1.0f - alpha / amp;
    } else if (mode >= 1.5f) {
        b0 = alpha; b1 = 0.0f; b2 = -alpha;
        a0 = 1.0f + alpha; a1 = -2.0f * c; a2 = 1.0f - alpha;
    } else if (mode >= 0.5f) {
        b0 = (1.0f + c) * 0.5f; b1 = -(1.0f + c); b2 = b0;
        a0 = 1.0f + alpha; a1 = -2.0f * c; a2 = 1.0f - alpha;
    } else {
        b0 = (1.0f - c) * 0.5f; b1 = 1.0f - c; b2 = b0;
        a0 = 1.0f + alpha; a1 = -2.0f * c; a2 = 1.0f - alpha;
    }
    *out = (gp100_biquad_coefficients_t){b0 / a0, b1 / a0, b2 / a0, 1.0f, a1 / a0, a2 / a0};
}

static void run_filter(gp100_fxb_filter_state_t *filter, const float *param, const float *in, const float *control,
                       float *out, size_t frames)
{
    if (out != in) memcpy(out, in, frames * 2u * sizeof(float));
    for (size_t start = 0u; start < frames; start += FXB_SUB) {
        const size_t n = frames - start < FXB_SUB ? frames - start : FXB_SUB;
        const float frequency = control != NULL && param[4] != 0.0f
            ? param[1] * exp2f(param[4] * control[start]) : param[1];
        const float key[4] = {param[0], frequency, param[2], param[3]};

        if (!filter->valid || memcmp(key, filter->key, sizeof(key)) != 0) {
            filter_coefficients(&filter->coefficients, key[0], key[1], key[2], key[3]);
            memcpy(filter->key, key, sizeof(key));
            filter->valid = true;
        }
        gp100_stereo_biquad_process(&filter->stage, &filter->coefficients, out + 2u * start, n);
    }
}

static void run_env(gp100_fxb_env_state_t *env, const float *param, const float *before, const float *in, float *out, size_t frames)
{
    const float attack = 1.0f - expf(-1.0f / (param[0] * 0.001f * FXB_SAMPLE_RATE));
    const float release = 1.0f - expf(-1.0f / (param[1] * 0.001f * FXB_SAMPLE_RATE));
    const float gain_step = (param[2] - before[2]) / (float)frames;
    float gain = gain_step == 0.0f ? param[2] : before[2];

    for (size_t f = 0u; f < frames; ++f) {
        const float x = fmaxf(fabsf(in[2u * f]), fabsf(in[2u * f + 1u]));
        env->level += (x - env->level) * (x > env->level ? attack : release);
        gain += gain_step;
        out[f] = clampf(env->level * gain, 0.0f, 1.0f);
    }
}

/* The change per frame that takes a ring's reading to its new time. Nothing recorded yet: at once. */
static float time_glide(float *current, float target, uint32_t filled, size_t frames)
{
    if (filled == 0u) *current = target;
    return gp100_delay_glide(current, target, FXB_TIME_GLIDE, frames);
}

static void run_delay(gp100_fxb_delay_state_t *delay, const float *param, const float *before, const float *in, const float *control,
                      float *out, size_t frames)
{
    const float max_distance = (float)(delay->mask - 1u);
    const float time_target = param[0] * 0.001f * FXB_SAMPLE_RATE;
    const float time_step = time_glide(&delay->time, time_target, delay->filled, frames);
    const float mod_target = param[2] * 0.001f * FXB_SAMPLE_RATE;
    const float mod_step = (mod_target - delay->mod) / (float)frames;
    const float level_step = (param[3] - delay->level) / (float)frames;
    const float feedback_step = (param[1] - before[1]) / (float)frames;
    float feedback = feedback_step == 0.0f ? param[1] : before[1];
    const float damp = 1.0f - 0.95f * param[4];
    const float hp = param[6] > 0.0f ? clampf(FXB_TWO_PI * param[6] / FXB_SAMPLE_RATE, 0.0f, 0.5f) : 0.0f;   /* low cut in the feedback */
    const float spread = param[7];                                                                         /* ping-pong */

    for (size_t f = 0u; f < frames; ++f) {
        const float time = delay->time + time_step * (float)(f + 1u);
        const float distance = clampf(time + (control != NULL ? (delay->mod + mod_step * (float)(f + 1u)) * control[f] : 0.0f),
                                      1.0f, max_distance);
        const uint32_t whole = (uint32_t)distance;
        const float frac = distance - (float)whole;
        const float level = delay->level + level_step * (float)(f + 1u);
        const uint32_t i0 = (delay->write - whole) & delay->mask;
        const uint32_t i1 = (delay->write - whole - 1u) & delay->mask;
        const bool have0 = whole <= delay->filled;          /* not yet written: the memory holds anything (even NaN), so select, never multiply by 0 */
        const bool have1 = whole + 1u <= delay->filled;
        float *slot = delay->line + 2u * delay->write;
        const float x0 = in[2u * f], x1 = in[2u * f + 1u];   /* read first: the output may be the same buffer */
        float fb[2];

        feedback += feedback_step;
        for (size_t c = 0u; c < 2u; ++c) {
            const float wet = (have0 ? delay->line[2u * i0 + c] * (1.0f - frac) : 0.0f) +
                              (have1 ? delay->line[2u * i1 + c] * frac : 0.0f);
            delay->damp_state[c] += (wet - delay->damp_state[c]) * damp;
            fb[c] = delay->damp_state[c];
            out[2u * f + c] = wet * level;
        }
        if (hp > 0.0f) {
            for (size_t c = 0u; c < 2u; ++c) {
                delay->hp_lp[c] += (fb[c] - delay->hp_lp[c]) * hp;
                fb[c] -= delay->hp_lp[c];
            }
        }
        if (spread > 0.0f) {                                /* the feedback crosses over; the right side only hears the input through it */
            const float a = fb[0], b = fb[1];
            fb[0] = a + spread * (b - a);
            fb[1] = b + spread * (a - b);
            slot[0] = x0 + feedback * fb[0];
            slot[1] = x1 * (1.0f - spread) + feedback * fb[1];
        } else {
            slot[0] = x0 + feedback * fb[0];
            slot[1] = x1 + feedback * fb[1];
        }
        delay->write = (delay->write + 1u) & delay->mask;
        if (delay->filled <= delay->mask) ++delay->filled;
    }
    delay->time += time_step * (float)frames;
    delay->mod = mod_target;
    delay->level = param[3];
}

/* Rational tanh stand-in: exact +-1 from |x| = 3, smooth, no libm call per sample. */
static float soft_clip(float x)
{
    const float t = clampf(x, -3.0f, 3.0f);
    return t * (27.0f + t * t) / (27.0f + 9.0f * t * t);
}

#define SHAPER_BIAS 0.35f
#define SHAPER_DC_POLE 0.995f
#define SHAPER_DRAWN_POLE 0.999f   /* 7 Hz: keeps the low strings */

/* A drawn curve at phase 0..1, linear between the table's steps. */
static float table_at(const float *table, float phase)
{
    const float at = clampf(phase, 0.0f, 1.0f) * (float)GP100_FXB_CURVE_STEPS;
    const uint32_t i = at >= (float)GP100_FXB_CURVE_STEPS ? GP100_FXB_CURVE_STEPS - 1u : (uint32_t)at;
    return table[i] + (table[i + 1u] - table[i]) * (at - (float)i);
}

/* clampf() with the FPU's own minimum and maximum: compares and branches cost the shaper half its time. */
static inline __attribute__((always_inline)) float within(float x, float limit)
{
    return fminf(fmaxf(x, -limit), limit);
}

static inline __attribute__((always_inline)) float drawn(const float *table, float x)   /* 2 * table_at() - 1 for -1..1 */
{
    const float at = (0.5f + 0.5f * within(x, 1.0f)) * (float)GP100_FXB_CURVE_STEPS;
    uint32_t i = (uint32_t)at;
    if (i > GP100_FXB_CURVE_STEPS - 1u) i = GP100_FXB_CURVE_STEPS - 1u;
    return 2.0f * (table[i] + (table[i + 1u] - table[i]) * (at - (float)i)) - 1.0f;
}

/* The mean of a curve along the line from the driven sample before to this one (three points of it), not the curve at one point: a steep
 * edge no longer jumps from sample to sample, and that was most of the false tones. 12 to 15 dB less of them at 30 dB of drive. */
static inline __attribute__((always_inline)) float mean_of_curve(int curve, const float *table, float before, float now)
{
    const float third = (now - before) * (1.0f / 3.0f), middle = before + 1.5f * third;

    if (curve == 3) return (drawn(table, middle - third) + drawn(table, middle) + drawn(table, middle + third)) * (1.0f / 3.0f);
    if (curve == 1) return (within(middle - third, 1.0f) + within(middle, 1.0f) + within(middle + third, 1.0f)) * (1.0f / 3.0f);
    {   /* soft_clip() three times with one division instead of three */
        const float bias = curve == 2 ? SHAPER_BIAS : 0.0f;
        const float a = within(middle - third + bias, 3.0f), b = within(middle + bias, 3.0f), c = within(middle + third + bias, 3.0f);
        const float aa = a * a, bb = b * b, cc = c * c;
        const float da = 27.0f + 9.0f * aa, db = 27.0f + 9.0f * bb, dc = 27.0f + 9.0f * cc, dbc = db * dc;
        return (a * (27.0f + aa) * dbc + da * (b * (27.0f + bb) * dc + c * (27.0f + cc) * db)) / (3.0f * da * dbc);
    }
}

/* One loop per curve: `curve` is a constant in each. */
static inline __attribute__((always_inline)) void shape(gp100_fxb_shaper_state_t *shaper, int curve, const float *param, const float *table,
                                                        const float *in, const float *control, float *out, size_t frames)
{
    const float drive_target = powf(10.0f, param[1] / 20.0f);
    const float drive_step = (drive_target - shaper->drive) / (float)frames;
    const float level_step = (param[2] - shaper->level) / (float)frames;
    const float pole = curve == 3 ? SHAPER_DRAWN_POLE : SHAPER_DC_POLE;
    const bool modulated = control != NULL && param[3] != 0.0f;
    float extra = 1.0f;

    for (size_t c = 0u; c < 2u; ++c) {
        float last = shaper->last[c], dc_x = shaper->dc_x[c], dc_y = shaper->dc_y[c];

        for (size_t f = 0u; f < frames; ++f) {
            const float level = shaper->level + level_step * (float)(f + 1u);
            float drive = shaper->drive + drive_step * (float)(f + 1u), x, y;

            if (modulated) {
                if (f % FXB_SUB == 0u) extra = powf(10.0f, param[3] * control[f] / 20.0f);
                drive *= extra;
            }
            x = in[2u * f + c] * drive;
            y = mean_of_curve(curve, table, last, x);
            last = x;
            if (curve >= 2) {                               /* remove the DC the bias or a drawn curve makes */
                const float v = y;
                y = v - dc_x + pole * dc_y;
                dc_x = v;
                dc_y = y;
            }
            out[2u * f + c] = y * level;
        }
        shaper->last[c] = last;
        shaper->dc_x[c] = dc_x;
        shaper->dc_y[c] = dc_y;
    }
    shaper->drive = drive_target;
    shaper->level = param[2];
}

static void run_shaper(gp100_fxb_shaper_state_t *shaper, const float *param, const float *table, const float *in,
                       const float *control, float *out, size_t frames)
{
    const int curve = (int)(param[0] + 0.5f);

    if (curve == 3) shape(shaper, 3, param, table, in, control, out, frames);
    else if (curve == 2) shape(shaper, 2, param, table, in, control, out, frames);
    else if (curve == 1) shape(shaper, 1, param, table, in, control, out, frames);
    else shape(shaper, 0, param, table, in, control, out, frames);
}

static void pan_gains(float pan, float *left, float *right)
{
    const float angle = (clampf(pan, -1.0f, 1.0f) + 1.0f) * 0.78539816f;   /* 0..pi/2 */
    *left = fminf(1.0f, 1.41421356f * cosf(angle));
    *right = fminf(1.0f, 1.41421356f * sinf(angle));
}

static void run_pan(gp100_fxb_pan_state_t *state, const float *param, const float *in, const float *control,
                    float *out, size_t frames)
{
    for (size_t start = 0u; start < frames; start += FXB_SUB) {
        const size_t n = frames - start < FXB_SUB ? frames - start : FXB_SUB;
        const float pan = param[0] + (control != NULL ? param[1] * (2.0f * control[start] - 1.0f) : 0.0f);
        float target[2];

        pan_gains(pan, &target[0], &target[1]);
        for (size_t f = 0u; f < n; ++f) {
            const size_t i = 2u * (start + f);
            const float k = (float)(f + 1u) / (float)n;
            out[i] = in[i] * (state->gain[0] + (target[0] - state->gain[0]) * k);
            out[i + 1u] = in[i + 1u] * (state->gain[1] + (target[1] - state->gain[1]) * k);
        }
        state->gain[0] = target[0];
        state->gain[1] = target[1];
    }
}

/* ------------------------------------------------------------------ blocks added before the first release (types 10..21) */

static float db_to_gain(float db)
{
    return powf(10.0f, db / 20.0f);
}

static float ms_to_frames(float ms)
{
    return (float)((double)ms * FXB_FRAMES_PER_MS);   /* exact for whole milliseconds, unlike ms * 0.001f * 44100.0f */
}

static float coefficient_ms(float ms)
{
    return 1.0f - expf(-1.0f / (ms * 0.001f * FXB_SAMPLE_RATE));
}

/* A reading of a ring `distance` frames back, linear interpolation; frames not written yet read as 0. */
static float ring_read(const float *line, uint32_t mask, uint32_t write, uint32_t filled, float distance, size_t channel)
{
    const uint32_t whole = (uint32_t)distance;
    const float frac = distance - (float)whole;
    const uint32_t i0 = (write - whole) & mask;
    const uint32_t i1 = (write - whole - 1u) & mask;

    return (whole <= filled ? line[2u * i0 + channel] * (1.0f - frac) : 0.0f) +
           (whole + 1u <= filled ? line[2u * i1 + channel] * frac : 0.0f);
}

static void run_allpass(gp100_fxb_allpass_state_t *state, const float *param, const float *before, const float *in, const float *control,
                        float *out, size_t frames)
{
    const unsigned stages = (unsigned)clampf(param[0] + 0.5f, 2.0f, 12.0f);
    const float feedback_step = (param[3] - before[3]) / (float)frames;
    float feedback = feedback_step == 0.0f ? param[3] : before[3];

    for (size_t start = 0u; start < frames; start += FXB_SUB) {
        const size_t n = frames - start < FXB_SUB ? frames - start : FXB_SUB;
        const float frequency = clampf(control != NULL && param[2] != 0.0f ? param[1] * exp2f(param[2] * control[start])
                                                                            : param[1], 20.0f, 0.45f * FXB_SAMPLE_RATE);
        const float t = tanf(3.14159265f * frequency / FXB_SAMPLE_RATE);
        const float a = (t - 1.0f) / (t + 1.0f);

        for (size_t f = start; f < start + n; ++f) {
            feedback += feedback_step;
            for (size_t c = 0u; c < 2u; ++c) {
                float x = in[2u * f + c] + feedback * state->fb[c];
                for (unsigned s = 0u; s < stages; ++s) {
                    const float y = a * x + state->z[s][c];
                    state->z[s][c] = x - a * y;
                    x = y;
                }
                state->fb[c] = x;
                out[2u * f + c] = x;
            }
        }
    }
}

static void run_diffuse(gp100_fxb_diffuse_state_t *state, const float *param, const float *before, const float *in, const float *control,
                        float *out, size_t frames)
{
    const float max_distance = (float)(state->mask - 1u);
    const float base = param[0] * 0.001f * FXB_SAMPLE_RATE;
    const uint32_t length = (uint32_t)clampf(base + 0.5f, 1.0f, max_distance);
    const float g_step = (param[1] - before[1]) / (float)frames;
    float g = g_step == 0.0f ? param[1] : before[1];
    const float mod_target = control != NULL ? param[2] * 0.001f * FXB_SAMPLE_RATE : 0.0f;
    const float mod_step = (mod_target - state->mod) / (float)frames;
    const bool modulated = mod_target > 0.0f || state->mod > 0.0f;
    const float time_step = time_glide(&state->time, modulated ? base : (float)length, state->filled, frames);

    if (!modulated && time_step == 0.0f && g_step == 0.0f) {
        for (size_t f = 0u; f < frames; ++f) {
            const uint32_t i = (state->write - length) & state->mask;
            const bool have = length <= state->filled;
            float *slot = state->line + 2u * state->write;

            for (size_t c = 0u; c < 2u; ++c) {
                const float old = have ? state->line[2u * i + c] : 0.0f;
                const float w = in[2u * f + c] + g * old;
                slot[c] = w;
                out[2u * f + c] = old - g * w;
            }
            state->write = (state->write + 1u) & state->mask;
            if (state->filled <= state->mask) ++state->filled;
        }
        return;
    }
    {   /* a control input moves the read point (up to `mod` ms longer): subtle drift, no pitched ringing. Or the time glides to a new one. */
        for (size_t f = 0u; f < frames; ++f) {
            const float time = state->time + time_step * (float)(f + 1u);
            const float drift = modulated && control != NULL ? (state->mod + mod_step * (float)(f + 1u)) * control[f] : 0.0f;
            const float distance = clampf(time + drift, 1.0f, max_distance);
            const uint32_t whole = (uint32_t)distance;
            const float frac = distance - (float)whole;
            const uint32_t i0 = (state->write - whole) & state->mask;
            const uint32_t i1 = (state->write - whole - 1u) & state->mask;
            const bool have0 = whole <= state->filled;
            const bool have1 = whole + 1u <= state->filled;
            float *slot = state->line + 2u * state->write;

            g += g_step;
            for (size_t c = 0u; c < 2u; ++c) {
                const float old = (have0 ? state->line[2u * i0 + c] * (1.0f - frac) : 0.0f) +
                                  (have1 ? state->line[2u * i1 + c] * frac : 0.0f);
                const float w = in[2u * f + c] + g * old;
                slot[c] = w;
                out[2u * f + c] = old - g * w;
            }
            state->write = (state->write + 1u) & state->mask;
            if (state->filled <= state->mask) ++state->filled;
        }
    }
    state->time += time_step * (float)frames;
    state->mod = mod_target;
}

static float poly_blep(float t, float dt)
{
    if (t < dt) { t /= dt; return t + t - t * t - 1.0f; }
    if (t > 1.0f - dt) { t = (t - 1.0f) / dt; return t * t + t + t + 1.0f; }
    return 0.0f;
}

static void run_osc(gp100_fxb_osc_state_t *osc, const float *param, const float *before, const float *control, float *out, size_t frames)
{
    const int wave = (int)(param[0] + 0.5f);
    const float level_step = (param[3] - before[3]) / (float)frames;
    float level = level_step == 0.0f ? param[3] : before[3];

    for (size_t start = 0u; start < frames; start += FXB_SUB) {
        const size_t n = frames - start < FXB_SUB ? frames - start : FXB_SUB;
        const float frequency = clampf(control != NULL && param[2] != 0.0f ? param[1] * exp2f(param[2] * control[start])
                                                                            : param[1], 0.01f, 0.45f * FXB_SAMPLE_RATE);
        const float dt = frequency / FXB_SAMPLE_RATE;

        for (size_t f = start; f < start + n; ++f) {
            const float p = osc->phase;
            float y;
            if (wave == 1) {
                y = 4.0f * fabsf(p - 0.5f) - 1.0f;
            } else if (wave == 2) {
                const float q = p + 0.5f >= 1.0f ? p - 0.5f : p + 0.5f;
                y = (p < 0.5f ? 1.0f : -1.0f) + poly_blep(p, dt) - poly_blep(q, dt);
            } else if (wave == 3) {
                y = 2.0f * p - 1.0f - poly_blep(p, dt);
            } else {
                y = sinf(FXB_TWO_PI * p);
            }
            level += level_step;
            out[2u * f] = out[2u * f + 1u] = y * level;
            osc->phase += dt;
            if (osc->phase >= 1.0f) osc->phase -= 1.0f;
        }
    }
}

static void run_ring(const float *param, const float *before, const float *a, const float *b, float *out, size_t frames)
{
    const float step = (param[0] - before[0]) / (float)(frames * 2u);
    float gain = step == 0.0f ? param[0] : before[0];

    for (size_t i = 0u; i < frames * 2u; ++i) {
        gain += step;
        out[i] = a[i] * b[i] * gain;
    }
}

static float next_random(uint32_t *state)
{
    uint32_t x = *state;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *state = x;
    return (float)(x >> 8) * (1.0f / 16777216.0f);
}

/* S&H (type 14) and STEP (15). `steps` is NULL for S&H; for STEP it holds the sequence. */
static void run_sh(gp100_fxb_sh_state_t *sh, const float *control, const float *steps, unsigned length, float glide_ms,
                   float rate, float depth, float *out, size_t frames)
{
    const float step = rate / FXB_SAMPLE_RATE;
    const float k = glide_ms > 0.05f ? coefficient_ms(glide_ms) : 1.0f;

    for (size_t f = 0u; f < frames; ++f) {
        sh->phase += step;
        if (sh->phase >= 1.0f) {
            sh->phase -= 1.0f;
            if (steps != NULL) {
                sh->index = (sh->index + 1u) % length;
                sh->target = steps[sh->index];
            } else {
                sh->target = (control != NULL ? clampf(control[f], 0.0f, 1.0f) : next_random(&sh->rng)) * depth;
            }
        }
        sh->value += (sh->target - sh->value) * k;
        out[f] = sh->value;
    }
}

static void run_slew(gp100_fxb_slew_state_t *slew, const float *param, const float *in, float *out, size_t frames)
{
    const float rise = coefficient_ms(param[0]);
    const float fall = coefficient_ms(param[1]);

    for (size_t f = 0u; f < frames; ++f) {
        slew->level += (in[f] - slew->level) * (in[f] > slew->level ? rise : fall);
        out[f] = slew->level;
    }
}

static void run_math(const float *param, const float *before, const float *a, const float *b, float *out, size_t frames)
{
    const int op = (int)(param[0] + 0.5f);
    float at[3], step[3];   /* the two scales and the offset */

    for (size_t i = 0u; i < 3u; ++i) {
        step[i] = (param[1u + i] - before[1u + i]) / (float)frames;
        at[i] = step[i] == 0.0f ? param[1u + i] : before[1u + i];
    }
    for (size_t f = 0u; f < frames; ++f) {
        for (size_t i = 0u; i < 3u; ++i) at[i] += step[i];
        const float x = a[f] * at[0];
        float y = x;
        if (b != NULL) {
            const float z = b[f] * at[1];
            y = op == 1 ? x * z : op == 2 ? fminf(x, z) : op == 3 ? fmaxf(x, z) : x + z;
        }
        out[f] = clampf(y + at[2], 0.0f, 1.0f);
    }
}

static void run_comp(gp100_fxb_comp_state_t *comp, const float *param, const float *in, float *out, float *reduction,
                     size_t frames)
{
    const float attack = coefficient_ms(param[2]);
    const float release = coefficient_ms(param[3]);
    const float slope = 1.0f - 1.0f / param[1];
    const float makeup = db_to_gain(param[4]);

    for (size_t start = 0u; start < frames; start += FXB_SUB) {
        const size_t n = frames - start < FXB_SUB ? frames - start : FXB_SUB;
        float over, reduce, target;

        for (size_t f = start; f < start + n; ++f) {
            const float x = fmaxf(fabsf(in[2u * f]), fabsf(in[2u * f + 1u]));
            comp->env += (x - comp->env) * (x > comp->env ? attack : release);
        }
        over = 20.0f * log10f(comp->env + 1e-9f) - param[0];
        reduce = over > 0.0f ? db_to_gain(-over * slope) : 1.0f;   /* linear gain of the reduction alone */
        target = reduce * makeup;
        for (size_t f = 0u; f < n; ++f) {
            const float k = (float)(f + 1u) / (float)n;
            const float g = comp->gain + (target - comp->gain) * k;
            out[2u * (start + f)] = in[2u * (start + f)] * g;
            out[2u * (start + f) + 1u] = in[2u * (start + f) + 1u] * g;
            if (reduction != NULL) reduction[start + f] = 1.0f - g / makeup;
        }
        comp->gain = target;
    }
}

static void run_gate(gp100_fxb_gate_state_t *gate, const float *param, const float *in, float *out, size_t frames)
{
    const float open_level = db_to_gain(param[0]);
    const float close_level = open_level * 0.5f;
    const float floor_gain = param[4] <= -79.5f ? 0.0f : db_to_gain(param[4]);
    const float attack = coefficient_ms(param[1]);
    const float release = coefficient_ms(param[3]);
    const float detect_up = coefficient_ms(0.2f);
    const float detect_down = coefficient_ms(10.0f);
    const uint32_t hold = (uint32_t)(param[2] * 0.001f * FXB_SAMPLE_RATE);

    for (size_t f = 0u; f < frames; ++f) {
        const float x = fmaxf(fabsf(in[2u * f]), fabsf(in[2u * f + 1u]));
        float target;

        gate->env += (x - gate->env) * (x > gate->env ? detect_up : detect_down);
        if (gate->env > open_level) {
            gate->open = true;
            gate->hold = hold;
        } else if (gate->open && gate->env < close_level) {
            if (gate->hold > 0u) --gate->hold; else gate->open = false;
        }
        target = gate->open ? 1.0f : floor_gain;
        gate->gain += (target - gate->gain) * (target > gate->gain ? attack : release);
        out[2u * f] = in[2u * f] * gate->gain;
        out[2u * f + 1u] = in[2u * f + 1u] * gate->gain;
    }
}

static void run_crush(gp100_fxb_crush_state_t *crush, const float *param, const float *in, float *out, size_t frames)
{
    const float levels = exp2f(param[0] - 1.0f);
    const float step = param[1] / FXB_SAMPLE_RATE;

    for (size_t f = 0u; f < frames; ++f) {
        crush->phase += step;
        if (crush->phase >= 1.0f) {
            crush->phase -= 1.0f;
            crush->held[0] = floorf(in[2u * f] * levels + 0.5f) / levels;
            crush->held[1] = floorf(in[2u * f + 1u] * levels + 0.5f) / levels;
        }
        out[2u * f] = crush->held[0];
        out[2u * f + 1u] = crush->held[1];
    }
}

static void run_multitap(gp100_fxb_multitap_state_t *tap, const float *param, const float *in, const float *control,
                         float *out, size_t frames)
{
    const unsigned taps = (unsigned)clampf(param[0] + 0.5f, 1.0f, 4.0f);
    const float max_distance = (float)(tap->mask - 1u);
    const float feedback = param[9];
    const float damp = 1.0f - 0.95f * param[10];
    const float hp = param[11] > 0.0f ? clampf(FXB_TWO_PI * param[11] / FXB_SAMPLE_RATE, 0.0f, 0.5f) : 0.0f;
    float time_step[4], level_step[4];

    for (unsigned t = 0u; t < taps; ++t) {
        time_step[t] = time_glide(&tap->time[t], ms_to_frames(param[1u + t]), tap->filled, frames);
        level_step[t] = (param[5u + t] - tap->level[t]) / (float)frames;
    }
    for (size_t f = 0u; f < frames; ++f) {
        const float scale = control != NULL ? 0.5f + control[f] : 1.0f;
        float *slot = tap->line + 2u * tap->write;

        for (size_t c = 0u; c < 2u; ++c) {
            float sum = 0.0f, last = 0.0f;
            for (unsigned t = 0u; t < taps; ++t) {
                const float distance = clampf((tap->time[t] + time_step[t] * (float)(f + 1u)) * scale, 1.0f, max_distance);
                last = ring_read(tap->line, tap->mask, tap->write, tap->filled, distance, c);
                sum += last * (tap->level[t] + level_step[t] * (float)(f + 1u));
            }
            tap->damp_state[c] += (last - tap->damp_state[c]) * damp;
            float fb = tap->damp_state[c];
            if (hp > 0.0f) {
                tap->hp_lp[c] += (fb - tap->hp_lp[c]) * hp;
                fb -= tap->hp_lp[c];
            }
            slot[c] = in[2u * f + c] + feedback * fb;
            out[2u * f + c] = sum;
        }
        tap->write = (tap->write + 1u) & tap->mask;
        if (tap->filled <= tap->mask) ++tap->filled;
    }
    for (unsigned t = 0u; t < taps; ++t) {
        tap->time[t] += time_step[t] * (float)frames;
        tap->level[t] = param[5u + t];
    }
}

/* ---- TANK: a small feedback delay network (reverb core) */

static const float TANK_MS[4] = {27.3f, 33.1f, 38.9f, 41.3f};         /* line lengths at size 1 (nearly co-prime in samples) */
static const float TANK_MOD[4] = {1.0f, -1.0f, 0.7f, -0.7f};          /* how far a control input moves each line */
static const uint16_t TANK_DIFF_LEN[4] = {211u, 331u, 157u, 241u};    /* input diffusers: left 211 and 331, right 157 and 241 samples */

static inline float read_lin(const float *buf, uint32_t mask, uint32_t write, float distance)
{
    const uint32_t whole = (uint32_t)distance;
    const float frac = distance - (float)whole;
    const float a = buf[(write - whole) & mask];
    const float b = buf[(write - whole - 1u) & mask];
    return a + (b - a) * frac;
}

static void run_tank(gp100_fxb_tank_state_t *t, const float *param, const float *in, const float *control, float *out, size_t frames)
{
    const float size_target = param[0];
    const float size_step = (size_target - t->size) / (float)frames;
    const float decay = param[1];
    const float damp = 1.0f - 0.95f * param[2];
    /* With shimmer on, at least 5 Hz: without a low cut DC and rumble pile up through the shifter until the line clamp. */
    const float lowcut = param[5] > 0.0f ? fmaxf(param[3], 5.0f) : param[3];
    const float hp = lowcut > 0.0f ? clampf(FXB_TWO_PI * lowcut / FXB_SAMPLE_RATE, 0.0f, 0.5f) : 0.0f;
    const float mod_frames = param[4] * 0.001f * FXB_SAMPLE_RATE;
    /* Near unison the shimmer is not shifted away from itself, only added feedback: keep the loop gain below 1. It adds
     * at most sqrt(2) x shimmer to the decay. */
    const float shimmer = fabsf(param[6]) < 1.0f ? fminf(param[5] * 0.35f, 0.7f * (1.0f - decay)) : param[5] * 0.35f;
    const float ratio = powf(2.0f, param[6] / 12.0f);
    const float phase_step = (1.0f - ratio) / 2048.0f;                    /* the pitch shifter reads a 2048-sample window */
    const float level_step = (param[7] - t->level) / (float)frames;
    const float freeze_target = param[8] > 0.5f ? 1.0f : 0.0f;
    const uint32_t lmask = GP100_FXB_TANK_LINE - 1u, dmask = GP100_FXB_TANK_DIFF - 1u, smask = GP100_FXB_TANK_SHIFT - 1u;

    for (size_t f = 0u; f < frames; ++f) {
        const float size = t->size + size_step * (float)(f + 1u);
        const float level = t->level + level_step * (float)(f + 1u);
        float cv = control != NULL ? control[f] : 0.0f;
        float y[4], fb[4], inject[4];
        float hold, live;

        t->freeze += clampf(freeze_target - t->freeze, -1.0f / 2205.0f, 1.0f / 2205.0f);   /* 50 ms */
        hold = t->freeze;
        live = 1.0f - hold;
        cv *= live;
        float diffused[2];

        for (unsigned side = 0u; side < 2u; ++side) {                       /* two Schroeder all-passes per side */
            float x = in[2u * f + side];
            for (unsigned k = 0u; k < 2u; ++k) {
                float *buf = t->diff + (side * 2u + k) * GP100_FXB_TANK_DIFF;
                const uint32_t len = TANK_DIFF_LEN[side * 2u + k];
                const float old = buf[(t->dwrite - len) & dmask];
                const float w = x + 0.6f * old;
                buf[t->dwrite & dmask] = w;
                x = old - 0.6f * w;
            }
            diffused[side] = x;
        }
        for (unsigned i = 0u; i < 4u; ++i) {
            float distance = clampf(TANK_MS[i] * 0.001f * FXB_SAMPLE_RATE * size + mod_frames * cv * TANK_MOD[i], 2.0f,
                                    (float)(GP100_FXB_TANK_LINE - 4u));
            if (hold > 0.0f) distance -= hold * (distance - floorf(distance));   /* whole frames: reading between two would dull the held tail */
            y[i] = read_lin(t->line + i * GP100_FXB_TANK_LINE, lmask, t->write, distance);
            t->damp_state[i] += (y[i] - t->damp_state[i]) * damp;
            fb[i] = t->damp_state[i];
            if (hp > 0.0f) {
                t->hp_lp[i] += (fb[i] - t->hp_lp[i]) * hp;
                fb[i] -= t->hp_lp[i];
            }
            if (hold > 0.0f) fb[i] += hold * (y[i] - fb[i]);
        }
        {   /* Hadamard mix (orthogonal: it keeps the energy), then the decay */
            const float a = fb[0] + fb[1], b = fb[0] - fb[1], c = fb[2] + fb[3], d = fb[2] - fb[3];
            const float g = 0.5f * (hold > 0.0f ? decay + hold * (1.0f - decay) : decay);
            fb[0] = g * (a + c);
            fb[1] = g * (b + d);
            fb[2] = g * (a - c);
            fb[3] = g * (b - d);
        }
        {   /* the shimmer: the previous output, pitch shifted by two crossfaded read points, goes back into every line */
            float p1 = t->phase, p2 = t->phase + 0.5f;
            float s = 0.0f;
            if (p2 >= 1.0f) p2 -= 1.0f;
            t->shift[t->swrite & smask] = t->mono;
            if (shimmer > 0.0f) {
                const float w1 = sinf(3.14159265f * p1), w2 = sinf(3.14159265f * p2);
                s = read_lin(t->shift, smask, t->swrite, 1.0f + p1 * 2048.0f) * w1 * w1 +
                    read_lin(t->shift, smask, t->swrite, 1.0f + p2 * 2048.0f) * w2 * w2;
            }
            t->phase += phase_step;
            t->phase -= floorf(t->phase);
            t->swrite = (t->swrite + 1u) & smask;
            inject[0] = 0.5f * diffused[0] + shimmer * s;
            inject[1] = 0.5f * diffused[1] + shimmer * s;
            inject[2] = -0.5f * diffused[1] + shimmer * s;
            inject[3] = -0.5f * diffused[0] + shimmer * s;
            if (hold > 0.0f) {
                for (unsigned i = 0u; i < 4u; ++i) inject[i] *= live;
            }
        }
        for (unsigned i = 0u; i < 4u; ++i) {
            t->line[i * GP100_FXB_TANK_LINE + (t->write & lmask)] = clampf(inject[i] + fb[i], -8.0f, 8.0f);
        }
        {
            const float left = 0.5f * (y[0] - y[1] + y[2] - y[3]);
            const float right = 0.5f * (y[0] + y[1] - y[2] - y[3]);
            t->mono = 0.5f * (left + right);
            out[2u * f] = left * level;
            out[2u * f + 1u] = right * level;
        }
        t->write = (t->write + 1u) & lmask;
        t->dwrite = (t->dwrite + 1u) & dmask;
    }
    t->size = size_target;
    t->level = param[7];
}

/* ---- CURVE: a drawn curve as a control signal */

/* True on the first frame of a new note: a fast envelope jumps well above a slow one. */
static bool new_note(gp100_fxb_curve_state_t *s, float x, float threshold, float down, float follow)
{
    s->fast = x > s->fast ? s->fast + (x - s->fast) * 0.05f : s->fast * down;   /* about 0.5 ms up, 30 ms down (rides over a low E) */
    s->slow += (s->fast - s->slow) * follow;                                     /* about 40 ms */
    if (s->wait > 0u) {
        --s->wait;
    } else if (!s->armed) {
        s->armed = s->fast < s->slow * 1.25f || s->fast < threshold * 0.5f;
    } else if (s->fast > threshold && s->fast > s->slow * 1.6f) {
        s->armed = false;
        s->wait = 2646u;   /* 60 ms */
        return true;
    }
    return false;
}

static void run_curve(gp100_fxb_curve_state_t *s, const float *param, const float *table, const float *in, const float *control,
                      float *out, float *inverse, size_t frames)
{
    const bool once = param[3] > 0.5f;
    const bool modulated = control != NULL && param[6] != 0.0f;
    const float depth_step = (param[1] - s->depth) / (float)frames;
    const float k = param[4] > 0.05f ? coefficient_ms(param[4]) : 1.0f;
    const float threshold = db_to_gain(param[5]);
    const float down = 1.0f - coefficient_ms(30.0f), follow = coefficient_ms(40.0f);
    float step = param[0] / FXB_SAMPLE_RATE;

    for (size_t f = 0u; f < frames; ++f) {
        const float depth = s->depth + depth_step * (float)(f + 1u);
        float value;

        if (modulated && f % FXB_SUB == 0u) step = param[0] * exp2f(param[6] * control[f]) / FXB_SAMPLE_RATE;
        if (in != NULL && new_note(s, fmaxf(fabsf(in[2u * f]), fabsf(in[2u * f + 1u])), threshold, down, follow)) {
            s->phase = 0.0f;
            s->resting = false;
        }
        s->value += (table_at(table, once && s->resting ? 1.0f : s->phase) - s->value) * k;
        value = depth * s->value;
        if (!s->resting || !once) {
            s->phase += step;
            if (s->phase >= 1.0f) {
                s->phase = once ? 1.0f : s->phase - floorf(s->phase);
                s->resting = once;
            }
        }
        if (out != NULL) out[f] = value;
        if (inverse != NULL) inverse[f] = depth - value;
    }
    s->depth = param[1];
}

/* ---- PITCH */

#define PITCH_FADE 320u          /* crossfade between the two read points, frames */
#define PITCH_JUMP_MIN 420u      /* how far a read point jumps: the best match in MIN..MIN + SPAN (a low E is 535 frames long) */
#define PITCH_JUMP_SPAN 560u
#define PITCH_FAR 1000.0f        /* shifting down: jump when the read point is this far behind */
#define PITCH_MASK (GP100_FXB_PITCH_RING - 1u)
#define PITCH_COARSE_MASK (GP100_FXB_PITCH_COARSE - 1u)

#define PITCH_PLACES (PITCH_JUMP_SPAN / 4u)

/* Where to go on reading: the audio just before the read point is compared with the audio before every possible place, one place per
 * frame (all at once would be a load peak), on the quarter-rate copy. */
static void pitch_search(gp100_fxb_pitch_state_t *s)
{
    const uint32_t jump = PITCH_JUMP_MIN + 4u * s->tried++;
    const uint32_t here = s->from / 4u;
    const uint32_t there = s->direction > 0 ? here - jump / 4u : here + jump / 4u;
    float sum = 0.0f;

    for (uint32_t i = 0u; i < 28u * 4u && sum < s->least; i += 16u) {
        for (uint32_t k = i; k < i + 16u; k += 4u) {
            sum += fabsf(s->coarse[(here - k) & PITCH_COARSE_MASK] - s->coarse[(there - k) & PITCH_COARSE_MASK]);
        }
    }
    if (sum < s->least) { s->least = sum; s->best = jump; }
}

/* The search is done: the exact frame around its best place. */
static float pitch_refine(const gp100_fxb_pitch_state_t *s)
{
    uint32_t best = s->best;
    float least = INFINITY;

    for (uint32_t jump = s->best - 3u; jump <= s->best + 3u; ++jump) {
        const uint32_t there = s->direction > 0 ? s->from - jump : s->from + jump;
        float sum = 0.0f;
        for (uint32_t i = 0u; i < 24u * 19u && sum < least; i += 19u) {
            const float *x = s->line + 2u * ((s->from - i) & PITCH_MASK), *y = s->line + 2u * ((there - i) & PITCH_MASK);
            sum += fabsf(x[0] + x[1] - y[0] - y[1]);
        }
        if (sum < least) { least = sum; best = jump; }
    }
    return s->distance + (float)s->direction * (float)best;
}

/* Both channels `distance` frames behind the newest. */
static inline void pitch_read(const gp100_fxb_pitch_state_t *s, float distance, float *left, float *right)
{
    const float at = clampf(distance, 0.0f, (float)(GP100_FXB_PITCH_RING - 2u));
    const uint32_t whole = (uint32_t)at;
    const float frac = at - (float)whole;
    const float *a = s->line + 2u * ((s->write - 1u - whole) & PITCH_MASK);
    const float *b = s->line + 2u * ((s->write - 2u - whole) & PITCH_MASK);

    *left = a[0] + (b[0] - a[0]) * frac;
    *right = a[1] + (b[1] - a[1]) * frac;
}

static void run_pitch(gp100_fxb_pitch_state_t *s, const float *param, const float *in, const float *control, float *out, size_t frames)
{
    const float base = param[0] + 0.01f * param[1];
    const float level_step = (param[2] - s->level) / (float)frames;
    float move = 0.0f;   /* how much the read point's distance changes per frame */

    for (size_t f = 0u; f < frames; ++f) {
        const float level = s->level + level_step * (float)(f + 1u);
        float *slot = s->line + 2u * (s->write & PITCH_MASK);
        float left, right;

        if (f == 0u || (control != NULL && f % FXB_SUB == 0u)) {
            move = 1.0f - exp2f(clampf(base + (control != NULL ? param[3] * control[f] : 0.0f), -24.0f, 12.0f) / 12.0f);
        }
        slot[0] = in[2u * f];
        slot[1] = in[2u * f + 1u];
        s->sum += slot[0] + slot[1];
        if ((++s->write & 3u) == 0u) {
            s->coarse[(s->write / 4u - 1u) & PITCH_COARSE_MASK] = s->sum;
            s->sum = 0.0f;
        }
        if (s->fade == 0u) {
            const int wanted = move < 0.0f && s->distance < (float)(PITCH_FADE + PITCH_PLACES) * -move + 2.0f ? 1
                : move > 0.0f && s->distance > PITCH_FAR ? -1 : 0;
            if (wanted != s->direction) {          /* begin, or the pitch turned round meanwhile */
                s->direction = wanted;
                s->from = s->write - 1u - (uint32_t)s->distance;
                s->tried = 0u;
                s->best = PITCH_JUMP_MIN;
                s->least = INFINITY;
            }
            if (s->direction != 0) pitch_search(s);
            if (s->tried >= PITCH_PLACES) {
                s->next = pitch_refine(s);
                s->fade = PITCH_FADE;
                s->direction = 0;
                s->tried = 0u;
            }
        }
        pitch_read(s, s->distance, &left, &right);
        s->distance += move;
        if (s->fade != 0u) {
            const float k = 1.0f - (float)s->fade * (1.0f / (float)PITCH_FADE);
            float l, r;
            pitch_read(s, s->next, &l, &r);
            left += (l - left) * k;
            right += (r - right) * k;
            s->next += move;
            if (--s->fade == 0u) s->distance = s->next;
        }
        out[2u * f] = left * level;
        out[2u * f + 1u] = right * level;
    }
    s->level = param[2];
}

/* ---- STUTTER */

/* Frame `ago` before the hold began; what was not recorded yet is silence. */
static float stutter_read(const gp100_fxb_stutter_state_t *s, uint32_t ago, size_t channel)
{
    return ago <= s->have ? s->line[2u * ((s->start - ago) & s->mask) + channel] : 0.0f;
}

static void run_stutter(gp100_fxb_stutter_state_t *s, const float *param, const float *in, const float *control, float *out, size_t frames)
{
    const bool reverse = param[3] > 0.5f;

    for (size_t f = 0u; f < frames; ++f) {
        const bool hold = param[2] > 0.5f || (control != NULL && control[f] > 0.5f);
        const float x[2] = {in[2u * f], in[2u * f + 1u]};
        bool record = true;

        if (hold && s->mix <= 0.0f) {   /* begin: the piece is what was just played */
            s->length = (uint32_t)clampf(param[0] * 0.001f * FXB_SAMPLE_RATE, 64.0f, (float)(s->mask - 1u - GP100_FXB_STUTTER_FADE));
            s->fade = s->length / 4u < GP100_FXB_STUTTER_FADE ? s->length / 4u : GP100_FXB_STUTTER_FADE;
            s->start = s->write;
            s->have = s->filled;
            s->position = 0u;
            s->held = 0u;
        }
        s->mix = clampf(s->mix + (hold ? 1.0f : -1.0f) / (float)GP100_FXB_STUTTER_FADE, 0.0f, 1.0f);
        if (s->mix > 0.0f) {
            const uint32_t p = reverse ? s->length - 1u - s->position : s->position;
            const uint32_t into = p + s->fade >= s->length ? p + s->fade - s->length + 1u : 0u;   /* the end blends into what came before the start */
            const float k = (float)into / (float)(s->fade + 1u);

            for (size_t c = 0u; c < 2u; ++c) {
                float piece = stutter_read(s, s->length - p, c);
                if (into != 0u) piece += (stutter_read(s, s->length + s->fade + 1u - into, c) - piece) * k;
                out[2u * f + c] = x[c] + (piece - x[c]) * s->mix;
            }
            if (++s->position >= s->length) s->position = 0u;
            if (++s->held + s->length + s->fade + 1u > s->mask) {   /* recording on would overwrite the piece */
                record = false;
                s->gap = true;
                --s->held;
            }
        } else {
            out[2u * f] = x[0];
            out[2u * f + 1u] = x[1];
            if (s->gap) {
                s->gap = false;
                s->filled = 0u;
            }
        }
        if (record) {
            s->line[2u * s->write] = x[0];
            s->line[2u * s->write + 1u] = x[1];
            s->write = (s->write + 1u) & s->mask;
            if (s->filled <= s->mask) ++s->filled;
        }
    }
}

/* ------------------------------------------------------------------ engine */

__attribute__((cold)) static void reset_blocks(gp100_fx_builder_t *builder, uint8_t *memory)
{
    const gp100_fxb_recipe_t *recipe = &builder->recipe;
    float *ring;

    memset(builder->state, 0, sizeof(builder->state));
    for (size_t b = 0u; b < recipe->block_count; ++b) {
        gp100_fxb_block_state_t *state = &builder->state[b];
        const float *param = builder->param[b];
        const uint32_t frames = builder->ring_frames[b];
        ring = (float *)(void *)memory;
        memory += (size_t)frames * 8u;
        switch (recipe->block[b].type) {
        case GP100_FXB_SPLIT: split_coefficients(&state->split, param[0]); break;
        case GP100_FXB_LFO: state->lfo.depth = param[1]; break;
        case GP100_FXB_VCA:
        case GP100_FXB_MIX:
            state->gain.gain[0] = param[0];
            state->gain.gain[1] = param[1];
            break;
        case GP100_FXB_DELAY:
            state->delay.line = ring;
            state->delay.mask = frames - 1u;
            state->delay.mod = param[2] * 0.001f * FXB_SAMPLE_RATE;
            state->delay.level = param[3];
            break;
        case GP100_FXB_SHAPER:
            state->shaper.drive = powf(10.0f, param[1] / 20.0f);
            state->shaper.level = param[2];
            state->shaper.dc_x[0] = state->shaper.dc_x[1] = param[0] >= 2.5f
                ? 2.0f * table_at(builder->table[builder->table_of[b]], 0.5f) - 1.0f : soft_clip(SHAPER_BIAS);
            break;
        case GP100_FXB_PAN:
            pan_gains(param[0], &state->pan.gain[0], &state->pan.gain[1]);
            break;
        case GP100_FXB_DIFFUSE:
            state->diffuse.line = ring;
            state->diffuse.mask = frames - 1u;
            state->diffuse.mod = recipe->block[b].in[1] != GP100_FXB_NO_BUFFER ? param[2] * 0.001f * FXB_SAMPLE_RATE : 0.0f;
            break;
        case GP100_FXB_SH:
            state->sh.rng = UINT32_C(0x2545f491) + b;
            state->sh.phase = 1.0f;   /* the first sample is taken at once */
            break;
        case GP100_FXB_STEP:
            state->sh.phase = 1.0f;
            state->sh.index = (unsigned)clampf(param[2] + 0.5f, 1.0f, 8.0f) - 1u;   /* the first tick plays step 1 */
            break;
        case GP100_FXB_CURVE:
            state->curve.depth = param[1];
            state->curve.armed = true;
            state->curve.resting = param[3] > 0.5f && recipe->block[b].in[0] != GP100_FXB_NO_BUFFER;   /* "once" waits for a note */
            state->curve.value = table_at(builder->table[builder->table_of[b]], state->curve.resting ? 1.0f : 0.0f);
            break;
        case GP100_FXB_PITCH:
            memset(ring, 0, (size_t)frames * 8u);
            state->pitch.line = ring;
            state->pitch.coarse = ring + 2u * GP100_FXB_PITCH_RING;
            state->pitch.distance = (float)PITCH_JUMP_MIN;
            state->pitch.level = param[2];
            break;
        case GP100_FXB_STUTTER:
            state->stutter.line = ring;
            state->stutter.mask = frames - 1u;
            break;
        case GP100_FXB_COMP: state->comp.gain = db_to_gain(param[4]); break;
        case GP100_FXB_GATE: state->gate.gain = param[4] <= -79.5f ? 0.0f : db_to_gain(param[4]); break;
        case GP100_FXB_TANK:
            memset(ring, 0, (size_t)frames * 8u);                          /* the tank reads before it has written: start from silence */
            state->tank.line = ring;
            state->tank.diff = ring + 4u * GP100_FXB_TANK_LINE;
            state->tank.shift = state->tank.diff + 4u * GP100_FXB_TANK_DIFF;
            state->tank.size = param[0];
            state->tank.level = param[7];
            break;
        case GP100_FXB_MULTITAP:
            state->multitap.line = ring;
            state->multitap.mask = frames - 1u;
            for (size_t t = 0u; t < 4u; ++t) {
                state->multitap.level[t] = param[5u + t];
            }
            break;
        default: break;
        }
    }
}

__attribute__((cold)) bool gp100_fx_builder_reset(gp100_fx_builder_t *builder, const gp100_fxb_recipe_t *recipe,
                            const float *controls, void *memory, size_t memory_bytes)
{
    if (builder == NULL) return false;
    if (!gp100_fxb_recipe_valid(recipe) || gp100_fxb_recipe_memory(recipe) > memory_bytes ||
        (gp100_fxb_recipe_memory(recipe) != 0u && (memory == NULL || ((uintptr_t)memory & 3u) != 0u))) {
        builder->configured = false;
        return false;
    }
    {   /* everything but the recipe is cleared, so a recipe parsed into the builder itself needs no copy (it is 3 KB) */
        uint8_t *bytes = (uint8_t *)(void *)builder;
        const size_t from = offsetof(gp100_fx_builder_t, recipe), to = from + sizeof(builder->recipe);
        const float bpm = builder->bpm;
        memset(bytes, 0, from);
        memset(bytes + to, 0, sizeof(*builder) - to);
        builder->bpm = bpm > 1.0f ? bpm : GP100_FXB_DEFAULT_BPM;
        if (recipe != &builder->recipe) builder->recipe = *recipe;
    }
    for (size_t b = 0u; b < recipe->block_count; ++b) builder->ring_frames[b] = (uint32_t)gp100_fxb_ring_frames(recipe, b);
    memset(builder->table_of, (int)GP100_FXB_MAX_CURVES, sizeof(builder->table_of));   /* nothing drawn: a straight line */
    for (size_t i = 0u; i <= GP100_FXB_CURVE_STEPS; ++i) {
        const float x = (float)i / (float)GP100_FXB_CURVE_STEPS;
        for (size_t k = 0u; k < builder->recipe.curve_count; ++k) builder->table[k][i] = gp100_fxb_points_at(&builder->recipe.curve[k], x);
        builder->table[GP100_FXB_MAX_CURVES][i] = x;
    }
    for (size_t k = 0u; k < builder->recipe.curve_count; ++k) builder->table_of[builder->recipe.curve[k].block] = (uint8_t)k;
    apply_controls(builder, controls);
    resolve_sync(builder);
    memcpy(builder->before, builder->param, sizeof(builder->before));
    builder->knobs_jump = true;
    builder->memory = memory;
    reset_blocks(builder, memory);
    builder->configured = true;
    return true;
}

void gp100_fx_builder_restart(gp100_fx_builder_t *builder)
{
    if (builder != NULL && builder->configured) reset_blocks(builder, builder->memory);
}

gp100_fxb_status_t gp100_fx_builder_reset_blob(gp100_fx_builder_t *builder, const uint8_t *blob, size_t length,
                                               const float *controls, void *memory, size_t memory_bytes)
{
    gp100_fxb_status_t status;

    if (builder == NULL) return GP100_FXB_ERR_INVALID;
    status = gp100_fxb_parse(blob, length, &builder->recipe);
    if (status != GP100_FXB_OK) {
        builder->configured = false;
        return status;
    }
    if (!gp100_fx_builder_reset(builder, &builder->recipe, controls, memory, memory_bytes)) return GP100_FXB_ERR_INVALID;
    return GP100_FXB_OK;
}

static void run_chunk(gp100_fx_builder_t *builder, float *audio, size_t frames)
{
    const gp100_fxb_recipe_t *recipe = &builder->recipe;
    float *buffer[GP100_FXB_MAX_BUFFERS];

    buffer[0] = audio;
    for (size_t i = 1u; i < GP100_FXB_MAX_BUFFERS; ++i) buffer[i] = builder->buffer[i];

#define BUF(index) ((index) == GP100_FXB_NO_BUFFER ? NULL : buffer[(index)])
    for (size_t b = 0u; b < recipe->block_count; ++b) {
        const gp100_fxb_block_t *block = &recipe->block[b];
        gp100_fxb_block_state_t *state = &builder->state[b];
        const float *param = builder->param[b], *before = builder->before[b];

        switch (block->type) {
        case GP100_FXB_SPLIT:
            run_split(&state->split, param[0], BUF(block->in[0]), BUF(block->out[0]), BUF(block->out[1]), frames);
            break;
        case GP100_FXB_LFO:
            run_lfo(&state->lfo, param, BUF(block->in[0]), BUF(block->out[0]), BUF(block->out[1]), frames);
            break;
        case GP100_FXB_VCA:
            run_vca(&state->gain, param[0], BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_MIX:
            run_mix(&state->gain, param, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_FILTER:
            run_filter(&state->filter, param, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_ENV:
            run_env(&state->env, param, before, BUF(block->in[0]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_DELAY:
            run_delay(&state->delay, param, before, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_SHAPER:
            run_shaper(&state->shaper, param, builder->table[builder->table_of[b]], BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_PAN:
            run_pan(&state->pan, param, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_ALLPASS:
            run_allpass(&state->allpass, param, before, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_DIFFUSE:
            run_diffuse(&state->diffuse, param, before, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_OSC:
            run_osc(&state->osc, param, before, BUF(block->in[0]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_RING:
            run_ring(param, before, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_SH:
            run_sh(&state->sh, BUF(block->in[0]), NULL, 0u, param[2], param[0], param[3], BUF(block->out[0]), frames);
            break;
        case GP100_FXB_STEP:
            run_sh(&state->sh, NULL, param + 4, (unsigned)clampf(param[2] + 0.5f, 1.0f, 8.0f), param[3], param[0], 1.0f,
                   BUF(block->out[0]), frames);
            break;
        case GP100_FXB_SLEW:
            run_slew(&state->slew, param, BUF(block->in[0]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_MATH:
            run_math(param, before, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_COMP:
            run_comp(&state->comp, param, BUF(block->in[0]), BUF(block->out[0]), BUF(block->out[1]), frames);
            break;
        case GP100_FXB_GATE:
            run_gate(&state->gate, param, BUF(block->in[0]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_CRUSH:
            run_crush(&state->crush, param, BUF(block->in[0]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_TANK:
            run_tank(&state->tank, param, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_CURVE:
            run_curve(&state->curve, param, builder->table[builder->table_of[b]], BUF(block->in[0]), BUF(block->in[1]),
                      BUF(block->out[0]), BUF(block->out[1]), frames);
            break;
        case GP100_FXB_PITCH:
            run_pitch(&state->pitch, param, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_STUTTER:
            run_stutter(&state->stutter, param, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        case GP100_FXB_MULTITAP:
            run_multitap(&state->multitap, param, BUF(block->in[0]), BUF(block->in[1]), BUF(block->out[0]), frames);
            break;
        default:
            break;
        }
    }
#undef BUF
}

/* A NaN or an endless value would stay in the filters and delays of this effect and of every one behind it. */
static bool ran_away(const float *audio, size_t frames)
{
    float energy = 0.0f;

    for (size_t i = 0u; i < frames * 2u; ++i) energy += audio[i] * audio[i];
    return !(energy < RUNAWAY_LEVEL * RUNAWAY_LEVEL);   /* true for NaN */
}

void gp100_fx_builder_set_tempo(gp100_fx_builder_t *builder, float bpm)
{
    if (builder != NULL && isfinite(bpm)) builder->bpm = clampf(bpm, 20.0f, 400.0f);
}

bool gp100_fx_builder_process(gp100_fx_builder_t *builder, const float *controls,
                              float *interleaved_stereo, size_t frame_count, bool enabled)
{
    if (builder == NULL || !builder->configured || (frame_count != 0u && interleaved_stereo == NULL)) {
        return false;
    }
    if (!enabled) {
        builder->knobs_jump = true;
        return true;
    }
    float goal[GP100_FXB_MAX_MAPS];
    bool moving = false, settle = false;
    apply_controls(builder, controls);
    for (size_t k = 0u; k < builder->recipe.map_count; ++k) {
        const gp100_fxb_map_t *map = &builder->recipe.map[k];
        goal[k] = builder->param[map->block][map->param];
        if (builder->knobs_jump) builder->knob[k] = goal[k];
        if (builder->knob[k] != goal[k]) moving = true;
    }
    builder->knobs_jump = false;
    if (!moving) knobs_rest(builder);
    resolve_sync(builder);
    for (size_t start = 0u, frames; start < frame_count; start += frames) {
        const size_t most = moving ? KNOB_FRAMES : GP100_FXB_CHUNK_FRAMES;
        float *audio = interleaved_stereo + start * 2u;

        frames = frame_count - start < most ? frame_count - start : most;
        if (moving) {
            moving = follow_knobs(builder, goal);
            resolve_sync(builder);
            settle = !moving;
        } else if (settle) {
            knobs_rest(builder);
            settle = false;
        }
        if (builder->muted == 0u) {
            run_chunk(builder, audio, frames);
            if (!ran_away(audio, frames)) continue;
            /* the pause keeps a recipe that does it all the time from clearing its rings in every block */
            builder->muted = RUNAWAY_CHUNKS;
            reset_blocks(builder, builder->memory);
        } else {
            --builder->muted;
        }
        for (size_t i = 0u; i < frames * 2u; ++i) audio[i] = 0.0f;
    }
    return true;
}
