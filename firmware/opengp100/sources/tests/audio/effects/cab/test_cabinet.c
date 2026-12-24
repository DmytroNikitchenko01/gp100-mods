#include "audio/effects/cab/cabinet.h"

#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>

static int close_enough(float actual, float expected, float tolerance)
{
    return fabsf(actual - expected) <= tolerance;
}

static void write_i32_le(uint8_t *bytes, int32_t value)
{
    uint32_t raw = (uint32_t)value;

    bytes[0] = (uint8_t)raw;
    bytes[1] = (uint8_t)(raw >> 8u);
    bytes[2] = (uint8_t)(raw >> 16u);
    bytes[3] = (uint8_t)(raw >> 24u);
}

static void make_record(uint8_t *record, const char *name,
                        size_t tap_index, int32_t tap_value)
{
    size_t name_length = strlen(name);
    size_t tap_offset = GP100_CABINET_NAME_SIZE +
                        GP100_CABINET_RESERVED_SIZE + tap_index * 4u;

    memset(record, 0, GP100_CABINET_RECORD_SIZE);
    if (name_length > GP100_CABINET_NAME_SIZE) {
        name_length = GP100_CABINET_NAME_SIZE;
    }
    memcpy(record, name, name_length);
    write_i32_le(&record[tap_offset], tap_value);
}

static int test_offsets_and_record_decode(void)
{
    static gp100_cabinet_t cabinet;
    uint8_t record[GP100_CABINET_RECORD_SIZE];
    uint32_t offset = 0u;

    gp100_cabinet_reset(&cabinet);
    make_record(record, "Identity", 0u, 0x00800000);
    if (!gp100_cabinet_flash_offset(0u, &offset) ||
        offset != 0x00680000u ||
        !gp100_cabinet_flash_offset(39u, &offset) ||
        offset != 0x006a74e0u ||
        !gp100_cabinet_flash_offset(40u, &offset) ||
        offset != 0x006e0000u ||
        !gp100_cabinet_flash_offset(59u, &offset) ||
        offset != 0x006f3260u ||
        gp100_cabinet_flash_offset(60u, &offset) ||
        !gp100_cabinet_load_record(&cabinet, record, sizeof(record)) ||
        strcmp(cabinet.name, "Identity") != 0 ||
        cabinet.convolution.active_partitions != 1u ||
        cabinet.input_spectra[0].real != 0.0f) {   /* the taps were built there: the history starts empty */
        return 1;
    }
    return 0;
}

static int test_identity_and_level_slew(void)
{
    static gp100_cabinet_t cabinet;
    uint8_t record[GP100_CABINET_RECORD_SIZE];
    float audio[128] = {0.0f};
    float expected_level = 0.5f * 0.00022676f + 0.002f;
    float expected_scale = expected_level * 0.27f;
    int calls;

    audio[0] = 1.0f;
    audio[1] = -9.0f;
    audio[2] = -0.5f;
    audio[3] = 4.0f;
    audio[126] = 1.0f;
    gp100_cabinet_reset(&cabinet);
    make_record(record, "Identity", 0u, 0x00800000);
    cabinet.level_set = true;
    /* The level moves from 0: it ramps across the call, reaching the new
     * level at the last frame. */
    if (!gp100_cabinet_load_record(&cabinet, record, sizeof(record)) ||
        !gp100_cabinet_process(&cabinet, 50.0f, audio, 64u, true) ||
        !close_enough(cabinet.level, expected_level, 0.00000001f) ||
        !close_enough(audio[0], expected_scale / 64.0f, 0.00000001f) ||
        !close_enough(audio[1], audio[0], 0.00000001f) ||
        !close_enough(audio[2], -0.5f * expected_scale * 2.0f / 64.0f,
                      0.00000001f) ||
        !close_enough(audio[3], audio[2], 0.00000001f) ||
        audio[126] != expected_level * 0.27f) {
        return 1;
    }
    /* A settled level scales every frame alike. */
    for (calls = 0; calls < 400 && cabinet.level != 0.5f; ++calls) {
        memset(audio, 0, sizeof(audio));
        if (!gp100_cabinet_process(&cabinet, 50.0f, audio, 64u, true)) {
            return 2;
        }
    }
    memset(audio, 0, sizeof(audio));
    audio[0] = 1.0f;
    audio[126] = -0.25f;
    if (cabinet.level != 0.5f ||
        !gp100_cabinet_process(&cabinet, 50.0f, audio, 64u, true) ||
        audio[0] != 1.0f * cabinet.level * 0.27f ||
        audio[126] != -0.25f * cabinet.level * 0.27f) {
        return 3;
    }
    return 0;
}

