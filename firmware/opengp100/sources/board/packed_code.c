/* Unpacks the code that runs from SDRAM and ITCM (packed_code.h). A plain LZMA1 decoder, written for this one stream: the output is
 * its own dictionary, the parameters are fixed, and every distance and length is checked, so a damaged flash ends in `false` and not
 * in a write somewhere else.
 *
 * Built with -fno-tree-loop-distribute-patterns (cmake/firmware.cmake): a call to memcpy or memset would jump into the ITCM, which
 * is what this code fills. */
#include "packed_code.h"

#define LITERAL_POSITIONS 2u        /* lp = 1, lc = 0 */
#define POSITION_STATES 2u          /* pb = 1 */
#define STATES 12u
#define PROBABILITY_ONE 2048u
#define MATCH_MIN 2u

typedef uint16_t probability_t;

/* Inlined, so that range, code and the read pointer stay in registers: 6 % fewer instructions for 600 bytes. */
#define INLINE static inline __attribute__((always_inline))

typedef struct {
    probability_t choice;
    probability_t choice2;
    probability_t low[POSITION_STATES][8];
    probability_t mid[POSITION_STATES][8];
    probability_t high[256];
} length_model_t;

typedef struct {
    probability_t is_match[STATES][POSITION_STATES];
    probability_t is_rep[STATES];
    probability_t is_rep_g0[STATES];
    probability_t is_rep_g1[STATES];
    probability_t is_rep_g2[STATES];
    probability_t is_rep0_long[STATES][POSITION_STATES];
    probability_t slot[4][64];
    probability_t special[128];
    probability_t align[16];
    length_model_t match_length;
    length_model_t rep_length;
    probability_t literal[LITERAL_POSITIONS][0x300];
} model_t;

_Static_assert(sizeof(model_t) <= sizeof(((gp100_packed_code_work_t *)0)->probability), "work memory too small");
_Static_assert(sizeof(gp100_packed_code_header_t) == 20u, "the linker script writes this header");

typedef struct {
    uint32_t range;
    uint32_t code;
    const uint8_t *in;
} range_decoder_t;

#if defined(__ARM_ARCH_7EM__)
/* The SDRAM is cached write-back without allocation on a write. Reading ahead brings the line in, so the bytes that follow are
 * written into the cache and leave it as whole lines. The code region ends far below the end of the SDRAM. */
#define FETCH_LINE(address) ((void)*(const volatile uint8_t *)(address))
#else
#define FETCH_LINE(address) ((void)0)
#endif

INLINE uint32_t bit(range_decoder_t *rc, probability_t *p)
{
    uint32_t probability = *p;
    uint32_t bound;

    if (rc->range < (UINT32_C(1) << 24)) {
        rc->range <<= 8;
        rc->code = (rc->code << 8) | *rc->in++;
    }
    bound = (rc->range >> 11) * probability;
    if (rc->code < bound) {
        rc->range = bound;
        *p = (probability_t)(probability + ((PROBABILITY_ONE - probability) >> 5));
        return 0u;
    }
    rc->range -= bound;
    rc->code -= bound;
    *p = (probability_t)(probability - (probability >> 5));
    return 1u;
}

INLINE uint32_t tree(range_decoder_t *rc, probability_t *p, uint32_t limit)
{
    uint32_t symbol = 1u;

    do {
        symbol = (symbol << 1) | bit(rc, &p[symbol]);
    } while (symbol < limit);
    return symbol - limit;
}

INLINE uint32_t reverse_tree(range_decoder_t *rc, probability_t *p, uint32_t bits)
{
    uint32_t symbol = 1u;
    uint32_t value = 0u;

    for (uint32_t i = 0u; i < bits; ++i) {
        const uint32_t b = bit(rc, &p[symbol]);
        symbol = (symbol << 1) | b;
        value |= b << i;
    }
    return value;
}

