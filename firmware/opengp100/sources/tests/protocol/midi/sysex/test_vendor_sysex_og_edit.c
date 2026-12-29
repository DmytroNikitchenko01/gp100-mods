#define TEST_CAPTURE_SCALE 0.15f
#include "gp100_version.h"
#include "../../../audio/effects/nam/test_capture.h"
#include "audio/effects/builder/fx_recipes.h"
#include "audio/effects/builder/fx_slots.h"
#include "audio/effects/effect_catalog.h"
#include "protocol/midi/sysex/vendor_sysex_live.h"
#include "protocol/midi/sysex/vendor_sysex_og_edit.h"
#include "audio/effects/nam/nam.h"
#include "storage/capture_store.h"
#include "storage/patch_chain.h"

#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

static int32_t g_storage[128];

static void init(gp100_firmware_runtime_t *runtime)
{
    gp100_preset_record_t preset;
    gp100_settings_record_t settings;

    assert(gp100_make_development_preset(&preset, "OG test"));
    gp100_patch_init(&preset);
    assert(gp100_patch_insert(&preset, 0u, GP100_EFFECT_PRE_FX, 0u) == GP100_PATCH_OK);
    assert(gp100_make_development_settings(&settings));
    assert(gp100_firmware_runtime_init(runtime, 0u, &preset, &settings, g_storage,
                                       128u, 0u, 239u));
}

/* Send a request; returns the live status and fills raw reply (status first). */
static gp100_sysex_live_status_t send(
    gp100_firmware_runtime_t *runtime, const gp100_sysex_live_hooks_t *hooks,
    uint8_t cls, uint32_t address, const uint8_t *raw, size_t raw_length,
    uint8_t *reply_raw, size_t *reply_length, gp100_sysex_live_result_t *result)
{
    uint8_t payload[160], message[256], response[GP100_SYSEX_FACTORY_MAX_MESSAGE_BYTES];
    size_t payload_length = 0u, message_length = 0u, response_length = 0u;
    gp100_sysex_view_t view;
    gp100_sysex_live_status_t status;

    assert(gp100_sysex_nibble_encode(raw, raw_length, payload, sizeof(payload), &payload_length));
    assert(gp100_sysex_build_response(address, payload, payload_length, message,
                                      sizeof(message), &message_length));
    message[8] = cls; /* build_response writes the response class */
    status = gp100_sysex_live_handle(runtime, hooks, message, message_length, response,
                                     sizeof(response), &response_length, result);
    if (status == GP100_SYSEX_LIVE_RESPONSE) {
        assert(gp100_sysex_parse(response, response_length, &view));
        assert(view.address == address);
        assert(gp100_sysex_nibble_decode(view.payload, view.payload_length, reply_raw,
                                         256u, reply_length));
    }
    return status;
}

static bool g_usb_allowed;
static void fake_usb_audio(bool allowed) { g_usb_allowed = allowed; }
static bool g_computer_plays;
static void fake_input(bool computer) { g_computer_plays = computer; }

static uint32_t f2u(float v) { uint32_t u; memcpy(&u, &v, 4); return u; }

/* The two sets of output settings (protocol 11). */
static float read_output(gp100_firmware_runtime_t *rt, int set, size_t index, uint8_t *head)
{
    uint8_t reply[256];
    size_t len = 0u;
    gp100_sysex_live_result_t res;
    float value;
    const uint8_t raw[1] = {(uint8_t)set};

    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_READ_OUTPUT, raw, set < 0 ? 0u : 1u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 4u + 4u * GP100_SETTINGS_OUTPUT_VALUES && reply[0] == GP100_OG_EDIT_OK && !res.settings_changed);
    memcpy(head, reply + 1, 3u);
    memcpy(&value, reply + 4u + 4u * index, 4u);
    return value;
}

static float write_output(gp100_firmware_runtime_t *rt, uint8_t set, uint8_t index, float value, bool changes)
{
    uint8_t raw[6] = {set, index}, reply[256];
    size_t len = 0u;
    gp100_sysex_live_result_t res;

    memcpy(raw + 2, &value, 4u);
    rt->settings_dirty = false;
    assert(send(rt, NULL, 0x12, GP100_OG_EDIT_SET_OUTPUT, raw, 6u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 5u && reply[0] == GP100_OG_EDIT_OK);
    assert(res.settings_changed == changes && res.outputs_changed == changes && rt->settings_dirty == changes);
    assert(!res.preset_changed && gp100_settings_validate(&rt->settings));
    memcpy(&value, reply + 1, 4u);
    return value;
}

/* The Global menu from the computer (protocol 13). */
static int16_t read_setting(gp100_firmware_runtime_t *rt, size_t number)
{
    uint8_t reply[256];
    size_t len = 0u;
    gp100_sysex_live_result_t res;
    int16_t value;

    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_READ_SETTINGS, NULL, 0u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 2u + 2u * GP100_OG_EDIT_SETTING_COUNT && reply[0] == GP100_OG_EDIT_OK &&
           reply[1] == GP100_OG_EDIT_SETTING_COUNT && !res.settings_changed);
    memcpy(&value, reply + 2u + 2u * number, 2u);
    return value;
}

static int16_t write_setting(gp100_firmware_runtime_t *rt, uint8_t number, int16_t value, bool changes)
{
    uint8_t raw[3] = {number}, reply[256];
    size_t len = 0u;
    gp100_sysex_live_result_t res;

    memcpy(raw + 1, &value, 2u);
    rt->settings_dirty = false;
    assert(send(rt, NULL, 0x12, GP100_OG_EDIT_SET_SETTING, raw, 3u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 3u && reply[0] == GP100_OG_EDIT_OK);
    assert(res.settings_changed == changes && rt->settings_dirty == changes && !res.preset_changed);
    assert(gp100_settings_validate(&rt->settings));
    memcpy(&value, reply + 1, 2u);
    return value;
}

static void test_settings(void)
{
    gp100_firmware_runtime_t rt;
    uint8_t reply[256];
    size_t len = 0u;
    gp100_sysex_live_result_t res;
    int16_t word;

    init(&rt);
    (void)gp100_settings_normalize(&rt.settings, 9u);

    /* One side dry, one with the effects: what an amp program and note recognition need. */
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_USB_RECORD_LEFT, 1, read_setting(&rt, 0u) != 1);
    assert(write_setting(&rt, GP100_OG_EDIT_SETTING_USB_RECORD_LEFT, 0, true) == 0);
    assert(write_setting(&rt, GP100_OG_EDIT_SETTING_USB_RECORD_LEFT, 0, false) == 0);
    assert(gp100_settings_get_i16(&rt.settings, GP100_SETTINGS_USB_RECORD_SOURCE_LEFT, &word) && word == 0);

    /* Every setting keeps to its range, changes nothing but itself and survives the check made at the start. */
    for (uint8_t number = 0u; number < GP100_OG_EDIT_SETTING_COUNT; ++number) {
        int16_t before[GP100_OG_EDIT_SETTING_COUNT];
        const int16_t extremes[2] = {INT16_MIN, INT16_MAX};
        int16_t stored[2];
        for (size_t i = 0u; i < GP100_OG_EDIT_SETTING_COUNT; ++i) before[i] = read_setting(&rt, i);
        for (size_t e = 0u; e < 2u; ++e) {
            uint8_t raw[3] = {number};
            memcpy(raw + 1, &extremes[e], 2u);
            assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_SETTING, raw, 3u, reply, &len, &res) ==
                   GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_OK);
            memcpy(&stored[e], reply + 1, 2u);
            assert(read_setting(&rt, number) == stored[e]);
            gp100_settings_record_t repaired = rt.settings;
            (void)gp100_settings_normalize(&repaired, 9u);
            rt.settings = repaired;
            assert(read_setting(&rt, number) == stored[e]);
        }
        assert(stored[0] < stored[1]);
        for (size_t i = 0u; i < GP100_OG_EDIT_SETTING_COUNT; ++i)
            assert(i == number || read_setting(&rt, i) == before[i]);
    }

    /* The looper keeps Sync itself: a change from the computer reaches it at once. */
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_LOOP_SYNC, 2, true);
    assert(rt.looper.sync_grid == 2u);
    /* A default count-in sound is stored as 0, so an untouched record keeps its older format. */
    assert(write_setting(&rt, GP100_OG_EDIT_SETTING_CLICK_FIRST, 12, true) == 12);
    assert(rt.settings.bytes[GP100_SETTINGS_CLICK_FIRST] == 0u);

    /* Unknown number, wrong length. */
    const uint8_t unknown[3] = {GP100_OG_EDIT_SETTING_COUNT, 0u, 0u};
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_SETTING, unknown, 3u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_PARAMETER && !res.settings_changed);
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_SETTING, unknown, 2u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
}