/* The first block after a preset load is as loud as every later one, and a VOL moved while off is there when the
 * cabinet comes on. */
static int test_level_after_reset_and_bypass(void)
{
    static gp100_cabinet_t cabinet;
    uint8_t record[GP100_CABINET_RECORD_SIZE];
    float audio[128] = {0.0f};

    audio[0] = 1.0f;
    gp100_cabinet_reset(&cabinet);
    make_record(record, "Identity", 0u, 0x00800000);
    if (!gp100_cabinet_load_record(&cabinet, record, sizeof(record)) ||
        !gp100_cabinet_process(&cabinet, 50.0f, audio, 64u, true) ||
        cabinet.level != 0.5f || audio[0] != 0.5f * 0.27f) {
        return 1;
    }
    if (!gp100_cabinet_process(&cabinet, 80.0f, audio, 64u, false)) {
        return 2;
    }
    memset(audio, 0, sizeof(audio));
    audio[0] = 1.0f;
    if (!gp100_cabinet_process(&cabinet, 80.0f, audio, 64u, true) ||
        !close_enough(audio[0], 0.8f * 0.27f, 0.0000001f)) {
        return 3;
    }
    return 0;
}

static int test_delay_bypass_and_reload(void)
{
    static gp100_cabinet_t cabinet;
    uint8_t record[GP100_CABINET_RECORD_SIZE];
    float bypassed[128] = {1.0f, -1.0f};
    float audio[128] = {0.5f, 7.0f, 0.0f, 8.0f};
    float retained_level;
    float bypassed_level;
    float frame1_level;

    gp100_cabinet_reset(&cabinet);
    make_record(record, "Delay", 1u, 0x00400000);
    if (!gp100_cabinet_load_record(&cabinet, record, sizeof(record)) ||
        !gp100_cabinet_process(
            &cabinet, 99.0f, bypassed, 64u, false) ||
        bypassed[0] != 1.0f || bypassed[1] != -1.0f ||
        cabinet.convolution.spectrum_position != 0u) {
        return 1;
    }
    bypassed_level = cabinet.level;
    if (!gp100_cabinet_process(&cabinet, 99.0f, audio, 64u, true)) {
        return 1;
    }
    /* frame 1 of a ramp from the bypassed call's level */
    frame1_level = cabinet.level -
                   (cabinet.level - bypassed_level) * (62.0f / 64.0f);
    if (!close_enough(audio[0], 0.0f, 0.00000001f) ||
        !close_enough(audio[1], 0.0f, 0.00000001f) ||
        !close_enough(audio[2], 0.5f * 0.5f * frame1_level * 0.27f,
                      0.00000001f)) {
        return 1;
    }

    retained_level = cabinet.level;
    make_record(record, "Replacement", 0u, 0x00800000);
    if (!gp100_cabinet_load_record(&cabinet, record, sizeof(record)) ||
        cabinet.level != retained_level ||
        cabinet.convolution.spectrum_position != 0u ||
        cabinet.input_spectra[0].real != 0.0f ||
        cabinet.input_spectra[0].imaginary != 0.0f) {
        return 2;
    }
    return 0;
}