INLINE uint32_t length(range_decoder_t *rc, length_model_t *m, uint32_t position_state)
{
    if (bit(rc, &m->choice) == 0u) {
        return MATCH_MIN + tree(rc, m->low[position_state], 8u);
    }
    if (bit(rc, &m->choice2) == 0u) {
        return MATCH_MIN + 8u + tree(rc, m->mid[position_state], 8u);
    }
    return MATCH_MIN + 16u + tree(rc, m->high, 256u);
}

static bool decode(const uint8_t *stream, size_t stream_size, uint8_t *output, size_t size, model_t *m)
{
    const uint8_t *const stream_end = stream + stream_size;
    probability_t *p = (probability_t *)m;
    range_decoder_t rc;
    uint32_t rep0 = 0u, rep1 = 0u, rep2 = 0u, rep3 = 0u;        /* distances minus one */
    uint32_t state = 0u;
    size_t position = 0u;

    if (stream_size < 5u || stream[0] != 0u) {
        return false;
    }
    for (size_t i = 0u; i < sizeof(*m) / sizeof(*p); ++i) {
        p[i] = PROBABILITY_ONE / 2u;
    }
    rc.range = UINT32_MAX;
    rc.code = ((uint32_t)stream[1] << 24) | ((uint32_t)stream[2] << 16) | ((uint32_t)stream[3] << 8) | stream[4];
    rc.in = stream + 5;

    while (position < size) {
        const uint32_t position_state = (uint32_t)position & (POSITION_STATES - 1u);
        uint32_t count;

        /* One round reads at most 22 bytes (GP100_PACKED_CODE_OVERREAD). */
        if (rc.in > stream_end) {
            return false;
        }
        FETCH_LINE(output + position + 32u);
        if (bit(&rc, &m->is_match[state][position_state]) == 0u) {
            probability_t *const literal = m->literal[position & (LITERAL_POSITIONS - 1u)];

            if (state < 7u) {
                output[position++] = (uint8_t)tree(&rc, literal, 0x100u);
                state = state < 4u ? 0u : state - 3u;
            } else {
                /* After a match the byte is coded against the one the match would have continued with. */
                uint32_t matched = output[position - rep0 - 1u];
                uint32_t offset = 0x100u;
                uint32_t symbol = 1u;

                do {
                    uint32_t b;
                    matched <<= 1;
                    b = bit(&rc, &literal[offset + (matched & offset) + symbol]);
                    symbol = (symbol << 1) | b;
                    offset &= b != 0u ? matched : ~matched;
                } while (symbol < 0x100u);
                output[position++] = (uint8_t)symbol;
                state = state < 10u ? state - 3u : state - 6u;
            }
            continue;
        }
        if (bit(&rc, &m->is_rep[state]) == 0u) {
            uint32_t slot;

            rep3 = rep2;
            rep2 = rep1;
            rep1 = rep0;
            count = length(&rc, &m->match_length, position_state);
            state = state < 7u ? 7u : 10u;
            slot = tree(&rc, m->slot[count < 6u ? count - 2u : 3u], 64u);
            if (slot < 4u) {
                rep0 = slot;
            } else {
                uint32_t bits = (slot >> 1) - 1u;

                rep0 = (2u | (slot & 1u)) << bits;
                if (slot < 14u) {
                    /* `special` holds the trees of slots 4 to 13 one behind the other. */
                    rep0 += reverse_tree(&rc, &m->special[rep0 - slot], bits);
                } else {
                    uint32_t direct = 0u;

                    for (bits -= 4u; bits != 0u; --bits) {
                        if (rc.range < (UINT32_C(1) << 24)) {
                            rc.range <<= 8;
                            rc.code = (rc.code << 8) | *rc.in++;
                        }
                        rc.range >>= 1;
                        direct <<= 1;
                        if (rc.code >= rc.range) {
                            rc.code -= rc.range;
                            direct |= 1u;
                        }
                    }
                    rep0 += direct << 4;
                    rep0 += reverse_tree(&rc, m->align, 4u);
                }
            }
        } else {
            if (position == 0u) {
                return false;
            }
            if (bit(&rc, &m->is_rep_g0[state]) == 0u) {
                if (bit(&rc, &m->is_rep0_long[state][position_state]) == 0u) {
                    if (rep0 >= position) {
                        return false;
                    }
                    output[position] = output[position - rep0 - 1u];
                    ++position;
                    state = state < 7u ? 9u : 11u;
                    continue;
                }
            } else {
                uint32_t distance;

                if (bit(&rc, &m->is_rep_g1[state]) == 0u) {
                    distance = rep1;
                } else {
                    if (bit(&rc, &m->is_rep_g2[state]) == 0u) {
                        distance = rep2;
                    } else {
                        distance = rep3;
                        rep3 = rep2;
                    }
                    rep2 = rep1;
                }
                rep1 = rep0;
                rep0 = distance;
            }
            count = length(&rc, &m->rep_length, position_state);
            state = state < 7u ? 8u : 11u;
        }
        /* Also refuses the end marker (distance 0xffffffff): the header says how long the output is. */
        if (rep0 >= position || count > size - position) {
            return false;
        }
        do {
            output[position] = output[position - rep0 - 1u];
            ++position;
        } while (--count != 0u);
    }
    return rc.in <= stream_end;
}

