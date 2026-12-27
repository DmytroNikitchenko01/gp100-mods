/* Reads a recipe blob and prints what the firmware parser makes of it (cross-check for tests/test_fxbuilder.py). */
#include "audio/effects/builder/fx_builder.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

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

int main(int argc, char **argv)
{
    static uint8_t blob[4096];
    static gp100_fxb_recipe_t r;
    FILE *f = fopen(argv[1], "rb");
    size_t n = f ? fread(blob, 1, sizeof(blob), f) : 0;
    gp100_fxb_status_t s;

    if (f) fclose(f);
    s = gp100_fxb_parse(blob, n, &r);
    if (s != GP100_FXB_OK) { printf("ERR\n"); return 0; }
    printf("OK %s|%s|%u cost=%u mem=%zu blocks=%u controls=%u maps=%u", r.name, r.short_name, r.group, gp100_fxb_recipe_cost(&r),
           gp100_fxb_recipe_memory(&r), r.block_count, r.control_count, r.map_count);
    for (unsigned b = 0; b < r.block_count; ++b) {
        printf(" [%u", r.block[b].type);
        for (unsigned p = 0; p < GP100_FXB_BLOCK_PARAMS; ++p) printf(" %.9g", r.block[b].param[p]);
        printf("]");
    }
    for (unsigned c = 0; c < r.control_count; ++c) {
        if (r.control[c].options == 0) continue;
        printf(" switch%u:%g", c, r.control[c].def);
        for (unsigned o = 0; o < r.control[c].options; ++o) {
            char name[GP100_FXB_OPTION_NAME_MAX + 1];
            printf(",%s", gp100_fxb_option_name(blob, n, c, o, name) ? name : "?");
        }
    }
    for (unsigned k = 0, next = 0; k < r.map_count; ++k) {
        if (r.map[k].curve != GP100_FXB_STEPS) continue;
        printf(" values%u:", k);
        for (unsigned o = 0; o < r.control[r.map[k].control].options; ++o, ++next) {   /* as the engine clamps them */
            const unsigned type = r.block[r.map[k].block].type, param = r.map[k].param;
            float v = r.value[next];
            v = v < GP100_FXB_BLOCK_INFO[type].param[param].min ? GP100_FXB_BLOCK_INFO[type].param[param].min
                : v > GP100_FXB_BLOCK_INFO[type].param[param].max ? GP100_FXB_BLOCK_INFO[type].param[param].max : v;
            printf(" %.9g", v);
        }
    }
    for (unsigned k = 0; k < r.curve_count; ++k) {
        printf(" curve%u", r.curve[k].block);
        for (unsigned p = 0; p < r.curve[k].count; ++p) printf(" %u,%u,%d", r.curve[k].point[p].x, r.curve[k].point[p].y, r.curve[k].point[p].bend);
        printf(" at:");
        for (unsigned i = 0; i <= 20; ++i) printf(" %.5f", gp100_fxb_points_at(&r.curve[k], (float)i / 20.0f));
    }
    printf("\n");
    return 0;
}