/* Bypassed and switched on again in silence, the cabinet plays nothing from before the bypass. */
static int test_enable_after_bypass(void)
{
    static gp100_cabinet_t cabinet;
    uint8_t record[GP100_CABINET_RECORD_SIZE];
    float audio[128];
    size_t index;

    gp100_cabinet_reset(&cabinet);
    make_record(record, "Echo", 100u, 0x00400000);
    memset(audio, 0, sizeof(audio));
    audio[2u * 30u] = 1.0f;   /* its echo is due at sample 130, two blocks later */
    if (!gp100_cabinet_load_record(&cabinet, record, sizeof(record)) ||
        !gp100_cabinet_process(&cabinet, 99.0f, audio, 64u, true)) {
        return 1;
    }
    memset(audio, 0, sizeof(audio));
    if (!gp100_cabinet_process(&cabinet, 99.0f, audio, 64u, false)) {
        return 2;
    }
    memset(audio, 0, sizeof(audio));
    if (!gp100_cabinet_process(&cabinet, 99.0f, audio, 64u, true)) {
        return 3;
    }
    for (index = 0u; index < 128u; ++index) {
        if (audio[index] != 0.0f) {
            return 4;
        }
    }
    return 0;
}

static int test_factory_dump(const char *path)
{
    static gp100_cabinet_t cabinet;
    uint8_t record[GP100_CABINET_RECORD_SIZE];
    float audio[128] = {1.0f};
    FILE *file = fopen(path, "rb");

    if (file == NULL || fseek(file, 0x00680000L, SEEK_SET) != 0 ||
        fread(record, 1u, sizeof(record), file) != sizeof(record)) {
        if (file != NULL) {
            fclose(file);
        }
        return 1;
    }
    fclose(file);

    gp100_cabinet_reset(&cabinet);
    if (!gp100_cabinet_load_record(&cabinet, record, sizeof(record)) ||
        strcmp(cabinet.name, "TWD 2x12") != 0) {
        return 2;
    }
    /* The first sample out is the first tap (to the FFT's rounding), at a level that has already settled. */
    cabinet.level = 0.5f;
    if (!gp100_cabinet_process(&cabinet, 50.0f, audio, 64u, true) ||
        !close_enough(audio[0], -62353.0f / 8388608.0f * 0.5f * 0.27f, 0.0000001f)) {
        return 3;
    }
    return 0;
}

static int test_last_partition(void)
{
    static gp100_cabinet_t cabinet;
    static float audio[GP100_CABINET_TAP_COUNT * 2u];
    uint8_t record[GP100_CABINET_RECORD_SIZE];
    const size_t output_sample =
        (GP100_CABINET_TAP_COUNT - 1u) * 2u;

    memset(audio, 0, sizeof(audio));
    audio[0] = 0.5f;
    gp100_cabinet_reset(&cabinet);
    make_record(record, "Long delay", GP100_CABINET_TAP_COUNT - 1u,
                0x00400000);
    if (!gp100_cabinet_load_record(&cabinet, record, sizeof(record)) ||
        !gp100_cabinet_process(
            &cabinet, 99.0f, audio, GP100_CABINET_TAP_COUNT, true) ||
        !close_enough(
            audio[output_sample], 0.25f * cabinet.level * 0.27f,
            0.00000001f) ||
        !close_enough(audio[output_sample + 1u], audio[output_sample],
                      0.00000001f)) {
        return 1;
    }
    return 0;
}