static void test_outputs(void)
{
    enum { NO_CAB_L, NO_CAB_R, OUT_L, OUT_R, BALANCE, VOLUME, EQ };
    gp100_firmware_runtime_t rt;
    uint8_t reply[256], head[3];
    size_t len = 0u;
    gp100_sysex_live_result_t res;
    const uint8_t jacks[1] = {0u}, phones[1] = {1u}, other[1] = {2u};
    int16_t word;

    init(&rt);
    (void)gp100_settings_normalize(&rt.settings, 9u);
    assert(write_output(&rt, 0u, VOLUME, 80.0f, true) == 80.0f);
    assert(write_output(&rt, 0u, NO_CAB_L, 1.0f, true) == 1.0f);
    assert(write_output(&rt, 0u, NO_CAB_L, 1.0f, false) == 1.0f);

    /* Reading the phones before there is a set for them shows what they would get, and makes nothing. */
    const gp100_settings_record_t one = rt.settings;
    assert(read_output(&rt, 1, VOLUME, head) == 80.0f && head[0] == 0u && head[1] == 0u && head[2] == 1u);
    assert(read_output(&rt, 1, NO_CAB_L, head) == 0.0f && read_output(&rt, -1, NO_CAB_L, head) == 1.0f && head[2] == 0u);
    assert(memcmp(&rt.settings, &one, sizeof(one)) == 0);

    /* A change for the phones makes their set; the jacks go on playing with their own values. */
    assert(write_output(&rt, 1u, VOLUME, 33.4f, true) == 33.0f);
    assert(read_output(&rt, 1, VOLUME, head) == 33.0f && head[0] == 0u && head[1] == 1u);
    assert(read_output(&rt, 0, VOLUME, head) == 80.0f);
    assert(memcmp(rt.settings.bytes, one.bytes, GP100_SETTINGS_OUTPUTS_OFFSET) == 0);

    /* Every value of both sets keeps to its range and to itself. */
    for (uint8_t set = 0u; set < 2u; ++set) {
        for (uint8_t index = 0u; index < GP100_SETTINGS_OUTPUT_VALUES; ++index) {
            float before[2][GP100_SETTINGS_OUTPUT_VALUES], after[2][GP100_SETTINGS_OUTPUT_VALUES];
            gp100_global_eq_parameter_rule_t rule = {0.0f, index < OUT_L ? 1.0f : 2.0f, 1.0f};
            if (index == BALANCE) rule.minimum = -40.0f, rule.maximum = 40.0f;
            if (index == VOLUME) rule.maximum = 99.0f;
            if (index >= EQ) assert(gp100_global_eq_parameter_rule((gp100_global_eq_parameter_t)(index - EQ), &rule));
            uint8_t raw[6] = {set, index};
            const float edges[] = {-1e9f, 1e9f, rule.minimum + rule.step};
            for (size_t i = 0u; i < 3u; ++i) {
                gp100_settings_get_output_values(&rt.settings, false, before[0]);
                gp100_settings_get_output_values(&rt.settings, true, before[1]);
                memcpy(raw + 2, &edges[i], 4u);
                assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_OUTPUT, raw, 6u, reply, &len, &res) ==
                       GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_OK);
                gp100_settings_get_output_values(&rt.settings, false, after[0]);
                gp100_settings_get_output_values(&rt.settings, true, after[1]);
                before[set][index] = i == 0u ? rule.minimum : i == 1u ? rule.maximum : edges[2];
                assert(memcmp(before, after, sizeof(before)) == 0 && memcmp(reply + 1, &after[set][index], 4u) == 0);
                assert(gp100_settings_normalize(&rt.settings, 9u) == GP100_SETTINGS_REPAIR_NONE);
            }
        }
    }

    /* Let the phones' set play, and the jacks' again. Selecting what plays changes nothing. */
    const gp100_settings_record_t both = rt.settings;
    assert(write_output(&rt, 0u, BALANCE, -7.0f, true) == -7.0f && write_output(&rt, 1u, BALANCE, 9.0f, true) == 9.0f);
    const gp100_settings_record_t start = rt.settings;
    assert(!gp100_settings_equal(&start, &both));
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SELECT_OUTPUT, jacks, 1u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_OK && !res.settings_changed);
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SELECT_OUTPUT, phones, 1u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_OK && res.settings_changed && res.outputs_changed);
    assert(gp100_settings_phones_active(&rt.settings) && gp100_settings_validate(&rt.settings));
    assert(gp100_settings_get_i16(&rt.settings, GP100_SETTINGS_OUTPUT_BALANCE, &word) && word == 9);
    assert(read_output(&rt, 0, BALANCE, head) == -7.0f && head[0] == 1u && read_output(&rt, -1, BALANCE, head) == 9.0f);
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_STATUS, NULL, 0u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
           len == 6u && reply[5] == 1u);
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SELECT_OUTPUT, jacks, 1u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && res.settings_changed);
    assert(gp100_settings_equal(&rt.settings, &start));

    /* Refused without a change. */
    const float nan = NAN, volume = 5.0f;
    uint8_t bad[6] = {0u, VOLUME};
    memcpy(bad + 2, &nan, 4u);
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_OUTPUT, bad, 6u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_PARAMETER && !res.settings_changed);
    memcpy(bad + 2, &volume, 4u);
    bad[1] = GP100_SETTINGS_OUTPUT_VALUES;
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_OUTPUT, bad, 6u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_PARAMETER);
    bad[0] = 2u;
    bad[1] = VOLUME;
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_OUTPUT, bad, 6u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_OUTPUT, bad, 5u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SELECT_OUTPUT, other, 1u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_OUTPUT, other, 1u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
    assert(gp100_settings_equal(&rt.settings, &start));

    /* A preset that is not native has output settings too. */
    rt.preset.bytes[0x308] = 0u;
    assert(!gp100_patch_is_native(&rt.preset));
    assert(write_output(&rt, 0u, VOLUME, 41.0f, true) == 41.0f);
}

/* The tuner (protocol 12). */
static gp100_og_edit_status_t set_tuner(gp100_firmware_runtime_t *rt, uint8_t what, uint16_t value, bool saved)
{
    const uint8_t raw[3] = {what, (uint8_t)value, (uint8_t)(value >> 8)};
    uint8_t reply[256];
    size_t len = 0u;
    gp100_sysex_live_result_t res;

    rt->settings_dirty = false;
    assert(send(rt, NULL, 0x12, GP100_OG_EDIT_SET_TUNER, raw, 3u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 1u && res.tuner_changed == (reply[0] == GP100_OG_EDIT_OK));
    assert(res.settings_changed == saved && rt->settings_dirty == saved);
    assert(!res.preset_changed && !res.audio_changed && gp100_settings_validate(&rt->settings));
    return (gp100_og_edit_status_t)reply[0];
}

static const uint8_t *read_tuner(gp100_firmware_runtime_t *rt, float *cents, float *target)
{
    static uint8_t reply[256];
    size_t len = 0u;
    gp100_sysex_live_result_t res;

    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_READ_TUNER, NULL, 0u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 20u && reply[0] == GP100_OG_EDIT_OK && !res.tuner_changed && !res.settings_changed);
    memcpy(cents, reply + 12, 4u);
    memcpy(target, reply + 16, 4u);
    return reply;
}

