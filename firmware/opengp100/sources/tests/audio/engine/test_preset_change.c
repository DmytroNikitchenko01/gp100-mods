/* Preset changes through the whole audio callback: what plays beside the chain is not touched, a preset sounds the same whatever
 * was played before it, there is no step in the sound, and nothing keeps a change from ending. */
#include "binding_rig.h"

#ifdef NDEBUG
#undef NDEBUG
#endif
#include <assert.h>

#define HEARD_BLOCKS 400u

typedef struct preset {
    int algorithm[GP100_EFFECT_FAMILY_COUNT];   /* -1: this family is off, its algorithm stays loaded */
} preset_t;

/* Pre FX, drive, amp, gate, cabinet, EQ, modulation, delay, reverb. The cabinets' data is not in the rig's flash. */
static const preset_t presets[] = {
    {{-1, -1, -1, -1, -1, -1, -1, -1, -1}},
    {{0, 0, 3, -1, -1, 0, 0, 3, 2}},
    {{-1, 5, -1, 0, -1, 1, 3, 0, 0}},
    {{12, -1, 10, -1, -1, -1, -1, 11, -1}},
    {{-1, -1, -1, -1, -1, -1, 5, -1, 4}}
};
#define PRESETS (sizeof(presets) / sizeof(presets[0]))

static uint32_t at;
static float guitar_level = 0.2f;

static void play(unsigned blocks, float *heard, bool sync_every_block)
{
    for (unsigned b = 0u; b < blocks; ++b) {
        float guitar[GP100_AUDIO_BLOCK_FRAMES], out[GP100_AUDIO_BLOCK_SAMPLES];

        for (size_t i = 0u; i < GP100_AUDIO_BLOCK_FRAMES; ++i) {
            guitar[i] = guitar_level * (float)sin(6.283185307179586 * fmod(110.0 * at++ / 44100.0, 1.0));
        }
        if (sync_every_block) {
            rig_sync();
        }
        rig_block(guitar, out);
        if (heard != NULL) {
            memcpy(heard + b * GP100_AUDIO_BLOCK_SAMPLES, out, sizeof(out));
        }
    }
}

static void load(size_t preset)
{
    for (unsigned family = 0u; family < GP100_EFFECT_FAMILY_COUNT; ++family) {
        gp100_effect_slot_state_t *const slot = &rig_runtime.effects.slots[family];
        const int algorithm = presets[preset].algorithm[family];
        uint32_t action;

        slot->family = (gp100_effect_family_t)family;
        slot->instance_id = (uint8_t)family;
        if (algorithm >= 0) {
            assert(gp100_effect_runtime_select_algorithm(&rig_runtime.effects, (gp100_effect_family_t)family, (size_t)algorithm, &action));
        }
        slot->enabled = algorithm >= 0;
        slot->algorithm_loaded = algorithm >= 0;
    }
    assert(GP100_AudioBindingRecallPreset(&rig_runtime) && s_status.processing_errors == 0u);
}

static float heard[2][HEARD_BLOCKS * GP100_AUDIO_BLOCK_SAMPLES];

static float difference(void)
{
    float most = 0.0f;

    for (size_t i = 0u; i < HEARD_BLOCKS * GP100_AUDIO_BLOCK_SAMPLES; ++i) {
        most = fmaxf(most, fabsf(heard[0][i] - heard[1][i]));
    }
    return most;
}

/* The loop, after the effects, and the drums: the same samples with and without a preset change. */
static void test_loop_and_drums(void)
{
    for (unsigned change = 0u; change < 2u; ++change) {
        assert(rig_start());
        at = 0u;
        guitar_level = 0.2f;
        play(20u, NULL, false);
        (void)gp100_looper_handle_event(&rig_runtime.looper, GP100_LOOPER_RECORD_OR_OVERDUB, NULL);
        play(300u, NULL, false);
        (void)gp100_looper_handle_event(&rig_runtime.looper, GP100_LOOPER_PLAY, NULL);
        rig_set(GP100_SETTINGS_DRUM_COUNT_IN, 0);
        rig_runtime.rhythm.enabled = true;
        rig_runtime.rhythm.target_gain_q8 = 80;
        rig_sync();
        guitar_level = 0.0f;
        play(600u, NULL, false);
        if (change != 0u) {
            load(3u);
        }
        play(HEARD_BLOCKS, heard[change], false);
        assert(!s_patchPending && s_status.processing_errors == 0u);
    }
    float loudest = 0.0f;
    for (size_t i = 0u; i < HEARD_BLOCKS * GP100_AUDIO_BLOCK_SAMPLES; ++i) {
        loudest = fmaxf(loudest, fabsf(heard[0][i]));
    }
    assert(loudest > 0.05f);
    const float most = difference();
    printf("loop and drums over a change: at most %g different\n", (double)most);
    assert(most < 1e-4f);
}

