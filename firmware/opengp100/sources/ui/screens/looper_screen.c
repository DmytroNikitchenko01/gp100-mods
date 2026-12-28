#include "looper_screen.h"

#include "play_screen.h"
#include "ui/ui_palette.h"

#include "protocol/midi/midi_cc.h"
#include "protocol/midi/midi_message.h"
#include "storage/preset_record.h"

#include <stddef.h>
#include <string.h>

enum {
    kPanelMaxLevel = 99,
    kBarLabelX = 3,      /* "DRUM" / "LOOP" labels left of the two bars */
    kBarX = 32,
    kBarWidth = 124,
    kStatusY = 17,
    kDrumRowY = 31,      /* label text y; the bars sit just below the label tops */
    kLoopRowY = 41,
    kBottomY = 98,
};

static bool engine_is_valid(const gp100_looper_engine_t *engine)
{
    return engine != NULL && engine->sample_rate_hz != 0u &&
           engine->record_level <= GP100_LOOPER_MAX_LEVEL &&
           engine->playback_level <= GP100_LOOPER_MAX_LEVEL &&
           (engine->position == GP100_LOOPER_PRE_EFFECTS ||
            engine->position == GP100_LOOPER_POST_EFFECTS) &&
           (uint32_t)engine->state <=
               (uint32_t)GP100_LOOPER_STOPPED;
}

bool gp100_looper_screen_default_theme(
    gp100_looper_screen_theme_t *theme,
    const gp100_bitmap_font_t *regular_font,
    const gp100_bitmap_font_t *small_font)
{
    if (theme == NULL || regular_font == NULL) {
        return false;
    }
    theme->regular_font = regular_font;
    theme->small_font = small_font != NULL ? small_font : regular_font;
    theme->background_rgb565 = GP100_UI_BACKGROUND;
    theme->foreground_rgb565 = GP100_UI_FOREGROUND;
    theme->panel_rgb565 = GP100_UI_PANEL;
    theme->control_rgb565 = GP100_UI_CONTROL;
    theme->accent_rgb565 = GP100_UI_ACCENT;
    theme->record_rgb565 = GP100_UI_DANGER;
    theme->play_rgb565 = GP100_UI_PLAYBACK;
    theme->track_rgb565 = GP100_UI_TRACK;
    return true;
}

const char *gp100_looper_screen_status(
    const gp100_looper_screen_snapshot_t *snapshot)
{
    if (snapshot == NULL || !engine_is_valid(snapshot->engine)) {
        return NULL;
    }
    if (snapshot->clear_feedback) {
        return "Clean";
    }
    if (snapshot->engine->count_in_wait) {
        return "Count-in";
    }
    switch (snapshot->engine->state) {
    case GP100_LOOPER_RECORDING:
    case GP100_LOOPER_OVERDUBBING:
        return "Recording";
    case GP100_LOOPER_PLAYING:
        return "Playing";
    case GP100_LOOPER_STOPPED:
        return "Stop";
    case GP100_LOOPER_IDLE:
        return snapshot->engine->recorded_samples == 0u ? "Empty" : "Stop";
    default:
        return NULL;
    }
}

static uint8_t adjust_level(uint8_t value,
                            bool increase,
                            uint16_t detent_count)
{
    unsigned adjusted;

    if (increase) {
        adjusted = (unsigned)value + detent_count;
        return (uint8_t)(adjusted > kPanelMaxLevel
                             ? kPanelMaxLevel
                             : adjusted);
    }
    return detent_count > value ? 0u : (uint8_t)(value - detent_count);
}

static bool store_looper_setting(
    gp100_settings_record_t *settings,
    gp100_settings_field_t field,
    uint16_t value)
{
    if (!gp100_settings_set_i16(settings, field, (int16_t)value)) {
        return false;
    }
    gp100_settings_update_crc(settings);
    return true;
}

bool gp100_looper_screen_adjust(
    gp100_looper_engine_t *engine,
    gp100_settings_record_t *settings,
    uint16_t *logical_preset_index,
    gp100_looper_screen_control_t control,
    bool increase,
    uint16_t detent_count)
{
    uint8_t record_level;
    uint8_t playback_level;

    if (engine == NULL || settings == NULL ||
        logical_preset_index == NULL ||
        *logical_preset_index >= GP100_MIDI_PRESET_COUNT ||
        (unsigned)control >
            (unsigned)GP100_LOOPER_SCREEN_PRESET) {
        return false;
    }
    record_level = engine->record_level_target;
    playback_level = engine->playback_level_target;
    switch (control) {
    case GP100_LOOPER_SCREEN_RECORD_LEVEL:
        record_level = adjust_level(
            record_level, increase, detent_count);
        return gp100_looper_set_levels(
                   engine, record_level, playback_level) &&
               store_looper_setting(
                   settings, GP100_SETTINGS_LOOP_RECORD_VOLUME,
                   record_level);
    case GP100_LOOPER_SCREEN_POSITION: {
        gp100_looper_position_t position = increase
            ? GP100_LOOPER_PRE_EFFECTS
            : GP100_LOOPER_POST_EFFECTS;

        return gp100_looper_set_position(engine, position) &&
               store_looper_setting(
                   settings, GP100_SETTINGS_LOOPER_POSITION,
                   (uint16_t)position);
    }
    case GP100_LOOPER_SCREEN_PLAYBACK_LEVEL:
        playback_level = adjust_level(
            playback_level, increase, detent_count);
        return gp100_looper_set_levels(
                   engine, record_level, playback_level) &&
               store_looper_setting(
                   settings, GP100_SETTINGS_LOOP_PLAYBACK_VOLUME,
                   playback_level);
    case GP100_LOOPER_SCREEN_PRESET:
        /* Round and round, like PARA on Play. */
        *logical_preset_index = (uint16_t)((*logical_preset_index +
            (increase ? 1u : GP100_USER_PRESETS - 1u)) % GP100_USER_PRESETS);
        return true;
    default:
        return false;
    }
}