static void test_tuner(void)
{
    enum { OPEN, TUNING, OUTPUT, REFERENCE, STRING };
    gp100_firmware_runtime_t rt;
    uint8_t reply[256];
    const uint8_t *now;
    size_t len = 0u;
    gp100_sysex_live_result_t res;
    float cents, target;
    int16_t word;

    init(&rt);
    /* Closed: nothing to hear, nothing to set. */
    assert(rt.ui.mode == GP100_UI_MODE_PLAY && read_tuner(&rt, &cents, &target)[1] == 0u);
    assert(set_tuner(&rt, OUTPUT, 1u, false) == GP100_OG_EDIT_REJECTED);
    assert(set_tuner(&rt, OPEN, 2u, false) == GP100_OG_EDIT_BAD_PARAMETER);
    assert(set_tuner(&rt, OPEN, 0u, false) == GP100_OG_EDIT_OK && rt.ui.mode == GP100_UI_MODE_PLAY);

    /* Open, with what the settings hold. */
    assert(set_tuner(&rt, OPEN, 1u, false) == GP100_OG_EDIT_OK && rt.ui.mode == GP100_UI_MODE_TUNER);
    now = read_tuner(&rt, &cents, &target);
    assert(now[1] == 1u && now[2] == 0u && now[6] == GP100_OG_EDIT_TUNER_NEAREST && now[7] == 0u && now[8] == 0u);
    assert(now[10] + 256u * now[11] == 440u);

    /* The values are saved like on the pedal, both in one word; what is out of range changes nothing. */
    assert(set_tuner(&rt, TUNING, 3u, true) == GP100_OG_EDIT_OK && set_tuner(&rt, OUTPUT, 2u, true) == GP100_OG_EDIT_OK);
    assert(gp100_settings_get_i16(&rt.settings, GP100_SETTINGS_TUNER_MODE, &word) && word == 0x0302);
    assert(set_tuner(&rt, REFERENCE, 442u, true) == GP100_OG_EDIT_OK);
    assert(set_tuner(&rt, REFERENCE, 442u, false) == GP100_OG_EDIT_OK);
    assert(set_tuner(&rt, REFERENCE, 446u, false) == GP100_OG_EDIT_BAD_PARAMETER);
    assert(set_tuner(&rt, TUNING, GP100_TUNER_TUNING_COUNT, false) == GP100_OG_EDIT_BAD_PARAMETER);
    assert(set_tuner(&rt, TUNING, 0x0101u, false) == GP100_OG_EDIT_BAD_PARAMETER);
    assert(set_tuner(&rt, OUTPUT, 3u, false) == GP100_OG_EDIT_BAD_PARAMETER);
    assert(set_tuner(&rt, STRING + 1u, 13u, false) == GP100_OG_EDIT_BAD_PARAMETER);
    assert(set_tuner(&rt, STRING + 1u, 2u, true) == GP100_OG_EDIT_OK && set_tuner(&rt, STRING + 2u, 1u, true) == GP100_OG_EDIT_OK);
    assert(gp100_tuner_string_note(&rt.ui.tuner, 0u) == 24u);       /* Drop D with a capo on the 2nd fret */
    {
        uint8_t reply[64];
        size_t len = 0u;
        gp100_sysex_live_result_t res;
        const uint8_t longer = 1u, longest = 2u, wrong = 3u;
        assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_TUNER, &longer, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
        assert(len == 22u && reply[0] == GP100_OG_EDIT_OK && reply[20] == 2u && reply[21] == GP100_TUNER_VIEW_STROBE);
        assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_TUNER, &wrong, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
        assert(reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        /* every string of a strum, and only in the view that shows them */
        rt.ui.tuner.strum_shown = true;
        rt.ui.tuner.strum = (gp100_strum_result_t){.string_count = 6u, .sounding = 0x3du, .cents = {8.2f, 0.0f, -1.5f, 0.0f, 60.0f, -60.0f}};
        assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_TUNER, &longest, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
        assert(len == 38u && reply[0] == GP100_OG_EDIT_OK && reply[20] == 2u && reply[22] == 0u);
        assert(set_tuner(&rt, STRING + 2u, 2u, true) == GP100_OG_EDIT_OK);
        rt.ui.tuner.strum_shown = true;
        assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_TUNER, &longest, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
        {
            static const int16_t tenths[7] = {82, 0, -15, 0, 600, -600, 0};
            assert(len == 38u && reply[21] == GP100_TUNER_VIEW_STRUM && reply[22] == 6u && reply[23] == 0x3du && memcmp(reply + 24, tenths, 14u) == 0);
        }
        rt.ui.tuner.strum_shown = false;
        assert(set_tuner(&rt, STRING + 2u, 1u, true) == GP100_OG_EDIT_OK);
    }
    assert(set_tuner(&rt, STRING + 3u, 0x0117u, false) == GP100_OG_EDIT_BAD_PARAMETER);     /* not a tuning of one's own */
    assert(set_tuner(&rt, STRING + 1u, 0u, true) == GP100_OG_EDIT_OK);
    assert(set_tuner(&rt, STRING + 5u, 0u, false) == GP100_OG_EDIT_BAD_REQUEST);
    now = read_tuner(&rt, &cents, &target);
    assert(now[7] == 3u && now[8] == 2u && now[10] + 256u * now[11] == 442u);

    /* A string of Drop D, then what the pedal hears: 12 cents above the low D. */
    assert(set_tuner(&rt, STRING, 6u, false) == GP100_OG_EDIT_BAD_PARAMETER);
    assert(set_tuner(&rt, STRING, 5u, false) == GP100_OG_EDIT_OK);
    now = read_tuner(&rt, &cents, &target);
    assert(now[4] == 48u && now[5] == 5u && now[6] == 5u);
    assert(set_tuner(&rt, STRING, GP100_OG_EDIT_TUNER_NEAREST, false) == GP100_OG_EDIT_OK);
    const float hz = gp100_tuner_note_frequency(442u, 22u) * powf(2.0f, 12.0f / 1200.0f);
    for (uint32_t ms = 1000u; ms < 1400u; ms += 10u) {
        (void)gp100_tuner_track(&rt.ui.tuner, GP100_TUNER_PITCH_FOUND, hz, ms == 1000u, ms);
    }
    now = read_tuner(&rt, &cents, &target);
    assert(now[2] == 1u && now[3] == 22u && now[4] == 22u && now[5] == 0u && now[6] == GP100_OG_EDIT_TUNER_NEAREST);
    assert(fabsf(cents - 12.0f) < 0.1f && fabsf(target - 12.0f) < 0.1f);

    /* Every tuning with its strings and its name. */
    for (uint8_t i = 0u; i < GP100_TUNER_TUNING_COUNT; ++i) {
        const gp100_tuner_tuning_t *tuning = gp100_tuner_tuning(i);
        assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_TUNING, &i, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
        assert(len == 23u && reply[0] == GP100_OG_EDIT_OK && reply[1] == i && reply[2] == GP100_TUNER_TUNING_COUNT);
        assert(reply[3] == tuning->string_count && memcmp(reply + 4, tuning->notes, GP100_TUNER_MAX_STRINGS) == 0);
        assert(strcmp((const char *)reply + 11, tuning->name) == 0);
    }
    const uint8_t none = GP100_TUNER_TUNING_COUNT;
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_TUNING, &none, 1u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && len == 1u && reply[0] == GP100_OG_EDIT_BAD_REQUEST);

    /* Back to Play. Another screen is not touched by closing. */
    assert(set_tuner(&rt, OPEN, 0u, false) == GP100_OG_EDIT_OK && rt.ui.mode == GP100_UI_MODE_PLAY);
    assert(read_tuner(&rt, &cents, &target)[2] == 0u);
    assert(gp100_ui_runtime_set_mode(&rt.ui, GP100_UI_MODE_LOOPER, &rt.preset, &rt.settings));
    assert(set_tuner(&rt, OPEN, 0u, false) == GP100_OG_EDIT_OK && rt.ui.mode == GP100_UI_MODE_LOOPER);
}

static bool g_diag_reset;
static size_t fake_diagnostics(uint8_t *out, size_t capacity, bool reset_peaks)
{
    assert(capacity >= 45u);
    memset(out, 0, 45u);
    out[0] = 1u;
    out[1] = 0x5c;   /* budget, little-endian */
    g_diag_reset = reset_peaks;
    return 45u;
}

static void set_param(gp100_firmware_runtime_t *rt, uint8_t id, uint8_t index, float value,
                      uint8_t *reply, size_t *len, gp100_sysex_live_result_t *res)
{
    const uint32_t b = f2u(value);
    const uint8_t raw[6] = {id, index, (uint8_t)b, (uint8_t)(b >> 8), (uint8_t)(b >> 16),
                            (uint8_t)(b >> 24)};
    assert(send(rt, NULL, GP100_SYSEX_REQUEST_CLASS + 1u, GP100_OG_EDIT_SET_PARAM, raw, 6u,
                reply, len, res) == GP100_SYSEX_LIVE_RESPONSE);
}

/* What the application's flash holds for the capture slots in this test */
static uint8_t g_flash[GP100_CAPTURE_SLOT_COUNT][GP100_CAPTURE_SLOT_BYTES];
static const uint8_t *fake_reader(uint8_t slot, size_t *size)
{
    *size = GP100_CAPTURE_SLOT_BYTES;
    return slot < GP100_CAPTURE_SLOT_COUNT ? g_flash[slot] : NULL;
}