/* Each preset once on a fresh pedal, and once after thirty others that were changed while they were still being built or faded.
 * The same guitar from the change on gives the same sound: no state of an old chain is in it. */
static void test_same_after_anything(void)
{
    srand(5u);
    for (size_t preset = 1u; preset < PRESETS; ++preset) {
        for (unsigned way = 0u; way < 2u; ++way) {
            assert(rig_start());
            at = 0u;
            guitar_level = 0.2f;
            for (unsigned i = 0u; way != 0u && i < 30u; ++i) {
                load((size_t)rand() % PRESETS);
                play((unsigned)(rand() % 12), NULL, false);
            }
            load(0u);
            guitar_level = 0.0f;
            play(700u, NULL, false);                /* the filters around the chain forget, too */
            guitar_level = 0.2f;
            at = 0u;
            load(preset);
            play(HEARD_BLOCKS, heard[way], false);
        }
        const float most = difference();
        printf("preset %zu after thirty others: at most %g different\n", preset, (double)most);
        assert(most < 1e-5f);
    }
}

static float bend(const float *stereo, unsigned blocks)
{
    float most = 0.0f;

    for (size_t i = 4u; i < blocks * GP100_AUDIO_BLOCK_SAMPLES; ++i) {
        most = fmaxf(most, fabsf(stereo[i] - 2.0f * stereo[i - 2u] + stereo[i - 4u]));
    }
    return most;
}

/* From each preset to each other one, at three moments: the largest second difference around the change against that of the
 * brighter one of the two when it plays on. */
static void test_no_step(void)
{
    float most = -100.0f;

    for (size_t from = 0u; from < PRESETS; ++from) {
        for (size_t to = 0u; to < PRESETS; ++to) {
            for (unsigned moment = 0u; moment < 3u; ++moment) {
                assert(rig_start());
                at = 0u;
                guitar_level = 0.2f;
                load(from);
                play(300u + 5u * moment, NULL, false);
                play(60u, heard[0], false);
                load(to);
                play(20u, heard[1], false);
                play(300u, NULL, false);
                play(60u, heard[0] + 60u * GP100_AUDIO_BLOCK_SAMPLES, false);
                const float steady = fmaxf(bend(heard[0], 60u), bend(heard[0] + 60u * GP100_AUDIO_BLOCK_SAMPLES, 60u));
                const float change = bend(heard[1], 20u);
                const float over = 20.0f * log10f(change / steady), full = 20.0f * log10f(change);
                if (over > 3.0f && getenv("SHOW") != NULL) {
                    printf("%zu to %zu: %.1f dB over steady playing, %.1f dBFS\n", from, to, (double)over, (double)full);
                }
                most = full > -70.0f ? fmaxf(most, over) : most;
            }
        }
    }
    printf("around a change at most %.1f dB over steady playing\n", (double)most);
    assert(most < 15.0f);                  /* the attack of a note through a loud amp; a delay that starts in mid-wave has 65 */
}

/* The expression pedal brings a sync in every pass. A chain that does not fit beside the old one is changed all the same. */
static void test_syncs_do_not_hold_it_up(void)
{
    for (unsigned large = 0u; large < 2u; ++large) {
        assert(rig_start());
        load(3u);
        play(100u, NULL, false);
        if (large != 0u) {
            ++s_fxSlotsSeen;                     /* as after a user effect was stored: it has to be done the old way */
        }
        load(1u);
        play(12u, NULL, true);
        assert(!s_patchPending && s_engine.transition.mode == GP100_AUDIO_MODE_EFFECTS);
    }
}

int main(void)
{
    if (!rig_start()) {
        fprintf(stderr, "skipped: no memory at the address of the flash\n");
        return 77;
    }
    test_loop_and_drums();
    test_same_after_anything();
    test_no_step();
    test_syncs_do_not_hold_it_up();
    return 0;
}