static bool stop_from_any_active_state(
    gp100_looper_engine_t *engine,
    bool *changed)
{
    bool first_changed = false;
    bool second_changed = false;

    if (engine->state == GP100_LOOPER_RECORDING ||
        engine->state == GP100_LOOPER_OVERDUBBING) {
        if (!gp100_looper_handle_event(
                engine, GP100_LOOPER_PLAY, &first_changed)) {
            return false;
        }
    }
    if (engine->end_samples != 0u) {
        engine->stop_at_end = true;
    }
    if (engine->state == GP100_LOOPER_PLAYING &&
        !gp100_looper_handle_event(
            engine, GP100_LOOPER_STOP, &second_changed)) {
        return false;
    }
    if (changed != NULL) {
        *changed = first_changed || second_changed;
    }
    return true;
}

bool gp100_looper_screen_handle_footswitch(
    gp100_looper_engine_t *engine,
    gp100_looper_footswitch_t footswitch,
    bool long_press,
    bool *changed,
    bool *clear_feedback)
{
    gp100_looper_event_t event;
    bool local_changed = false;

    if (engine == NULL ||
        (unsigned)footswitch >
            (unsigned)GP100_LOOPER_FOOTSWITCH_STOP_CLEAR) {
        return false;
    }
    if (clear_feedback != NULL) {
        *clear_feedback = false;
    }
    if (footswitch == GP100_LOOPER_FOOTSWITCH_STOP_CLEAR) {
        if (!long_press) {
            return stop_from_any_active_state(engine, changed);
        }
        if (!gp100_looper_handle_event(
                engine, GP100_LOOPER_CLEAR, &local_changed)) {
            return false;
        }
        if (clear_feedback != NULL) {
            *clear_feedback = local_changed;
        }
    } else {
        if (long_press) {
            return false;
        }
        event = (engine->state == GP100_LOOPER_IDLE ||
                 engine->state == GP100_LOOPER_PLAYING)
            ? GP100_LOOPER_RECORD_OR_OVERDUB
            : GP100_LOOPER_PLAY;
        if (!gp100_looper_handle_event(
                engine, event, &local_changed)) {
            return false;
        }
    }
    if (changed != NULL) {
        *changed = local_changed;
    }
    return true;
}

static int16_t setting_or_zero(const gp100_settings_record_t *settings,
                               gp100_settings_field_t field)
{
    int16_t value = 0;

    return gp100_settings_get_i16(settings, field, &value) ? value : 0;
}

void gp100_looper_screen_apply_settings(
    gp100_looper_engine_t *engine,
    const gp100_settings_record_t *settings)
{
    if (engine == NULL || settings == NULL) {
        return;
    }
    const int16_t sync = setting_or_zero(settings, GP100_SETTINGS_LOOPER_SYNC);
    engine->sync_grid = sync >= 0 && sync <= 3 ? (uint8_t)sync : 0u;
}

bool gp100_looper_drums_in(const gp100_settings_record_t *settings)
{
    return setting_or_zero(settings, GP100_SETTINGS_LOOPER_DRUMS_OUT) != 1;
}

bool gp100_looper_screen_follow_drums(const gp100_looper_engine_t *engine,
                                      const gp100_settings_record_t *settings,
                                      uint8_t *last_state,
                                      bool *drum_enabled)
{
    if (engine == NULL || settings == NULL || last_state == NULL || drum_enabled == NULL) {
        return false;
    }
    const gp100_looper_state_t state = engine->state;
    const uint8_t seen = *last_state;

    *last_state = (uint8_t)(state + 1);
    if (seen == 0u || seen == (uint8_t)(state + 1)) {
        return false;
    }
    const gp100_looper_state_t before = (gp100_looper_state_t)(seen - 1u);
    const bool was_running = before == GP100_LOOPER_RECORDING || before == GP100_LOOPER_PLAYING ||
                             before == GP100_LOOPER_OVERDUBBING;
    bool want = *drum_enabled;

    if (before == GP100_LOOPER_IDLE && state == GP100_LOOPER_RECORDING) {
        want = gp100_looper_drums_in(settings);          /* a new take */
    } else if (was_running && (state == GP100_LOOPER_STOPPED || state == GP100_LOOPER_IDLE)) {
        want = false;                                    /* STOP, CLEAR, a cancelled count-in */
    } else if (before == GP100_LOOPER_STOPPED && state == GP100_LOOPER_PLAYING) {
        want = gp100_looper_drums_in(settings);          /* PLAY: together from beat 1 */
    }
    if (want == *drum_enabled) {
        return false;
    }
    *drum_enabled = want;
    return true;
}

