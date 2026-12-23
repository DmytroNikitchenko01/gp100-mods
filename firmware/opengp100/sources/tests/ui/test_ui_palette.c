#include "storage/preset_record.h"
#include "ui/ui_palette.h"

#undef NDEBUG
#include <assert.h>
#include <string.h>

int main(void)
{
    uint8_t stored[48];
    uint16_t built_in[GP100_UI_COLOR_COUNT];

    _Static_assert(GP100_UI_THEME_BYTES == sizeof(stored), "A theme fills the free part of the feature flags block");
    memcpy(built_in, gp100_ui_colors, sizeof(built_in));

    /* An update file without a theme (erased flash), and nothing at all. */
    memset(stored, 0xff, sizeof(stored));
    assert(!gp100_ui_theme_load(stored, sizeof(stored)) && !gp100_ui_theme_load(NULL, 0u));
    assert(memcmp(built_in, gp100_ui_colors, sizeof(built_in)) == 0);

    memcpy(stored, "T1", 2u);
    for (size_t i = 0u; i < GP100_UI_COLOR_COUNT; ++i) {
        stored[2u + 2u * i] = (uint8_t)(0x31u + i);
        stored[3u + 2u * i] = (uint8_t)(0xa0u - i);
    }
    const uint32_t crc = gp100_crc32(stored, 44u);
    for (size_t i = 0u; i < 4u; ++i) {
        stored[44u + i] = (uint8_t)(crc >> (8u * i));
    }
    /* One wrong bit anywhere, or a short block: the built-in colors stay. */
    for (size_t bit = 0u; bit < sizeof(stored) * 8u; ++bit) {
        stored[bit / 8u] ^= (uint8_t)(1u << (bit % 8u));
        assert(!gp100_ui_theme_load(stored, sizeof(stored)));
        stored[bit / 8u] ^= (uint8_t)(1u << (bit % 8u));
    }
    assert(!gp100_ui_theme_load(stored, sizeof(stored) - 1u));
    assert(memcmp(built_in, gp100_ui_colors, sizeof(built_in)) == 0);

    assert(gp100_ui_theme_load(stored, sizeof(stored)));
    assert(GP100_UI_BACKGROUND == 0xa031u && GP100_UI_ACCENT == 0x9a37u && GP100_UI_SELECTION == 0x8c45u);
    return 0;
}