static void test_capture_commands(gp100_firmware_runtime_t *rt)
{
    gp100_sysex_live_result_t res;
    uint8_t reply[256];
    size_t len, size = 0u;
    gp100_og_edit_capture_job_t job;
    const uint8_t *demo = test_capture(&size);
    const uint32_t W = GP100_SYSEX_REQUEST_CLASS + 1u;

    memset(g_flash, 0xff, sizeof(g_flash));
    gp100_og_edit_set_capture_reader(fake_reader);
    gp100_nam_set_user_capture_reader(fake_reader);

    /* empty slot */
    uint8_t slot = 3u;
    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_CAPTURE_LIST, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 33u && reply[0] == 0u && reply[1] == 3u && reply[2] == 0u);
    slot = 10u;
    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_CAPTURE_LIST, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
           reply[0] == GP100_OG_EDIT_BAD_REQUEST);

    /* data before begin, bad begin */
    uint8_t piece[3u + GP100_OG_EDIT_CAPTURE_PIECE] = {0, 0};
    assert(send(rt, NULL, W, GP100_OG_EDIT_CAPTURE_DATA, piece, 5u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
           reply[0] == GP100_OG_EDIT_BAD_REQUEST);
    uint8_t bad_begin[3] = {0, 0xff, 0xff};
    assert(send(rt, NULL, W, GP100_OG_EDIT_CAPTURE_BEGIN, bad_begin, 3u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
           reply[0] == GP100_OG_EDIT_BAD_REQUEST);

    /* a corrupted file is refused at commit and queues nothing */
    uint8_t begin[3] = {2u, (uint8_t)size, (uint8_t)(size >> 8)};
    for (int round = 0; round < 2; ++round) {
        assert(send(rt, NULL, W, GP100_OG_EDIT_CAPTURE_BEGIN, begin, 3u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
               reply[0] == 0u);
        for (size_t offset = 0u; offset < size; offset += GP100_OG_EDIT_CAPTURE_PIECE) {
            size_t n = size - offset < GP100_OG_EDIT_CAPTURE_PIECE ? size - offset : GP100_OG_EDIT_CAPTURE_PIECE;
            piece[0] = (uint8_t)offset;
            piece[1] = (uint8_t)(offset >> 8);
            memcpy(&piece[2], demo + offset, n);
            if (round == 0 && offset == 640u) piece[2] ^= 1u;   /* flip a bit */
            assert(send(rt, NULL, W, GP100_OG_EDIT_CAPTURE_DATA, piece, 2u + n, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
                   reply[0] == 0u);
            if (offset == 128u) {   /* a resent piece is fine, a gap is not */
                assert(send(rt, NULL, W, GP100_OG_EDIT_CAPTURE_DATA, piece, 2u + n, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
                       reply[0] == 0u);
                piece[0] = 0xffu;
                assert(send(rt, NULL, W, GP100_OG_EDIT_CAPTURE_DATA, piece, 2u + n, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
                       reply[0] == GP100_OG_EDIT_BAD_REQUEST);
            }
        }
        slot = 2u;
        assert(send(rt, NULL, W, GP100_OG_EDIT_CAPTURE_COMMIT, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
        if (round == 0) {
            assert(reply[0] == GP100_OG_EDIT_BAD_PARAMETER && !gp100_og_edit_take_capture_job(&job));
        } else {
            assert(reply[0] == 0u && gp100_og_edit_take_capture_job(&job));
            assert(job.slot == 2u && !job.erase && job.size == GP100_CAPTURE_SLOT_BYTES && memcmp(job.data, demo, size) == 0);
            assert(job.data[size] == 0xffu && !gp100_og_edit_take_capture_job(&job));
            memcpy(g_flash[2], job.data, job.size);   /* what the application does */
        }
    }
    /* now the slot is listed and the NAM block can name and load it */
    slot = 2u;
    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_CAPTURE_LIST, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[2] == 1u && (reply[3] | reply[4] << 8) == (int)size && memcmp(&reply[9], demo + 44, 24) == 0);
    assert(strcmp(gp100_nam_capture_label(3u), (const char *)demo + 44) == 0);
    assert(strcmp(gp100_nam_capture_label(1u), "Empty 1") == 0);
    assert(gp100_nam_capture_label(11u) == NULL);
    {
        gp100_nam_t nam;
        const float controls[GP100_NAM_CONTROL_COUNT] = {3.0f, 0.0f, 0.0f};
        gp100_nam_chain_reset();
        assert(gp100_nam_reset(&nam, controls) && nam.loaded);
        const float empty[GP100_NAM_CONTROL_COUNT] = {1.0f, 0.0f, 0.0f};
        gp100_nam_chain_reset();
        assert(!gp100_nam_reset(&nam, empty));
        gp100_nam_chain_reset();
    }

    /* delete */
    slot = 2u;
    assert(send(rt, NULL, W, GP100_OG_EDIT_CAPTURE_DELETE, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
           reply[0] == 0u);
    assert(gp100_og_edit_take_capture_job(&job) && job.erase && job.slot == 2u);
    assert(job.data[0] == 0xffu && job.data[GP100_CAPTURE_SLOT_BYTES - 1u] == 0xffu);
    gp100_og_edit_set_capture_reader(NULL);
    gp100_nam_set_user_capture_reader(NULL);
}

/* The user effect slots: write a recipe over the protocol, list it, read it back, delete it. */
static uint8_t g_fx_flash[GP100_FX_SLOT_COUNT][GP100_FX_SLOT_BYTES];
static const uint8_t *fake_fx_reader(uint8_t slot, size_t *size)
{
    *size = GP100_FX_SLOT_BYTES;
    return slot < GP100_FX_SLOT_COUNT ? g_fx_flash[slot] : NULL;
}

static size_t fake_usage(uint8_t slot, uint16_t *positions, size_t capacity)
{
    assert(capacity == GP100_OG_EDIT_FXSLOT_USAGE_MAX);
    if (slot == 7u) {   /* more presets than the reply holds, the last of the 198 among them */
        for (size_t i = 0u; i < capacity; ++i) positions[i] = (uint16_t)(197u - i);
        return capacity;
    }
    if (slot != 5u) return 0u;
    positions[0] = 3u; positions[1] = 11u;
    return 2u;
}

static void test_fx_slot_commands(gp100_firmware_runtime_t *rt)
{
    gp100_sysex_live_result_t res;
    uint8_t reply[256];
    size_t len;
    gp100_og_edit_capture_job_t job;
    const uint8_t *blob = GP100_FXB_BLOB_HARM_TREM;
    const size_t size = GP100_FXB_BLOB_HARM_TREM_SIZE;
    const uint32_t W = GP100_SYSEX_REQUEST_CLASS + 1u;
    uint8_t slot = 5u;

    memset(g_fx_flash, 0xff, sizeof(g_fx_flash));
    gp100_fx_slots_set_reader(fake_fx_reader);
    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_FXSLOT_LIST, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 21u && reply[0] == 0u && reply[1] == 5u && reply[2] == GP100_FX_SLOT_EMPTY && reply[20] == GP100_FXB_ENGINE_VERSION);
    {   /* a transfer may be as long as a slot sector holds, not longer */
        const uint8_t too_long[3] = {5u, (uint8_t)(GP100_FXB_MAX_BLOB + 1u), (uint8_t)((GP100_FXB_MAX_BLOB + 1u) >> 8)};
        const uint8_t longest[3] = {5u, (uint8_t)GP100_FXB_MAX_BLOB, (uint8_t)(GP100_FXB_MAX_BLOB >> 8)};
        assert(send(rt, NULL, GP100_SYSEX_REQUEST_CLASS + 1u, GP100_OG_EDIT_FXSLOT_BEGIN, too_long, 3u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
               reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        assert(send(rt, NULL, GP100_SYSEX_REQUEST_CLASS + 1u, GP100_OG_EDIT_FXSLOT_BEGIN, longest, 3u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
               reply[0] == 0u);
    }
    slot = 16u;
    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_FXSLOT_LIST, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
           reply[0] == GP100_OG_EDIT_BAD_REQUEST);

    for (int round = 0; round < 2; ++round) {   /* round 0: a damaged blob is refused, round 1: the good one is stored */
        uint8_t begin[3] = {5u, (uint8_t)size, (uint8_t)(size >> 8)};
        uint8_t piece[2u + GP100_OG_EDIT_FXSLOT_PIECE];
        assert(send(rt, NULL, W, GP100_OG_EDIT_FXSLOT_BEGIN, begin, 3u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        for (size_t offset = 0u; offset < size; offset += GP100_OG_EDIT_FXSLOT_PIECE) {
            size_t n = size - offset < GP100_OG_EDIT_FXSLOT_PIECE ? size - offset : GP100_OG_EDIT_FXSLOT_PIECE;
            piece[0] = (uint8_t)offset; piece[1] = (uint8_t)(offset >> 8);
            memcpy(&piece[2], blob + offset, n);
            if (round == 0 && offset == 0u) piece[2u + 20u] ^= 0x55u;
            assert(send(rt, NULL, W, GP100_OG_EDIT_FXSLOT_DATA, piece, 2u + n, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
            if (offset == 0u && size > GP100_OG_EDIT_FXSLOT_PIECE) {   /* a gap is refused */
                piece[0] = 200u; piece[1] = 1u;
                assert(send(rt, NULL, W, GP100_OG_EDIT_FXSLOT_DATA, piece, 3u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
                       reply[0] == GP100_OG_EDIT_BAD_REQUEST);
            }
        }
        slot = 5u;
        assert(send(rt, NULL, W, GP100_OG_EDIT_FXSLOT_COMMIT, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
        if (round == 0) {
            assert(reply[0] == GP100_OG_EDIT_BAD_PARAMETER && !gp100_og_edit_take_fx_slot_job(&job));
        } else {
            assert(reply[0] == 0u && gp100_og_edit_take_fx_slot_job(&job));
            assert(job.slot == 5u && job.size == GP100_FX_SLOT_BYTES && memcmp(job.data, blob, size) == 0);
            assert(job.data[size] == 0xffu && !gp100_og_edit_take_fx_slot_job(&job));
            memcpy(g_fx_flash[5], job.data, job.size);   /* what the application does */
            gp100_fx_slots_changed();
        }
    }
    slot = 5u;
    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_FXSLOT_LIST, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[2] == GP100_FX_SLOT_OK && (reply[3] | reply[4] << 8) == (int)size && reply[5] == 6u && reply[6] == 4u &&
           strcmp((const char *)&reply[7], "Harm Trem") == 0);
    {   /* read the blob back in pieces */
        uint8_t back[GP100_FXB_MAX_BLOB];
        size_t got = 0u;
        while (got < size) {
            const uint8_t req[3] = {5u, (uint8_t)got, (uint8_t)(got >> 8)};
            assert(send(rt, NULL, 0x11, GP100_OG_EDIT_FXSLOT_READ, req, 3u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
            assert(reply[0] == 0u && len > 6u);
            memcpy(back + got, &reply[6], len - 6u);
            got += len - 6u;
        }
        assert(got == size && memcmp(back, blob, size) == 0);
    }
    assert(strcmp(gp100_effect_algorithm_name(GP100_EFFECT_MODULATION, GP100_MODULATION_USER_FX + 5u), "Harm Trem") == 0);
    slot = 5u;   /* which presets use it: unknown until the application tells */
    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_FXSLOT_USAGE, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
           reply[0] == GP100_OG_EDIT_BAD_REQUEST);
    gp100_og_edit_set_fx_usage_reader(fake_usage);
    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_FXSLOT_USAGE, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
           reply[0] == 0u && len == 4u && reply[1] == 2u && reply[2] == 3u && reply[3] == 11u);
    slot = 6u;
    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_FXSLOT_USAGE, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
           reply[0] == 0u && len == 2u && reply[1] == 0u);
    slot = 7u;
    assert(send(rt, NULL, 0x11, GP100_OG_EDIT_FXSLOT_USAGE, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE &&
           reply[0] == 0u && len == 122u && reply[1] == 120u && reply[2] == 197u && reply[121] == 78u);
    gp100_og_edit_set_fx_usage_reader(NULL);
    slot = 5u;
    assert(send(rt, NULL, W, GP100_OG_EDIT_FXSLOT_DELETE, &slot, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
    assert(gp100_og_edit_take_fx_slot_job(&job) && job.slot == 5u && job.data[0] == 0xffu && job.data[GP100_FX_SLOT_BYTES - 1u] == 0xffu);
    gp100_fx_slots_set_reader(NULL);
}

static bool load_user(void *context, uint16_t slot, gp100_preset_record_t *preset)
{
    (void)context;
    return slot == 1u && gp100_make_development_preset(preset, "User");
}

static bool load_factory(void *context, uint16_t slot, gp100_preset_record_t *preset)
{
    (void)context;
    return slot <= 2u && gp100_make_development_preset(preset, "Factory");
}

/* The expression pedal and the order of the presets (protocol 15): both only leave a job for the main loop. */
static void fake_pedal(uint16_t values[5])
{
    for (size_t i = 0u; i < 5u; ++i) values[i] = (uint16_t)(300u + i);
}

static void test_pedal_and_order(void)
{
    static gp100_firmware_runtime_t rt;
    uint8_t reply[256];
    size_t len = 0u;
    gp100_sysex_live_result_t res;
    gp100_expression_calibration_values_t values;
    uint8_t from, to;

    init(&rt);
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_PEDAL, NULL, 0u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[0] == GP100_OG_EDIT_BAD_REQUEST);          /* no reader yet */
    gp100_og_edit_set_pedal_reader(fake_pedal);
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_PEDAL, NULL, 0u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 11u && reply[0] == GP100_OG_EDIT_OK);
    for (size_t i = 0u; i < 5u; ++i) assert((reply[1u + 2u * i] | reply[2u + 2u * i] << 8) == (int)(300u + i));

    static const uint8_t good[6] = {10u, 0u, 200u, 0u, 230u, 0u};
    static const uint8_t bad[][6] = {{200u, 0u, 10u, 0u, 230u, 0u}, {10u, 0u, 200u, 0u, 200u, 0u},
                                     {10u, 0u, 13u, 0u, 230u, 0u}, {10u, 0u, 200u, 0u, 0u, 1u}};
    for (size_t i = 0u; i < sizeof(bad) / sizeof(bad[0]); ++i) {
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_CALIBRATION, bad[i], 6u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
        assert(reply[0] == GP100_OG_EDIT_BAD_PARAMETER && !gp100_og_edit_take_calibration(&values));
    }
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_CALIBRATION, good, 5u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[0] == GP100_OG_EDIT_BAD_REQUEST && !gp100_og_edit_take_calibration(&values));
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_CALIBRATION, good, 6u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[0] == GP100_OG_EDIT_OK && !res.preset_changed && !res.settings_changed);
    assert(gp100_og_edit_take_calibration(&values) && values.heel == 10u && values.toe == 200u && values.trigger == 230u);
    assert(!gp100_og_edit_take_calibration(&values));

    uint8_t move[2] = {3u, GP100_USER_PRESETS};
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_MOVE_PRESET, move, 2u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[0] == GP100_OG_EDIT_BAD_REQUEST && !gp100_og_edit_take_preset_move(&from, &to));
    move[1] = 3u;                                                    /* where it is: nothing to write */
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_MOVE_PRESET, move, 2u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[0] == GP100_OG_EDIT_OK && !gp100_og_edit_take_preset_move(&from, &to));
    move[1] = 0u;
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_MOVE_PRESET, move, 2u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[0] == GP100_OG_EDIT_OK);
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_MOVE_PRESET, move, 2u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[0] == GP100_OG_EDIT_BAD_REQUEST);                  /* the first one is not done yet */
    assert(gp100_og_edit_take_preset_move(&from, &to) && from == 3u && to == 0u && !gp100_og_edit_take_preset_move(&from, &to));
}

/* The Looper from the computer (protocol 15). */
static uint8_t press(gp100_firmware_runtime_t *rt, uint8_t button, bool changes)
{
    uint8_t reply[256];
    size_t len = 0u;
    gp100_sysex_live_result_t res;

    assert(send(rt, NULL, 0x12, GP100_OG_EDIT_LOOPER_BUTTON, &button, 1u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 1u && res.looper_changed == changes && !res.preset_changed && !res.settings_changed);
    return reply[0];
}

static void test_looper(void)
{
    static gp100_firmware_runtime_t rt;
    uint8_t reply[256];
    size_t len = 0u;
    gp100_sysex_live_result_t res;
    uint32_t frames[3];

    init(&rt);
    (void)gp100_settings_normalize(&rt.settings, 9u);
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_LOOPER_DRUMS_OUT, 1, read_setting(&rt, GP100_OG_EDIT_SETTING_LOOPER_DRUMS_OUT) != 1);
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_COUNT_IN, 0, read_setting(&rt, GP100_OG_EDIT_SETTING_COUNT_IN) != 0);
    assert(press(&rt, 4u, false) == GP100_OG_EDIT_BAD_REQUEST);

    /* No drums, no count-in: it records at once; the second press plays, stop stops, clear clears. */
    assert(press(&rt, GP100_LOOPER_BUTTON_RECORD_PLAY, true) == GP100_OG_EDIT_OK);
    assert(rt.looper.state == GP100_LOOPER_RECORDING && !rt.looper.count_in_wait);
    rt.looper.recorded_samples = 64u;
    assert(press(&rt, GP100_LOOPER_BUTTON_RECORD_PLAY, true) == GP100_OG_EDIT_OK && rt.looper.state == GP100_LOOPER_PLAYING);
    assert(!rt.looper.dub_at_end);
    assert(press(&rt, GP100_LOOPER_BUTTON_UNDO, false) == GP100_OG_EDIT_REJECTED);   /* nothing was dubbed */
    assert(press(&rt, GP100_LOOPER_BUTTON_STOP, true) == GP100_OG_EDIT_OK && rt.looper.state == GP100_LOOPER_STOPPED);
    rt.ui.drum_enabled = true;
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_LOOPER, NULL, 0u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    memcpy(frames, reply + 5, sizeof(frames));
    const uint32_t samples = rt.looper.position == GP100_LOOPER_POST_EFFECTS ? 2u : 1u;
    assert(len == 17u && reply[0] == GP100_OG_EDIT_OK && reply[1] == GP100_LOOPER_STOPPED && reply[2] == 2u);
    assert(frames[0] == rt.looper.recorded_samples / samples && frames[0] != 0u && frames[2] == 128u / samples);

    /* Volumes and options reach the engine; a setting of something else leaves the loop alone; the position clears it. */
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_LOOPER_RECORD_LEVEL, 41, true);
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_LOOPER_PLAY_LEVEL, 42, true);
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_LOOP_SYNC, 2, true);
    assert(rt.looper.record_level_target == 41u && rt.looper.playback_level_target == 42u && rt.looper.sync_grid == 2u);
    rt.looper.position = rt.looper.position == GP100_LOOPER_POST_EFFECTS ? GP100_LOOPER_PRE_EFFECTS : GP100_LOOPER_POST_EFFECTS;
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_GLOBAL_BPM, 97, true);     /* the engine was set another way (MIDI) */
    assert(rt.looper.recorded_samples != 0u);
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_LOOPER_POSITION, read_setting(&rt, GP100_OG_EDIT_SETTING_LOOPER_POSITION) == 1 ? 0 : 1, true);
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_LOOPER_POSITION, read_setting(&rt, GP100_OG_EDIT_SETTING_LOOPER_POSITION) == 1 ? 0 : 1, true);
    assert(rt.looper.recorded_samples == 0u);
    assert((int)rt.looper.position == read_setting(&rt, GP100_OG_EDIT_SETTING_LOOPER_POSITION));

    /* Count-in and "After rec: overdub", as with the footswitch. */
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_LOOP_SYNC, 0, true);
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_COUNT_IN, 1, read_setting(&rt, GP100_OG_EDIT_SETTING_COUNT_IN) != 1);
    (void)write_setting(&rt, GP100_OG_EDIT_SETTING_AFTER_REC, 1, read_setting(&rt, GP100_OG_EDIT_SETTING_AFTER_REC) != 1);
    assert(press(&rt, GP100_LOOPER_BUTTON_RECORD_PLAY, true) == GP100_OG_EDIT_OK && rt.looper.count_in_wait);
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_LOOPER, NULL, 0u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[1] == GP100_LOOPER_RECORDING && (reply[2] & 1u) == 1u);
    gp100_looper_count_in_done(&rt.looper, false);
    rt.looper.recorded_samples = 64u;
    assert(press(&rt, GP100_LOOPER_BUTTON_RECORD_PLAY, true) == GP100_OG_EDIT_OK && rt.looper.dub_at_end);
    assert(press(&rt, GP100_LOOPER_BUTTON_CLEAR, true) == GP100_OG_EDIT_OK);
    assert(rt.looper.state == GP100_LOOPER_IDLE && rt.looper.recorded_samples == 0u && rt.ui.looper_clear_feedback);
}