bool gp100_looper_screen_press(gp100_looper_engine_t *engine, const gp100_settings_record_t *settings,
                               gp100_looper_button_t button, bool *clear_feedback)
{
    bool changed;

    if (engine == NULL || settings == NULL || (unsigned)button > GP100_LOOPER_BUTTON_UNDO) {
        return false;
    }
    if (button == GP100_LOOPER_BUTTON_UNDO) {
        return gp100_looper_undo(engine);
    }
    if (button != GP100_LOOPER_BUTTON_RECORD_PLAY) {
        return gp100_looper_screen_handle_footswitch(engine, GP100_LOOPER_FOOTSWITCH_STOP_CLEAR,
                                                     button == GP100_LOOPER_BUTTON_CLEAR, &changed, clear_feedback);
    }
    const bool starts_new = engine->state == GP100_LOOPER_IDLE &&
                            engine->recorded_samples == 0u && !engine->count_in_wait;
    const bool ends_first_take = engine->state == GP100_LOOPER_RECORDING &&
                                 !engine->count_in_wait &&
                                 setting_or_zero(settings, GP100_SETTINGS_LOOPER_DUB_AFTER_REC) == 1;
    if (!gp100_looper_screen_handle_footswitch(engine, GP100_LOOPER_FOOTSWITCH_RECORD_PLAY,
                                               false, &changed, clear_feedback)) {
        return false;
    }
    /* After rec: Overdub. The audio callback starts the overdub when the take has ended
     * (a synced take ends on the grid) and its fade has run; see dub_at_end. */
    if (ends_first_take && (engine->state == GP100_LOOPER_PLAYING ||
                            engine->state == GP100_LOOPER_RECORDING)) {
        engine->dub_at_end = true;
    }
    /* A new take waits for the count-in, or for the drums to start from the top
     * (the audio callback ends the wait; the drums follow, see follow_drums). */
    if (starts_new && engine->state == GP100_LOOPER_RECORDING &&
        (gp100_looper_drums_in(settings) ||
         setting_or_zero(settings, GP100_SETTINGS_DRUM_COUNT_IN) == 1)) {
        engine->count_in_wait = true;
    }
    return true;
}

bool gp100_looper_screen_take_settings(gp100_looper_engine_t *engine, const gp100_settings_record_t *before,
                                       const gp100_settings_record_t *settings, bool *drum_enabled)
{
    const int16_t record = setting_or_zero(settings, GP100_SETTINGS_LOOP_RECORD_VOLUME);
    const int16_t play = setting_or_zero(settings, GP100_SETTINGS_LOOP_PLAYBACK_VOLUME);
    const int16_t position = setting_or_zero(settings, GP100_SETTINGS_LOOPER_POSITION);
    const bool in = gp100_looper_drums_in(settings);
    const bool running = engine->state == GP100_LOOPER_RECORDING ||
                         engine->state == GP100_LOOPER_PLAYING ||
                         engine->state == GP100_LOOPER_OVERDUBBING;

    gp100_looper_screen_apply_settings(engine, settings);
    if (in != gp100_looper_drums_in(before) && (!in || running)) {
        *drum_enabled = in;
    }
    if ((record != setting_or_zero(before, GP100_SETTINGS_LOOP_RECORD_VOLUME) ||
         play != setting_or_zero(before, GP100_SETTINGS_LOOP_PLAYBACK_VOLUME)) &&
        !gp100_looper_set_levels(engine, (uint8_t)record, (uint8_t)play)) {
        return false;
    }
    /* Another position clears the loop: only when it is this setting that changed. */
    return position == setting_or_zero(before, GP100_SETTINGS_LOOPER_POSITION) ||
           gp100_looper_set_position(engine, position == 1 ? GP100_LOOPER_PRE_EFFECTS : GP100_LOOPER_POST_EFFECTS);
}