static int test_validation(void)
{
    static gp100_cabinet_t cabinet;
    uint8_t record[GP100_CABINET_RECORD_SIZE] = {0};
    float audio[128] = {0.0f};

    gp100_cabinet_reset(&cabinet);
    if (gp100_cabinet_process(&cabinet, 50.0f, audio, 64u, true) ||
        gp100_cabinet_load_record(NULL, record, sizeof(record)) ||
        gp100_cabinet_load_record(
            &cabinet, record, GP100_CABINET_RECORD_SIZE - 1u) ||
        !gp100_cabinet_load_record(&cabinet, record, sizeof(record)) ||
        gp100_cabinet_process(&cabinet, -1.0f, audio, 64u, true) ||
        gp100_cabinet_process(&cabinet, 100.0f, audio, 64u, true) ||
        gp100_cabinet_process(&cabinet, 50.0f, NULL, 64u, true) ||
        gp100_cabinet_process(&cabinet, 50.0f, audio, 63u, true)) {
        return 1;
    }
    return 0;
}

static int test_trim(void)
{
    gp100_cabinet_t *cabinet = calloc(1u, sizeof(*cabinet));
    uint8_t *record = calloc(1u, GP100_CABINET_RECORD_SIZE);
    float plain[128];
    float trimmed[128];

    if (cabinet == NULL || record == NULL) {
        return 1;
    }
    record[GP100_CABINET_NAME_SIZE + GP100_CABINET_RESERVED_SIZE + 2u] = 0x40u;     /* one tap of 0.5 */
    for (size_t i = 0u; i < 128u; ++i) {
        plain[i] = trimmed[i] = 0.25f;
    }
    gp100_cabinet_reset(cabinet);
    if (!gp100_cabinet_load_record(cabinet, record, GP100_CABINET_RECORD_SIZE) || !gp100_cabinet_process(cabinet, 50.0f, plain, 64u, true)) {
        return 2;
    }
    gp100_cabinet_reset(cabinet);
    if (!gp100_cabinet_load_record(cabinet, record, GP100_CABINET_RECORD_SIZE)) {
        return 3;
    }
    gp100_cabinet_set_trim(cabinet, 6.0206f);
    if (!gp100_cabinet_process(cabinet, 50.0f, trimmed, 64u, true) || fabsf(trimmed[100] / plain[100] - 2.0f) > 0.001f) {
        return 4;
    }
    for (size_t i = 0u; i < 60u; ++i) {
        if (fabsf(gp100_cabinet_trim_db(i)) > (i < 40u ? 5.01f : 0.0f)) {
            return 5;
        }
    }
    free(cabinet);
    free(record);
    return 0;
}

int main(int argc, char **argv)
{
    int result;

    if (argc != 2) {
        fprintf(stderr, "usage: %s FLASH_DUMP\n", argv[0]);
        return 2;
    }
    result = test_offsets_and_record_decode();
    if (result != 0) {
        fprintf(stderr, "record test failed: %d\n", result);
        return 10 + result;
    }
    result = test_level_after_reset_and_bypass();
    if (result != 0) {
        fprintf(stderr, "cabinet level after reset test failed: %d\n", result);
        return 1;
    }
    result = test_identity_and_level_slew();
    if (result != 0) {
        fprintf(stderr, "identity test failed: %d\n", result);
        return 20 + result;
    }
    result = test_delay_bypass_and_reload();
    if (result != 0) {
        fprintf(stderr, "delay test failed: %d\n", result);
        return 30 + result;
    }
    result = test_enable_after_bypass();
    if (result != 0) {
        fprintf(stderr, "enable-after-bypass test failed: %d\n", result);
        return 35 + result;
    }
    result = test_factory_dump(argv[1]);
    if (result != 0) {
        fprintf(stderr, "dump test failed: %d\n", result);
        return 40 + result;
    }
    result = test_last_partition();
    if (result != 0) {
        fprintf(stderr, "last-partition test failed: %d\n", result);
        return 45 + result;
    }
    result = test_trim();
    if (result != 0) {
        fprintf(stderr, "trim test failed: %d\n", result);
        return 60 + result;
    }
    result = test_validation();
    if (result != 0) {
        fprintf(stderr, "validation test failed: %d\n", result);
        return 50 + result;
    }
    return 0;
}
