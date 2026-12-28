/* No clicks: the whole audio callback with a low sine going in, a setting or a press at an awkward moment, and the largest second
 * difference of what comes out. A step of the loop or the guitar shows at -3 to -25 dBFS, a fade below the limits here. */
#include "binding_rig.h"

typedef struct event {
    const char *name;
    void (*before)(void);
    void (*act)(void);
    unsigned blocks;                /* listened to from there on */
    float limit_db;
} event_t;

static uint32_t clock_frames;
static float last[2][2];            /* the two frames before, for each side */

/* The largest second difference in the next `blocks`. */
static float run(unsigned blocks)
{
    float worst = 0.0f;

    while (blocks-- != 0u) {
        float guitar[GP100_AUDIO_BLOCK_FRAMES];
        float heard[GP100_AUDIO_BLOCK_SAMPLES];

        for (size_t i = 0u; i < GP100_AUDIO_BLOCK_FRAMES; ++i) {
            guitar[i] = 0.3f * (float)sin(6.283185307179586 * fmod(82.41 * clock_frames++ / 44100.0, 1.0));
        }
        rig_block(guitar, heard);
        for (size_t i = 0u; i < GP100_AUDIO_BLOCK_SAMPLES; ++i) {
            const size_t side = i % 2u;
            const float bend = fabsf(heard[i] - 2.0f * last[side][0] + last[side][1]);

            worst = bend > worst ? bend : worst;
            last[side][1] = last[side][0];
            last[side][0] = heard[i];
        }
    }
    return worst;
}

static void press(gp100_looper_event_t event) { (void)gp100_looper_handle_event(&rig_runtime.looper, event, NULL); }
static void play(void) { press(GP100_LOOPER_PLAY); }
static void record(void) { press(GP100_LOOPER_RECORD_OR_OVERDUB); }
static void stop(void) { press(GP100_LOOPER_STOP); }
static void clear(void) { press(GP100_LOOPER_CLEAR); }
static void position(void) { (void)gp100_looper_set_position(&rig_runtime.looper, GP100_LOOPER_PRE_EFFECTS); }
static void nothing(void) {}
static void recording(void) { record(); (void)run(173u); }
static void playing(void) { recording(); play(); (void)run(430u); }
static void dubbing(void) { playing(); record(); (void)run(60u); }
static void stopped(void) { playing(); stop(); (void)run(40u); }

static void drums(void)
{
    rig_set(GP100_SETTINGS_DRUM_COUNT_IN, 0);
    rig_runtime.rhythm.enabled = true;
    rig_runtime.rhythm.target_gain_q8 = 80;
    rig_runtime.rhythm.pattern_index = 0u;
    rig_sync();
    (void)run(200u);
}
static void drums_off(void) { rig_runtime.rhythm.enabled = false; rig_sync(); }
static void synced_take(void) { rig_runtime.looper.sync_grid = 1u; drums(); record(); (void)run(150u); }
static void synced_playing(void) { synced_take(); rig_runtime.rhythm.target_gain_q8 = 0; rig_sync(); play(); (void)run(500u); }

static void tuner(gp100_tuner_output_mode_t mode)
{
    rig_runtime.ui.mode = GP100_UI_MODE_TUNER;
    rig_runtime.ui.tuner.output_mode = mode;
    rig_sync();
}
static void tuner_mute(void) { tuner((gp100_tuner_output_mode_t)0); }
static void tuner_bypass(void) { tuner(GP100_TUNER_OUTPUT_BYPASS); }
static void tuner_close(void) { rig_runtime.ui.mode = (gp100_ui_mode_t)0; rig_sync(); }
static void tuner_muted(void) { drums(); tuner_mute(); (void)run(50u); }
static void tuner_bypassed(void) { drums(); tuner_bypass(); (void)run(50u); }

static void equalizer(unsigned parameter, float value)
{
    gp100_sysex_global_state_t state;

    (void)gp100_settings_get_global_eq(&rig_runtime.settings, &state);
    memcpy(&state.parameters[parameter], &value, sizeof(value));
    (void)gp100_settings_set_global_eq(&rig_runtime.settings, &state);
    gp100_settings_update_crc(&rig_runtime.settings);
    rig_sync();
}
static void eq_set(void) { equalizer(GP100_GLOBAL_EQ_BAND_1_GAIN, 9.0f); (void)run(10u); }
static void eq_on(void) { equalizer(GP100_GLOBAL_EQ_ENABLE, 1.0f); }
static void eq_off(void) { equalizer(GP100_GLOBAL_EQ_ENABLE, 0.0f); }
static void eq_running(void) { eq_set(); eq_on(); (void)run(400u); }
static void eq_was_on(void) { eq_running(); eq_off(); (void)run(37u); }
static void eq_band(void) { equalizer(GP100_GLOBAL_EQ_BAND_1_FREQUENCY, 400.0f); }