gp100_looper_event_result_t gp100_looper_screen_handle_event(
    gp100_looper_engine_t *engine,
    gp100_settings_record_t *settings,
    uint16_t *logical_preset_index,
    bool *drum_enabled,
    gp100_loop_drums_menu_t *menu,
    const gp100_event_t *event,
    bool *pair_release_guard,
    bool *clear_feedback,
    gp100_ui_mode_t *next_mode)
{
    gp100_ui_control_event_t decoded;
    gp100_ui_mode_t target;

    if (engine == NULL || settings == NULL || logical_preset_index == NULL ||
        drum_enabled == NULL || menu == NULL || event == NULL || pair_release_guard == NULL ||
        clear_feedback == NULL || next_mode == NULL ||
        !gp100_decode_ui_control_event(event, &decoded)) {
        return GP100_LOOPER_EVENT_INVALID;
    }
    *clear_feedback = false;
    if (menu->open) {
        /* LOOP + DRUMS menu; the footswitches and the other buttons keep working. */
        switch (gp100_loop_drums_menu_handle(menu, settings, &decoded)) {
        case GP100_LOOP_DRUMS_MENU_INVALID: return GP100_LOOPER_EVENT_INVALID;
        case GP100_LOOP_DRUMS_MENU_SWALLOWED: return GP100_LOOPER_EVENT_UNHANDLED;
        case GP100_LOOP_DRUMS_MENU_VIEW: return GP100_LOOPER_EVENT_MENU_CHANGED;
        case GP100_LOOP_DRUMS_MENU_SETTINGS:
            gp100_looper_screen_apply_settings(engine, settings);
            return GP100_LOOPER_EVENT_SETTINGS_CHANGED;
        case GP100_LOOP_DRUMS_MENU_EDIT_TONE:
            *next_mode = GP100_UI_MODE_EDIT;
            return GP100_LOOPER_EVENT_MODE_CHANGED;
        default: break;
        }
    }
    if (decoded.kind == GP100_UI_CONTROL_ENCODER) {
        gp100_looper_screen_control_t control =
            (gp100_looper_screen_control_t)decoded.control;

        if (decoded.control > GP100_ENCODER_PARA ||
            !gp100_looper_screen_adjust(
                engine, settings, logical_preset_index, control,
                decoded.action == GP100_BUTTON_PRESS,
                decoded.amount)) {
            return GP100_LOOPER_EVENT_INVALID;
        }
        return control == GP100_LOOPER_SCREEN_PRESET
            ? GP100_LOOPER_EVENT_PRESET_SELECTED
            : GP100_LOOPER_EVENT_SETTINGS_CHANGED;
    }
    if (decoded.kind == GP100_UI_CONTROL_FOOTSWITCH_PAIR) {
        if (decoded.action != GP100_BUTTON_RELEASE) {
            return GP100_LOOPER_EVENT_UNHANDLED;
        }
        if (*pair_release_guard) {
            *pair_release_guard = false;
            return GP100_LOOPER_EVENT_PAIR_RELEASE_GUARDED;
        }
        menu->open = false;
        *next_mode = GP100_UI_MODE_PLAY;
        return GP100_LOOPER_EVENT_MODE_CHANGED;
    }
    if (decoded.kind != GP100_UI_CONTROL_BUTTON) {
        return GP100_LOOPER_EVENT_UNHANDLED;
    }
    if (decoded.control == GP100_BUTTON_PARA &&
        decoded.action == GP100_BUTTON_RELEASE) {
        /* Quick way to step Sync (also in the menu); it is saved. */
        if (!gp100_loop_drums_menu_step(settings, GP100_LOOP_DRUMS_ROW_SYNC, 1, true)) {
            return GP100_LOOPER_EVENT_INVALID;
        }
        gp100_looper_screen_apply_settings(engine, settings);
        return GP100_LOOPER_EVENT_SETTINGS_CHANGED;
    }
    /* A second tap within 0.4 s comes as DOUBLE_PRESS: for the looper it is just a press. */
    if (decoded.action == GP100_BUTTON_DOUBLE_PRESS &&
        (decoded.control == GP100_BUTTON_FOOTSWITCH_MINUS ||
         decoded.control == GP100_BUTTON_FOOTSWITCH_PLUS)) {
        decoded.action = GP100_BUTTON_PRESS;
    }
    if (decoded.control == GP100_BUTTON_FOOTSWITCH_MINUS &&
        decoded.action == GP100_BUTTON_PRESS) {
        if (!gp100_looper_screen_press(engine, settings, GP100_LOOPER_BUTTON_RECORD_PLAY, clear_feedback)) {
            return GP100_LOOPER_EVENT_INVALID;
        }
        return GP100_LOOPER_EVENT_ENGINE_ACTION;
    }
    if (decoded.control == GP100_BUTTON_FOOTSWITCH_PLUS &&
        (decoded.action == GP100_BUTTON_PRESS ||
         decoded.action == GP100_BUTTON_HOLD)) {
        if (!gp100_looper_screen_press(
                engine, settings,
                decoded.action == GP100_BUTTON_HOLD ? GP100_LOOPER_BUTTON_CLEAR : GP100_LOOPER_BUTTON_STOP,
                clear_feedback)) {
            return GP100_LOOPER_EVENT_INVALID;
        }
        return GP100_LOOPER_EVENT_ENGINE_ACTION;
    }
    if (decoded.control == GP100_BUTTON_DRUM) {
        if (decoded.action == GP100_BUTTON_RELEASE) {
            /* DRUM puts the drums in or out of the loop (saved). They sound when the loop
             * runs: out = silent now; in = back at the loop start, or with REC / PLAY. */
            const bool in = !gp100_looper_drums_in(settings);
            const bool running = engine->state == GP100_LOOPER_RECORDING ||
                                 engine->state == GP100_LOOPER_PLAYING ||
                                 engine->state == GP100_LOOPER_OVERDUBBING;

            if (!store_looper_setting(settings, GP100_SETTINGS_LOOPER_DRUMS_OUT, in ? 0u : 1u)) {
                return GP100_LOOPER_EVENT_INVALID;
            }
            if (!in || running) {
                *drum_enabled = in;
            }
            return GP100_LOOPER_EVENT_DRUM_TOGGLED;
        }
        if (decoded.action == GP100_BUTTON_HOLD) {
            *next_mode = GP100_UI_MODE_DRUM;
            return GP100_LOOPER_EVENT_MODE_CHANGED;
        }
        return GP100_LOOPER_EVENT_UNHANDLED;
    }
    if (decoded.control == GP100_BUTTON_SAVE &&
        decoded.action == GP100_BUTTON_RELEASE) {
        target = GP100_UI_MODE_SAVE;
    } else if (decoded.control == GP100_BUTTON_GLOBAL &&
               decoded.action == GP100_BUTTON_RELEASE) {   /* not on press: a hold opens the guide */
        target = GP100_UI_MODE_GLOBAL;
    } else if (decoded.control == GP100_BUTTON_EXIT) {
        target = GP100_UI_MODE_PLAY;
    } else if (decoded.control == GP100_BUTTON_EDIT) {
        if (decoded.action != GP100_BUTTON_RELEASE) {
            return GP100_LOOPER_EVENT_UNHANDLED;
        }
        menu->open = true;
        return GP100_LOOPER_EVENT_MENU_CHANGED;
    } else {
        return GP100_LOOPER_EVENT_UNHANDLED;
    }
    menu->open = false;
    *next_mode = target;
    return GP100_LOOPER_EVENT_MODE_CHANGED;
}