/* The audio interrupt moves the looper while a knob is handled: a knob or a switch may not write it, a new patch does. */
static void test_a_knob_leaves_the_looper_alone(void)
{
    static gp100_firmware_runtime_t rt, before;
    gp100_sysex_live_result_t res;
    uint8_t reply[256];
    size_t len;
    const uint8_t insert[] = {0u, 1u, 0u, 0u}, off[] = {0u, 0u};
    uint8_t knob[6] = {0u, 0u};
    const float value = 33.0f;

    init(&rt);
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_NEW_PATCH, NULL, 0u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    (void)send(&rt, NULL, 0x12, GP100_OG_EDIT_INSERT_BLOCK, insert, 4u, reply, &len, &res);
    assert(reply[0] == GP100_OG_EDIT_OK);
    memcpy(&knob[2], &value, 4u);
    rt.preset_modified = false;
    rt.looper.playback_position = 1234u;
    assert(gp100_looper_set_tempo(&rt.looper, rt.looper.sample_rate_hz, 77u));      /* not the preset's: shows whoever writes the looper */
    before = rt;
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_PARAM, knob, 6u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[0] == GP100_OG_EDIT_OK && rt.preset_modified && res.preset_changed);
    assert(memcmp(&rt.preset, &before.preset, sizeof(rt.preset)) != 0 && memcmp(&rt.effects, &before.effects, sizeof(rt.effects)) != 0);
    assert(memcmp(&rt.looper, &before.looper, sizeof(rt.looper)) == 0);
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_ENABLED, off, 2u, reply, &len, &res) == GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[0] == GP100_OG_EDIT_OK && !rt.effects.slots[0].enabled);
    assert(memcmp(&rt.looper, &before.looper, sizeof(rt.looper)) == 0);
}