static void set(gp100_settings_field_t field, int value) { rig_set(field, value); rig_sync(); }
static void input_up(void) { set(GP100_SETTINGS_INPUT_LEVEL_DB, 1); }
static void limiter_on(void) { set(GP100_SETTINGS_LIMITER_ENABLED, 1); }
static void limiting(void) { limiter_on(); (void)run(200u); }
static void limiter_off(void) { set(GP100_SETTINGS_LIMITER_ENABLED, 0); }
static void left_drums(void) { set(GP100_SETTINGS_OUTPUT_LEFT, GP100_OUTPUT_DRUMS); }
static void left_chain(void) { set(GP100_SETTINGS_OUTPUT_LEFT, GP100_OUTPUT_CHAIN); }
static void left_was_drums(void) { left_drums(); (void)run(200u); }
static void computer_sound(void) { rig_played = 0.3f; (void)run(20u); }
static void computer_on(void) { GP100_AudioBindingSetComputerInput(true); }
static void computer_was_on(void) { computer_sound(); computer_on(); (void)run(50u); }
static void computer_off(void) { GP100_AudioBindingSetComputerInput(false); }

static const event_t events[] = {
    {"nothing", nothing, nothing, 60u, -85.0f},
    {"looper: the take ends", recording, play, 60u, -60.0f},
    {"looper: comes round", playing, nothing, 400u, -60.0f},
    {"looper: STOP", playing, stop, 40u, -60.0f},
    {"looper: PLAY after STOP", stopped, play, 60u, -60.0f},
    {"looper: overdub on", playing, record, 40u, -60.0f},
    {"looper: overdub off", dubbing, play, 400u, -60.0f},
    {"looper: CLEAR", playing, clear, 40u, -60.0f},
    {"looper: other position", playing, position, 40u, -60.0f},
    {"synced loop: overdub on", synced_playing, record, 40u, -45.0f},
    {"synced loop: STOP", synced_playing, stop, 40u, -45.0f},
    {"synced loop: CLEAR", synced_playing, clear, 40u, -45.0f},
    {"drums off in a synced take", synced_take, drums_off, 60u, -40.0f},
    {"drums, tuner opened, muted", drums, tuner_mute, 40u, -45.0f},
    {"drums, tuner closed, muted", tuner_muted, tuner_close, 60u, -45.0f},
    {"drums, tuner opened, bypass", drums, tuner_bypass, 40u, -45.0f},
    {"drums, tuner closed, bypass", tuner_bypassed, tuner_close, 60u, -45.0f},
    {"loop, tuner opened, muted", playing, tuner_mute, 40u, -50.0f},
    {"EQ on", eq_set, eq_on, 100u, -70.0f},
    {"EQ on again", eq_was_on, eq_on, 100u, -70.0f},
    {"EQ off", eq_running, eq_off, 60u, -70.0f},
    {"EQ band moved", eq_running, eq_band, 60u, -70.0f},
    {"input level", nothing, input_up, 60u, -65.0f},
    {"limiter on", nothing, limiter_on, 60u, -65.0f},
    {"limiter off", limiting, limiter_off, 60u, -65.0f},
    {"left output: drums only", drums, left_drums, 60u, -55.0f},
    {"left output: chain only", drums, left_chain, 60u, -55.0f},
    {"left output: chain again", left_was_drums, left_chain, 60u, -65.0f},
    {"computer input on", computer_sound, computer_on, 60u, -50.0f},
    {"computer input off", computer_was_on, computer_off, 60u, -50.0f}
};

int main(void)
{
    int failed = 0;

    for (size_t i = 0u; i < sizeof(events) / sizeof(events[0]); ++i) {
        float worst = 0.0f;

        for (unsigned moment = 0u; moment < 3u; ++moment) {
            if (!rig_start()) {
                fprintf(stderr, "skipped: no memory at the address of the flash\n");
                return 77;
            }
            clock_frames = 0u;
            (void)run(400u + 5u * moment);
            events[i].before();
            events[i].act();
            const float bend = run(events[i].blocks);
            worst = bend > worst ? bend : worst;
        }
        const float db = 20.0f * log10f(worst + 1e-9f);
        if (db > events[i].limit_db) {
            fprintf(stderr, "%s: %.1f dBFS, the limit is %.1f\n", events[i].name, (double)db, (double)events[i].limit_db);
            failed = 1;
        } else if (getenv("SHOW") != NULL) {
            printf("%-30s %.1f\n", events[i].name, (double)db);
        }
    }
    return failed;
}