static bool draw_text(gp100_display_canvas_t *canvas,
                      const gp100_bitmap_font_t *font,
                      int32_t x,
                      int32_t y,
                      const char *text,
                      gp100_text_alignment_t alignment,
                      uint16_t foreground,
                      uint16_t background)
{
    gp100_text_style_t style = {
        foreground,
        background,
        alignment,
        true,
    };

    return gp100_display_draw_text(
        canvas, font, x, y, text, &style);
}

static void append_text(char *buffer,
                        size_t capacity,
                        size_t *length,
                        const char *text)
{
    while (*text != '\0' && *length + 1u < capacity) {
        buffer[*length] = *text;
        ++*length;
        ++text;
    }
    buffer[*length] = '\0';
}

static void format_unsigned(char *buffer, size_t capacity, uint32_t value)
{
    char reversed[10];
    size_t count = 0u;
    size_t output = 0u;

    do {
        reversed[count++] = (char)('0' + value % 10u);
        value /= 10u;
    } while (value != 0u && count < sizeof(reversed));
    while (count != 0u && output + 1u < capacity) {
        buffer[output++] = reversed[--count];
    }
    buffer[output] = '\0';
}

static size_t frame_count(const gp100_looper_engine_t *engine,
                          size_t samples)
{
    return engine->position == GP100_LOOPER_POST_EFFECTS
               ? samples / 2u
               : samples;
}

/* "12.3" (tenths, rounded); at most 999.9. */
static size_t format_tenths(char *out, size_t frames, uint32_t rate)
{
    uint32_t tenths = (uint32_t)(((uint64_t)frames * 10u + rate / 2u) / rate);
    char digits[8];
    size_t n = 0u;
    size_t length = 0u;

    if (tenths > 9999u) {
        tenths = 9999u;
    }
    do {
        digits[n++] = (char)('0' + tenths % 10u);
        tenths /= 10u;
    } while (tenths != 0u || n < 2u);
    while (n > 1u) {
        out[length++] = digits[--n];
    }
    out[length++] = '.';
    out[length++] = digits[0];
    out[length] = '\0';
    return length;
}

/* Recording: "2.6/45s" (so far / the most this Mode can hold).
 * A loop: "1.2/3.7s" (position / length). Count-in: "2/4" (beat / beats in the bar). */