int main(void)
{
    static gp100_firmware_runtime_t rt;
    gp100_sysex_live_result_t res;
    uint8_t reply[256];
    size_t len;
    gp100_patch_block_t block;
    gp100_parameter_rule_t rule;

    assert(gp100_sysex_domain_for_address(GP100_OG_EDIT_HELLO) == GP100_SYSEX_DOMAIN_OG_EDIT);
    assert(gp100_sysex_domain_for_address(UINT32_C(0x4f47ffff)) == GP100_SYSEX_DOMAIN_OG_EDIT);
    assert(gp100_sysex_domain_for_address(UINT32_C(0x12002000)) != GP100_SYSEX_DOMAIN_OG_EDIT);
    init(&rt);
    test_a_knob_leaves_the_looper_alone();
    test_capture_commands(&rt);
    test_fx_slot_commands(&rt);

    /* First list read, before any recall: user overrides factory, unused stays available. */
    const gp100_sysex_live_hooks_t hooks = {
        .load_stored_preset = load_user, .load_factory_preset = load_factory
    };
    const uint8_t range[] = {1u, 3u};
    assert(send(&rt, &hooks, 0x11, GP100_OG_EDIT_READ_NAMES, range, 2u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && len == 3u + 3u * GP100_OG_EDIT_NAME_BYTES);
    assert(memcmp(reply + 3, "User", 4) == 0);
    assert(memcmp(reply + 3 + GP100_OG_EDIT_NAME_BYTES, "Factory", 7) == 0);
    assert(reply[3 + 2 * GP100_OG_EDIT_NAME_BYTES] == 0u);

    /* HELLO + STATUS */
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_HELLO, NULL, 0u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 11u + strlen(GP100_FIRMWARE_VERSION) && memcmp(&reply[11], GP100_FIRMWARE_VERSION, len - 11u) == 0);
    assert(reply[10] == 0u && reply[7] == 0u && reply[0] == 0u && reply[1] == GP100_OG_EDIT_PROTOCOL_VERSION &&
           reply[2] == GP100_PATCH_MAX_BLOCKS && reply[4] == GP100_OG_EDIT_CHUNK_COUNT);
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_STATUS, NULL, 0u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE);
    assert(reply[0] == 0u && reply[3] == 0u && reply[4] == 1u);

    /* DIAGNOSTICS: bad request without a reader; with one, its bytes after the status; [1] restarts the peaks */
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_DIAGNOSTICS, NULL, 0u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
    gp100_og_edit_set_diagnostics_reader(fake_diagnostics);
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_DIAGNOSTICS, NULL, 0u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE);
    assert(len == 46u && reply[0] == 0u && reply[1] == 1u && reply[2] == 0x5c && !g_diag_reset);
    {
        const uint8_t reset = 1u, bad = 2u;
        assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_DIAGNOSTICS, &reset, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u && g_diag_reset);
        assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_DIAGNOSTICS, &bad, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
    }
    gp100_og_edit_set_diagnostics_reader(NULL);

    /* READ PATCH: chunks reassemble to the record */
    uint8_t record[GP100_PRESET_RECORD_SIZE + GP100_OG_EDIT_CHUNK_BYTES];
    for (uint8_t c = 0u; c < GP100_OG_EDIT_CHUNK_COUNT; ++c) {
        assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_PATCH, &c, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE);
        assert(reply[0] == 0u && reply[1] == c);
        memcpy(&record[(size_t)c * GP100_OG_EDIT_CHUNK_BYTES], &reply[2], len - 2u);
    }
    assert(memcmp(record, rt.preset.bytes, GP100_PRESET_RECORD_SIZE) == 0);
    uint8_t bad_chunk = GP100_OG_EDIT_CHUNK_COUNT;
    assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_READ_PATCH, &bad_chunk, 1u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);

    /* SET PARAM: in range, applied value returned, preset marked modified */
    assert(gp100_patch_block_at(&rt.preset, 0u, &block));
    assert(gp100_effect_parameter_rule(block.family, block.algorithm, 0u, block.parameters, &rule));
    const float mid = (rule.minimum + rule.maximum) * 0.5f;
    assert(!rt.preset_modified);
    set_param(&rt, block.id, 0u, mid, reply, &len, &res);
    assert(len == 5u && reply[0] == 0u && res.preset_changed && rt.preset_modified);
    uint32_t bits = (uint32_t)reply[1] | (uint32_t)reply[2] << 8 | (uint32_t)reply[3] << 16 |
                    (uint32_t)reply[4] << 24;
    float applied;
    memcpy(&applied, &bits, 4);
    assert(fabsf(applied - mid) < 1e-6f);
    assert(gp100_patch_block_at(&rt.preset, 0u, &block));
    assert(gp100_patch_validate(&rt.preset));

    /* out of range is clamped, not rejected */
    set_param(&rt, block.id, 0u, rule.maximum + 1000.0f, reply, &len, &res);
    memcpy(&bits, &reply[1], 4);
    assert(reply[0] == 0u);
    bits = (uint32_t)reply[1] | (uint32_t)reply[2] << 8 | (uint32_t)reply[3] << 16 | (uint32_t)reply[4] << 24;
    memcpy(&applied, &bits, 4);
    assert(applied == rule.maximum);

    /* bad inputs change nothing */
    const gp100_preset_record_t before = rt.preset;
    set_param(&rt, 7u, 0u, 0.5f, reply, &len, &res);
    assert(reply[0] == GP100_OG_EDIT_BAD_BLOCK && !res.preset_changed);
    set_param(&rt, block.id, 99u, 0.5f, reply, &len, &res);
    assert(reply[0] == GP100_OG_EDIT_BAD_PARAMETER);
    set_param(&rt, block.id, 0u, NAN, reply, &len, &res);
    assert(reply[0] == GP100_OG_EDIT_BAD_PARAMETER);
    assert(memcmp(&before, &rt.preset, sizeof(before)) == 0);
    const uint8_t short_raw[3] = {0u, 0u, 0u};
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_PARAM, short_raw, 3u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);

    /* SET ENABLED */
    const uint8_t off[2] = {block.id, 0u};
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_ENABLED, off, 2u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
    assert(gp100_patch_block_at(&rt.preset, 0u, &block) && !block.enabled);
    const uint8_t bad_on[2] = {block.id, 2u};
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_ENABLED, bad_on, 2u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);

    /* SET FOOTSWITCH: none / - / + / both; the toe switch only for the expression pedal's block */
    {
        const uint8_t id = block.id;
        for (uint8_t value = 0u; value <= 3u; ++value) {
            const uint8_t fs[2] = {id, value};
            assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_FOOTSWITCH, fs, 2u, reply, &len, &res) ==
                   GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u && res.preset_changed);
            assert(gp100_patch_block_at(&rt.preset, 0u, &block) && block.footswitches == value && !block.enabled);
            assert(gp100_patch_validate(&rt.preset));
        }
        const gp100_preset_record_t untouched = rt.preset;
        const uint8_t toe[2] = {id, GP100_PATCH_FOOTSWITCH_EXP};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_FOOTSWITCH, toe, 2u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_PARAMETER && !res.preset_changed);
        const uint8_t too_big[2] = {id, GP100_PATCH_FOOTSWITCH_EXP + 1u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_FOOTSWITCH, too_big, 2u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        const uint8_t nobody[2] = {7u, 1u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_FOOTSWITCH, nobody, 2u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_BLOCK);
        assert(memcmp(&untouched, &rt.preset, sizeof(untouched)) == 0);

        gp100_patch_expression_t link = {.block_id = id, .parameter = 0u};
        assert(gp100_effect_parameter_rule(block.family, block.algorithm, 0u, block.parameters, &rule));
        link.heel = rule.minimum;
        link.toe = rule.maximum;
        assert(gp100_patch_expression_set(&rt.preset, &link));
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_FOOTSWITCH, toe, 2u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        assert(gp100_patch_block_at(&rt.preset, 0u, &block) &&
               block.footswitches == GP100_PATCH_FOOTSWITCH_EXP && gp100_patch_validate(&rt.preset));
        const uint8_t plus[2] = {id, 2u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_FOOTSWITCH, plus, 2u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        assert(gp100_patch_block_at(&rt.preset, 0u, &block) && block.footswitches == 2u);
        assert(gp100_patch_expression_set(&rt.preset, NULL));
    }

    /* REPLACE BLOCK: another algorithm in the same family; bad algorithm rejected */
    const uint8_t replace[4] = {0u, (uint8_t)GP100_EFFECT_PRE_FX, 1u, 0u};
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_REPLACE_BLOCK, replace, 4u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
    assert(gp100_patch_block_at(&rt.preset, 0u, &block) && block.algorithm == 1u);
    const uint8_t replace_bad[4] = {0u, (uint8_t)GP100_EFFECT_PRE_FX, 0x7fu, 0x7fu};
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_REPLACE_BLOCK, replace_bad, 4u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_REJECTED);
    assert(gp100_patch_block_at(&rt.preset, 0u, &block) && block.algorithm == 1u);

    /* INSERT / MOVE / REMOVE / SET_EXPRESSION / NEW_PATCH */
    {
        const uint8_t ins[4] = {1u, (uint8_t)GP100_EFFECT_PRE_FX, 0u, 0u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_INSERT_BLOCK, ins, 4u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        assert(gp100_patch_count(&rt.preset) == 2u);
        const uint8_t ins_far[4] = {9u, (uint8_t)GP100_EFFECT_PRE_FX, 0u, 0u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_INSERT_BLOCK, ins_far, 4u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        gp100_patch_block_t first, second;
        assert(gp100_patch_block_at(&rt.preset, 0u, &first) && gp100_patch_block_at(&rt.preset, 1u, &second));
        const uint8_t mv[2] = {0u, 1u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_MOVE_BLOCK, mv, 2u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        gp100_patch_block_t now;
        assert(gp100_patch_block_at(&rt.preset, 0u, &now) && now.id == second.id);
        const uint8_t mv_bad[2] = {0u, 5u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_MOVE_BLOCK, mv_bad, 2u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_BLOCK);
        /* expression: link parameter 0 of the block at position 0, then clear */
        assert(gp100_effect_parameter_rule(second.family, second.algorithm, 0u, second.parameters, &rule));
        const uint32_t h = f2u(rule.minimum), t = f2u(rule.maximum);
        const uint8_t ex[10] = {second.id, 0u, (uint8_t)h, (uint8_t)(h >> 8), (uint8_t)(h >> 16),
                                (uint8_t)(h >> 24), (uint8_t)t, (uint8_t)(t >> 8), (uint8_t)(t >> 16),
                                (uint8_t)(t >> 24)};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_EXPRESSION, ex, 10u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        gp100_patch_expression_t link;
        assert(gp100_patch_expression_get(&rt.preset, &link, NULL) && link.block_id == second.id);
        uint8_t ex_bad[10];
        memcpy(ex_bad, ex, sizeof(ex));
        ex_bad[0] = 0x7fu;
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_EXPRESSION, ex_bad, 10u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_BLOCK);
        const uint8_t clear[1] = {0xffu};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_EXPRESSION, clear, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        assert(!gp100_patch_expression_get(&rt.preset, &link, NULL));
        /* The last byte says which of the three links; [0xff, link] takes one off. */
        uint8_t more[11];
        memcpy(more, ex, sizeof(ex));
        more[10] = 2u;                              /* the first free one */
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_EXPRESSION, more, 11u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        more[0] = first.id;
        more[10] = 1u;
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_EXPRESSION, more, 11u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        assert(gp100_patch_expression_at(&rt.preset, 0u, &link, NULL) && link.block_id == second.id);
        assert(gp100_patch_expression_at(&rt.preset, 1u, &link, NULL) && link.block_id == first.id);
        more[10] = GP100_PATCH_EXPRESSION_LINKS;
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_EXPRESSION, more, 11u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        const uint8_t clear_one[2] = {0xffu, 0u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_EXPRESSION, clear_one, 2u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        assert(gp100_patch_expression_at(&rt.preset, 0u, &link, NULL) && link.block_id == first.id);
        assert(!gp100_patch_expression_at(&rt.preset, 1u, NULL, NULL));
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_EXPRESSION, clear, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u && !gp100_patch_expression_get(&rt.preset, NULL, NULL));
        /* CABINET_DELETE only leaves a job for the main loop. */
        {
            uint8_t slot = GP100_CABINET_USER_COUNT;
            assert(!gp100_og_edit_take_cabinet_delete(&slot));
            assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_CABINET_DELETE, &slot, 1u, reply, &len, &res) ==
                   GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST && !gp100_og_edit_take_cabinet_delete(&slot));
            slot = 7u;
            assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_CABINET_DELETE, &slot, 1u, reply, &len, &res) ==
                   GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u && !res.preset_changed);
            slot = 0u;
            assert(gp100_og_edit_take_cabinet_delete(&slot) && slot == 7u && !gp100_og_edit_take_cabinet_delete(&slot));
        }
        const uint8_t rm[1] = {0u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_REMOVE_BLOCK, rm, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_REMOVE_BLOCK, rm, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        assert(gp100_patch_count(&rt.preset) == 0u);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_REMOVE_BLOCK, rm, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_BLOCK);
        /* empty chain can be filled again */
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_INSERT_BLOCK, ins, 4u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        const uint8_t ins0[4] = {0u, (uint8_t)GP100_EFFECT_PRE_FX, 0u, 0u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_INSERT_BLOCK, ins0, 4u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
    }

    /* SET_FIELDS: name, level, tempo */
    {
        uint8_t f[16] = {'M', 'y', ' ', 'T', 'o', 'n', 'e', 0, 0, 0, 0, 0, 55u, 0u, 100u, 0u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_FIELDS, f, 16u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        char name[GP100_PRESET_NAME_SIZE + 1u];
        gp100_preset_name(&rt.preset, name);
        assert(strcmp(name, "My Tone") == 0 && gp100_preset_level(&rt.preset) == 55u &&
               gp100_preset_tempo_bpm(&rt.preset) == 100u && gp100_patch_is_native(&rt.preset));
        f[14] = 10u;                                       /* tempo 10: refused, nothing changed */
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_FIELDS, f, 16u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_PARAMETER);
        f[14] = 100u; f[0] = 0x07u;                        /* control character */
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_FIELDS, f, 16u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        f[0] = 'A'; f[11] = 'x';                           /* 12 characters: no terminator */
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_FIELDS, f, 16u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        gp100_preset_name(&rt.preset, name);
        assert(strcmp(name, "My Tone") == 0);
    }

    /* SET_PEDAL_VOLUME: the volume at both ends of the expression pedal, in the edit buffer only */
    {
        const struct { float heel, toe; uint8_t status; } tries[] = {
            {99.0f, 99.0f, GP100_OG_EDIT_OK}, {30.0f, 80.0f, GP100_OG_EDIT_OK}, {-1.0f, 99.0f, GP100_OG_EDIT_BAD_PARAMETER},
            {0.0f, 99.5f, GP100_OG_EDIT_BAD_PARAMETER}, {NAN, 99.0f, GP100_OG_EDIT_BAD_PARAMETER}, {0.0f, 99.0f, GP100_OG_EDIT_OK}};
        float want[2] = {0.0f, 99.0f}, low, high;
        for (size_t i = 0u; i < sizeof(tries) / sizeof(tries[0]); ++i) {
            const uint32_t h = f2u(tries[i].heel), t = f2u(tries[i].toe);
            const uint8_t v[8] = {(uint8_t)h, (uint8_t)(h >> 8), (uint8_t)(h >> 16), (uint8_t)(h >> 24),
                                  (uint8_t)t, (uint8_t)(t >> 8), (uint8_t)(t >> 16), (uint8_t)(t >> 24)};
            const bool good = tries[i].status == GP100_OG_EDIT_OK;
            assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_PEDAL_VOLUME, v, 8u, reply, &len, &res) ==
                   GP100_SYSEX_LIVE_RESPONSE && reply[0] == tries[i].status);
            assert(res.pedal_volume_changed == good && res.preset_changed == good);
            if (good) {
                want[0] = tries[i].heel;
                want[1] = tries[i].toe;
            }
            assert(gp100_preset_control_range(&rt.preset, GP100_CONTROL_RANGE_VOLUME, &low, &high) && low == want[0] && high == want[1]);
        }
        const uint8_t none[7] = {0u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_PEDAL_VOLUME, none, 7u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST && !res.pedal_volume_changed);
    }

    /* SAVE asks the application to save the current slot (no flash write here) */
    assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SAVE, NULL, 0u, reply, &len, &res) ==
           GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
    assert(res.save_user_preset_requested && res.save_user_preset_index == rt.ui.logical_preset);

    /* SAVE AS stores a copy under a new name in ANOTHER slot; the edit buffer and its unsaved mark stay as they are */
    {
        uint8_t req[13];
        char before[GP100_PRESET_NAME_SIZE + 1u], after[GP100_PRESET_NAME_SIZE + 1u];
        const bool modified_before = rt.preset_modified;
        const gp100_preset_record_t buffer_before = rt.preset;
        gp100_preset_name(&rt.preset, before);

        memset(req, 0, sizeof(req));
        memcpy(&req[1], "Copy Name", 9u);
        req[0] = (uint8_t)(rt.ui.logical_preset + 1u);
        memset(&res, 0, sizeof(res));
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SAVE_AS, req, sizeof(req), reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        assert(res.save_user_preset_requested && res.save_copy_requested &&
               res.save_user_preset_index == rt.ui.logical_preset + 1u &&
               strcmp(res.save_copy_name, "Copy Name") == 0);
        assert(memcmp(&rt.preset, &buffer_before, sizeof(buffer_before)) == 0 &&
               rt.preset_modified == modified_before);
        gp100_preset_name(&rt.preset, after);
        assert(strcmp(before, after) == 0);

        /* same slot, slot out of range, empty or non-printable name: refused, nothing requested */
        uint8_t bad[13];
        memcpy(bad, req, sizeof(bad));
        bad[0] = (uint8_t)rt.ui.logical_preset;
        memset(&res, 0, sizeof(res));
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SAVE_AS, bad, sizeof(bad), reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST &&
               !res.save_user_preset_requested);
        memcpy(bad, req, sizeof(bad));
        bad[0] = GP100_USER_PRESETS;
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SAVE_AS, bad, sizeof(bad), reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        memcpy(bad, req, sizeof(bad));
        bad[1] = 0u;
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SAVE_AS, bad, sizeof(bad), reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        memcpy(bad, req, sizeof(bad));
        bad[2] = 0x07u;
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SAVE_AS, bad, sizeof(bad), reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        assert(!res.save_user_preset_requested);
    }

    /* a Valeton-format patch is refused with NOT_NATIVE and left untouched */
    {
        static gp100_firmware_runtime_t old;
        gp100_preset_record_t preset;
        gp100_settings_record_t settings;
        assert(gp100_make_development_preset(&preset, "Valeton"));
        assert(gp100_make_development_settings(&settings));
        assert(gp100_firmware_runtime_init(&old, 0u, &preset, &settings, g_storage, 128u, 0u, 239u));
        const gp100_preset_record_t snapshot = old.preset;
        set_param(&old, 0u, 0u, 0.5f, reply, &len, &res);
        assert(reply[0] == GP100_OG_EDIT_NOT_NATIVE);
        assert(memcmp(&snapshot, &old.preset, sizeof(snapshot)) == 0);
        /* NEW_PATCH turns it into an empty native patch */
        assert(send(&old, NULL, 0x12, GP100_OG_EDIT_NEW_PATCH, NULL, 0u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u);
        assert(gp100_patch_is_native(&old.preset) && gp100_patch_count(&old.preset) == 0u);
    }
    /* USB sound card switch (protocol 7): reaches the firmware's handler, works with any preset, rejects bad values */
    {
        gp100_firmware_runtime_t rt;
        uint8_t reply[256];
        size_t len = 0u;
        gp100_sysex_live_result_t res;
        init(&rt);
        gp100_og_edit_set_usb_audio_handler(fake_usb_audio);
        g_usb_allowed = true;
        const uint8_t off = 0u, on = 1u, bad = 2u;
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_USB_AUDIO, &off, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_OK && !g_usb_allowed);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_USB_AUDIO, &on, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_OK && g_usb_allowed);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_USB_AUDIO, &bad, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST && g_usb_allowed);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_USB_AUDIO, NULL, 0u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        gp100_og_edit_set_usb_audio_handler(NULL);
        /* the computer instead of the guitar (protocol 15): the same rules, and refused without a handler */
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_INPUT, &on, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        gp100_og_edit_set_input_handler(fake_input);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_INPUT, &on, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_OK && g_computer_plays && g_usb_allowed);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_INPUT, &bad, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST && g_computer_plays);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_INPUT, &off, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_OK && !g_computer_plays);
        gp100_og_edit_set_input_handler(NULL);
    }
    /* DSP limits for experiments (protocol 8) */
    {
        gp100_firmware_runtime_t rt;
        uint8_t reply[256];
        size_t len = 0u;
        gp100_sysex_live_result_t res;
        init(&rt);
        const unsigned standalone = gp100_patch_cpu_budget_standalone(), usb = gp100_patch_cpu_budget_usb_audio();
        const uint8_t ok[2] = {90u, 40u}, bad[2] = {30u, 40u}, one[1] = {90u};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_DSP_LIMIT, ok, 2u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_OK);
        assert(gp100_patch_cpu_budget_standalone() == 90u && gp100_patch_cpu_budget_usb_audio() == 40u);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_DSP_LIMIT, bad, 2u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_PARAMETER);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_DSP_LIMIT, one, 1u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_REQUEST);
        assert(gp100_patch_cpu_budget_standalone() == 90u);
        const uint8_t full[] = {61u, 30u, 1u}, automatic[] = {61u, 30u, 0u};
        const uint8_t invalid[][3] = {{90u, 40u, 1u}, {60u, 61u, 1u}, {61u, 30u, 2u}};
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_DSP_LIMIT, full, 3u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[0] == 0u && res.settings_changed && !res.preset_changed);
        assert(gp100_patch_cpu_budget_standalone() == 61u && gp100_patch_cpu_budget_usb_audio() == 61u);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_DSP_LIMIT, full, 3u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && !res.settings_changed);
        for (size_t i = 0; i < 3u; ++i) {
            assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_DSP_LIMIT, invalid[i], 3u, reply, &len, &res) ==
                   GP100_SYSEX_LIVE_RESPONSE && reply[0] == GP100_OG_EDIT_BAD_PARAMETER && !res.settings_changed);
        }
        assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_HELLO, NULL, 0u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && memcmp(reply + 7, full, 3u) == 0);
        /* The last byte: which effect names the pedal shows. */
        gp100_effect_names_set_classic(true);
        assert(send(&rt, NULL, 0x11, GP100_OG_EDIT_HELLO, NULL, 0u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && reply[10] == 1u);
        gp100_effect_names_set_classic(false);
        assert(send(&rt, NULL, 0x12, GP100_OG_EDIT_SET_DSP_LIMIT, automatic, 3u, reply, &len, &res) ==
               GP100_SYSEX_LIVE_RESPONSE && res.settings_changed);
        assert(gp100_patch_cpu_budget_usb_audio() == 30u);
        assert(gp100_patch_set_budgets(standalone, usb));
    }
    test_settings();
    test_pedal_and_order();
    test_looper();
    test_outputs();
    test_tuner();
    puts("og edit ok");
    return 0;
}