/* Undo xz's ARM Thumb filter: it stores the target of each BL as an absolute address, which repeats more often. */
static void restore_branches(uint8_t *data, size_t size)
{
    for (size_t i = 0u; i + 4u <= size; i += 2u) {
        uint32_t target;

        if ((data[i + 1u] & 0xf8u) != 0xf0u || (data[i + 3u] & 0xf8u) != 0xf8u) {
            continue;
        }
        target = ((uint32_t)(data[i + 1u] & 7u) << 19) | ((uint32_t)data[i] << 11) |
                 ((uint32_t)(data[i + 3u] & 7u) << 8) | data[i + 2u];
        target = ((target << 1) - ((uint32_t)i + 4u)) >> 1;
        data[i + 1u] = (uint8_t)(0xf0u | ((target >> 19) & 7u));
        data[i] = (uint8_t)(target >> 11);
        data[i + 3u] = (uint8_t)(0xf8u | ((target >> 8) & 7u));
        data[i + 2u] = (uint8_t)target;
        i += 2u;
    }
}

uint32_t gp100_packed_code_crc32(const uint8_t *data, size_t size, uint32_t table[256])
{
    uint32_t crc = UINT32_MAX;

    for (uint32_t i = 0u; i < 256u; ++i) {
        uint32_t value = i;
        for (uint32_t k = 0u; k < 8u; ++k) {
            value = (value >> 1) ^ (UINT32_C(0xedb88320) & (0u - (value & 1u)));
        }
        table[i] = value;
    }
    for (size_t i = 0u; i < size; ++i) {
        crc = (crc >> 8) ^ table[(crc ^ data[i]) & 0xffu];
    }
    return ~crc;
}

void gp100_packed_code_copy(uint32_t *destination, const uint32_t *source, size_t bytes)
{
    for (size_t i = 0u; i < bytes / 4u; ++i) {
        destination[i] = source[i];
    }
}

bool gp100_packed_code_unpack(const gp100_packed_code_header_t *header, uint8_t *output, size_t capacity,
                              gp100_packed_code_work_t *work)
{
    size_t size;

    if (header->magic != GP100_PACKED_CODE_MAGIC || header->sdram_size > capacity ||
        header->itcm_size > capacity - header->sdram_size) {
        return false;
    }
    size = (size_t)header->sdram_size + header->itcm_size;
    if (!decode((const uint8_t *)(header + 1), header->packed_size, output, size, (model_t *)(void *)work->probability)) {
        return false;
    }
    restore_branches(output, size);
    return gp100_packed_code_crc32(output, size, work->crc_table) == header->crc32;
}