static void format_time(char *out, const gp100_looper_engine_t *engine)
{
    const uint32_t rate = engine->sample_rate_hz;
    const size_t recorded = frame_count(engine, engine->recorded_samples);
    size_t length;

    if (engine->count_in_wait) {
        out[0] = (char)('0' + (engine->count_in_beat != 0u ? engine->count_in_beat : 1u));
        out[1] = '/';
        out[2] = (char)('0' + (engine->count_in_beats >= 2u && engine->count_in_beats <= 9u
                               ? engine->count_in_beats : 4u));
        out[3] = '\0';
        return;
    }
    if (engine->state == GP100_LOOPER_RECORDING || recorded == 0u) {
        const uint32_t max_seconds =
            (uint32_t)(frame_count(engine, engine->storage_capacity_samples) / rate);
        char number[4];

        length = format_tenths(out, engine->state == GP100_LOOPER_RECORDING ? recorded : 0u, rate);
        out[length++] = '/';
        format_unsigned(number, sizeof(number), max_seconds);
        for (size_t i = 0u; number[i] != '\0'; ++i) {
            out[length++] = number[i];
        }
    } else {
        length = format_tenths(out, frame_count(engine, engine->playback_position), rate);
        out[length++] = '/';
        length += format_tenths(out + length, recorded, rate);
    }
    out[length++] = 's';
    out[length] = '\0';
}

static uint16_t loop_bar_width(const gp100_looper_engine_t *engine)
{
    size_t numerator;
    size_t denominator;

    if (engine->state == GP100_LOOPER_RECORDING) {
        numerator = frame_count(engine, engine->recorded_samples);
        denominator = frame_count(engine, engine->storage_capacity_samples);
    } else {
        numerator = frame_count(engine, engine->playback_position);
        denominator = frame_count(engine, engine->recorded_samples);
    }
    if (denominator == 0u) {
        return 0u;
    }
    if (numerator >= denominator) {
        return kBarWidth;
    }
    return (uint16_t)(((uint64_t)numerator * kBarWidth) / denominator);
}

static bool format_preset(char *buffer,
                          size_t capacity,
                          uint16_t logical_index,
                          const char *name)
{
    size_t length = 0u;

    if (logical_index >= GP100_TOTAL_LOGICAL_PRESETS ||
        capacity < GP100_PRESET_CODE_SIZE + 2u) {
        return false;
    }
    if (!gp100_play_screen_patch_code(logical_index, buffer)) {
        return false;
    }
    length = strlen(buffer);
    if (name != NULL && name[0] != '\0') {
        buffer[length++] = ' ';
        buffer[length] = '\0';
        append_text(buffer, capacity, &length, name);
    } else {
        buffer[length] = '\0';
    }
    return true;
}

static uint16_t status_color(const gp100_looper_engine_t *engine,
                             const gp100_looper_screen_theme_t *theme)
{
    if (engine->state == GP100_LOOPER_RECORDING ||
        engine->state == GP100_LOOPER_OVERDUBBING) {
        return theme->record_rgb565;
    }
    if (engine->state == GP100_LOOPER_PLAYING) {
        return theme->play_rgb565;
    }
    return theme->foreground_rgb565;
}

static bool draw_bottom(gp100_display_canvas_t *canvas,
                        const gp100_looper_engine_t *engine,
                        const gp100_looper_screen_theme_t *theme)
{
    char record_level[4];
    char playback_level[4];
    const char *mode = engine->position == GP100_LOOPER_PRE_EFFECTS
                           ? "PRE"
                           : "POST";

    format_unsigned(record_level, sizeof(record_level), engine->record_level);
    format_unsigned(playback_level, sizeof(playback_level),
                    engine->playback_level);
    (void)gp100_display_fill_rect(
        canvas, 0, kBottomY, 160u, 30u, theme->panel_rgb565);
    (void)gp100_display_fill_rect(
        canvas, 3, 110, 45u, 5u, theme->track_rgb565);
    (void)gp100_display_fill_rect(
        canvas, 3, 110,
        (uint16_t)((45u * engine->record_level) /
                   kPanelMaxLevel),
        5u, theme->accent_rgb565);
    (void)gp100_display_fill_rect(
        canvas, 112, 110, 45u, 5u, theme->track_rgb565);
    (void)gp100_display_fill_rect(
        canvas, 112, 110,
        (uint16_t)((45u * engine->playback_level) /
                   kPanelMaxLevel),
        5u, theme->accent_rgb565);
    (void)gp100_display_fill_rect(
        canvas, 55, 109, 50u, 17u, theme->control_rgb565);

    return draw_text(canvas, theme->small_font, 25, 99, "Rec VOL",
                     GP100_TEXT_ALIGN_CENTER,
                     theme->foreground_rgb565, theme->panel_rgb565) &&
           draw_text(canvas, theme->small_font, 80, 99, "Mode",
                     GP100_TEXT_ALIGN_CENTER,
                     theme->foreground_rgb565, theme->panel_rgb565) &&
           draw_text(canvas, theme->small_font, 135, 99, "Play VOL",
                     GP100_TEXT_ALIGN_CENTER,
                     theme->foreground_rgb565, theme->panel_rgb565) &&
           draw_text(canvas, theme->regular_font, 25, 117, record_level,
                     GP100_TEXT_ALIGN_CENTER,
                     theme->foreground_rgb565, theme->panel_rgb565) &&
           draw_text(canvas, theme->regular_font, 80, 114, mode,
                     GP100_TEXT_ALIGN_CENTER,
                     theme->accent_rgb565, theme->control_rgb565) &&
           draw_text(canvas, theme->regular_font, 135, 117,
                     playback_level, GP100_TEXT_ALIGN_CENTER,
                     theme->foreground_rgb565, theme->panel_rgb565);
}

/* GP100_UI_ASSET_REPLACEMENT: screen composition and widget geometry. */
bool gp100_looper_screen_render(
    gp100_display_canvas_t *canvas,
    const gp100_looper_screen_snapshot_t *snapshot,
    const gp100_looper_screen_theme_t *theme)
{
    char preset[32];
    char time[16];
    const char *status;
    uint16_t color;
    uint16_t filled;
    const gp100_looper_engine_t *engine;

    if (canvas == NULL || snapshot == NULL || theme == NULL ||
        !engine_is_valid(snapshot->engine) || theme->regular_font == NULL ||
        theme->small_font == NULL ||
        canvas->width < GP100_UI_LOGICAL_WIDTH ||
        canvas->height < GP100_UI_LOGICAL_HEIGHT ||
        !format_preset(preset, sizeof(preset),
                       snapshot->logical_preset_index,
                       snapshot->preset_name)) {
        return false;
    }
    engine = snapshot->engine;
    status = gp100_looper_screen_status(snapshot);
    if (status == NULL) {
        return false;
    }
    color = snapshot->clear_feedback || engine->count_in_wait
                ? theme->foreground_rgb565
                : status_color(engine, theme);
    format_time(time, engine);

    (void)gp100_display_fill_rect(
        canvas, 0, 0, 160u, 128u, theme->background_rgb565);
    static const char *const labels[] = {"Sync OFF", "Sync 1/4", "Sync 1/8", "Sync 1/16"};
    if (!draw_text(canvas, theme->small_font, 2, 4, "PARA:",
                   GP100_TEXT_ALIGN_LEFT,
                   theme->foreground_rgb565, theme->background_rgb565) ||
        !draw_text(canvas, theme->small_font, 36, 4,
                   labels[engine->sync_grid],
                   GP100_TEXT_ALIGN_LEFT,
                   GP100_UI_MODE_LOOPER_COLOR, theme->background_rgb565) ||
        !draw_text(canvas, theme->regular_font, 20, kStatusY, status,
                   GP100_TEXT_ALIGN_LEFT, color,
                   theme->background_rgb565) ||
        !draw_text(canvas, theme->regular_font, 156, kStatusY, time,
                   GP100_TEXT_ALIGN_RIGHT,
                   theme->foreground_rgb565, theme->background_rgb565)) {
        return false;
    }
    (void)gp100_display_fill_rect(canvas, 7, kStatusY + 2, 9u, 9u, color);

    /* Two labelled bars: DRUM = where the drums are in their pattern (or the
     * count-in beats), LOOP = where the loop is (recording: how full the memory is). */
    {
        const bool counting = engine->count_in_beat != 0u;
        const bool drums = engine->drum_pattern_ticks != 0u || counting || engine->drum_waiting;
        /* Drum bar Hide removes the row (a count-in still shows). While the drums are silent
         * the row says what DRUM is set to: in the loop (and what starts them) or off. */
        const bool hide_drum = !counting && snapshot->drum_bar == GP100_LOOPER_DRUM_BAR_HIDE;
        const char *drum_note = drums ? NULL
                                : !snapshot->drums_in ? "off"
                                : engine->state == GP100_LOOPER_IDLE ? "plays with REC"
                                : engine->state == GP100_LOOPER_STOPPED ? "start with PLAY" : NULL;
        const uint16_t drum_color = drums || snapshot->drums_in ? GP100_UI_MODE_DRUM_COLOR
                                                                : GP100_UI_MUTED;
        const uint16_t loop_color = engine->recorded_samples != 0u ||
                                    engine->state == GP100_LOOPER_RECORDING
                                        ? color : GP100_UI_MUTED;

        if ((!hide_drum &&
             !draw_text(canvas, theme->small_font, kBarLabelX, kDrumRowY,
                        engine->drum_waiting ? "WAIT" : "DRUM", GP100_TEXT_ALIGN_LEFT,
                        drum_color, theme->background_rgb565)) ||
            !draw_text(canvas, theme->small_font, kBarLabelX, kLoopRowY, "LOOP",
                       GP100_TEXT_ALIGN_LEFT, loop_color, theme->background_rgb565)) {
            return false;
        }
        if (counting) {
            /* One block per beat of the bar, lit up to the current beat. */
            const uint16_t beats = engine->count_in_beats >= 2u && engine->count_in_beats <= 9u
                                       ? engine->count_in_beats : 4u;
            const uint16_t step = (uint16_t)(kBarWidth / beats);
            for (uint16_t beat = 0u; beat < beats; ++beat) {
                (void)gp100_display_fill_rect(
                    canvas, kBarX + (int32_t)beat * step, kDrumRowY + 2, (uint16_t)(step - 4u), 3u,
                    beat < engine->count_in_beat ? GP100_UI_MODE_DRUM_COLOR : theme->track_rgb565);
            }
        } else if (!hide_drum && drum_note != NULL) {
            (void)draw_text(canvas, theme->small_font, kBarX, kDrumRowY, drum_note,
                            GP100_TEXT_ALIGN_LEFT, GP100_UI_MUTED, theme->background_rgb565);
        } else if (!hide_drum) {
            (void)gp100_display_fill_rect(canvas, kBarX, kDrumRowY + 2, kBarWidth, 3u,
                                          theme->track_rgb565);
            if (engine->drum_pattern_ticks != 0u) {
                filled = (uint16_t)(((uint64_t)engine->drum_pattern_position * kBarWidth) /
                                    engine->drum_pattern_ticks);
                if (filled != 0u) {
                    (void)gp100_display_fill_rect(canvas, kBarX, kDrumRowY + 2, filled, 3u,
                                                  GP100_UI_MODE_DRUM_COLOR);
                }
            }
        }
        (void)gp100_display_fill_rect(canvas, kBarX, kLoopRowY + 1, kBarWidth, 5u,
                                      theme->track_rgb565);
        filled = engine->count_in_wait ? 0u : loop_bar_width(engine);
        if (filled != 0u) {
            (void)gp100_display_fill_rect(canvas, kBarX, kLoopRowY + 1, filled, 5u, color);
        }
    }

    (void)gp100_display_draw_line(
        canvas, 3, 50, 156, 50, theme->control_rgb565);
    (void)gp100_display_draw_line(
        canvas, 3, 68, 156, 68, theme->control_rgb565);
    if (snapshot->tempo_bpm != 0u) {
        /* The tempo the drums use, so a wrong BPM shows before recording. */
        char bpm[12];
        size_t length = 0u;
        const uint16_t tempo = snapshot->tempo_bpm;
        const bool global = snapshot->tempo_from_patch && snapshot->tempo_global;

        if (global) append_text(bpm, sizeof(bpm), &length, "G ");
        if (tempo >= 100u) bpm[length++] = (char)('0' + tempo / 100u % 10u);
        if (tempo >= 10u) bpm[length++] = (char)('0' + tempo / 10u % 10u);
        bpm[length++] = (char)('0' + tempo % 10u);
        append_text(bpm, sizeof(bpm), &length, " BPM");
        if (!draw_text(canvas, theme->regular_font, 5, 54, preset, GP100_TEXT_ALIGN_LEFT,
                       theme->foreground_rgb565, theme->background_rgb565) ||
            !draw_text(canvas, theme->regular_font, 155, 54, bpm, GP100_TEXT_ALIGN_RIGHT,
                       global ? GP100_UI_MODE_LOOPER_COLOR
                       : snapshot->tempo_from_patch ? theme->accent_rgb565 : GP100_UI_MODE_DRUM_COLOR,
                       theme->background_rgb565)) {
            return false;
        }
    } else if (!draw_text(canvas, theme->regular_font, 80, 54, preset,
                   GP100_TEXT_ALIGN_CENTER,
                   theme->foreground_rgb565, theme->background_rgb565)) {
        return false;
    }

    (void)gp100_display_fill_rect(
        canvas, 3, 72, 154u, 22u, theme->control_rgb565);
    (void)gp100_display_draw_line(
        canvas, 80, 74, 80, 92, theme->foreground_rgb565);
    if (!draw_text(canvas, theme->small_font, 22, 79, "REC",
                   GP100_TEXT_ALIGN_CENTER,
                   theme->record_rgb565, theme->control_rgb565) ||
        !draw_text(canvas, theme->small_font, 58, 79, "PLAY",
                   GP100_TEXT_ALIGN_CENTER,
                   theme->foreground_rgb565, theme->control_rgb565) ||
        !draw_text(canvas, theme->small_font, 103, 79, "STOP",
                   GP100_TEXT_ALIGN_CENTER,
                   theme->foreground_rgb565, theme->control_rgb565) ||
        !draw_text(canvas, theme->small_font, 137, 79, "CLEAR",
                   GP100_TEXT_ALIGN_CENTER,
                   theme->record_rgb565, theme->control_rgb565) ||
        !draw_bottom(canvas, snapshot->engine, theme)) {
        return false;
    }
    if (!snapshot->menu.open) {
        return true;
    }
    const gp100_loop_drums_menu_theme_t menu_theme = {
        theme->regular_font, theme->small_font, theme->background_rgb565,
        theme->foreground_rgb565, theme->panel_rgb565, theme->control_rgb565,
        theme->accent_rgb565, GP100_UI_MODE_LOOPER_COLOR};
    return gp100_loop_drums_menu_draw(canvas, &snapshot->menu, &menu_theme);
}
