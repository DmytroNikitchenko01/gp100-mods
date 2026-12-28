#include "effect_processor.h"

#include "effect_catalog.h"
#include "audio/dsp/audio_pcm.h"
#include "audio/effects/builder/fx_slots.h"
#include "audio/effects/extra/extra_run.h"
#include "gp100_effect_profile.h"

#include <string.h>

/* Constant dispatch guards allow section GC to discard excluded DSP functions. */
#define GP100_EFFECT_INCLUDED(family, index) \
    ((GP100_PROFILE_##family & (UINT64_C(1) << (index))) != 0u)
#define GP100_EFFECT_CASE(family, index) \
    case index: if (!GP100_EFFECT_INCLUDED(family, index)) return false;

/* The NAM block's pool state is a gp100_nam_t (gp100_effect_processor_state_size_for); its network lives in nam.c. */
static gp100_nam_t *nam_state(gp100_effect_processor_t *processor)
{
    return (gp100_nam_t *)(void *)processor->pre_fx;
}

static uint8_t control_u8(float value);
static int8_t control_i8(float value);
static bool control_bool(float value);

/* What was read from the flash last, one for the main loop and one for the audio interrupt, which can load a user amp while the
 * main loop prepares the next preset. In the processors it was 12 KB for each of 32 blocks. */
typedef struct asset_scratch {
    const gp100_effect_processor_t *cabinet_owner;
    const gp100_effect_processor_t *user_amp_owner;
    uint16_t cabinet_index;
    uint16_t user_amp_index;
    uint8_t cabinet_record[GP100_CABINET_RECORD_SIZE] __attribute__((aligned(8)));
    uint8_t user_amp_blob[GP100_SYSEX_USER_AMP_BLOB_BYTES] __attribute__((aligned(8)));
} asset_scratch_t;

static asset_scratch_t s_scratch[2] __attribute__((section(".sdram_bss"), aligned(32)));

/* The record of a cabinet. fresh: read it from the flash also when it is still there. */
static const uint8_t *cabinet_record(gp100_effect_processor_t *processor, uint16_t algorithm_index, bool fresh)
{
    asset_scratch_t *const scratch = &s_scratch[processor->preparing];
    uint32_t flash_offset;

    if (!fresh && scratch->cabinet_owner == processor && scratch->cabinet_index == algorithm_index) {
        return scratch->cabinet_record;
    }
    scratch->cabinet_owner = NULL;
    if (processor->asset_read == NULL ||
        !gp100_cabinet_flash_offset(algorithm_index, &flash_offset) ||
        !processor->asset_read(processor->asset_context, flash_offset,
                               scratch->cabinet_record, sizeof(scratch->cabinet_record))) {
        return NULL;
    }
    scratch->cabinet_owner = processor;
    scratch->cabinet_index = algorithm_index;
    return scratch->cabinet_record;
}

static bool load_cabinet(gp100_effect_processor_t *processor,
                         uint16_t algorithm_index, bool fresh)
{
    const uint8_t *const record = cabinet_record(processor, algorithm_index, fresh);

    return record != NULL && gp100_cabinet_load_record(processor->cabinet, record, GP100_CABINET_RECORD_SIZE);
}

/* The second cabinet of the block. An empty place, or one that cannot be read, is no second cabinet. */
static void load_second_cabinet(gp100_effect_processor_t *processor, unsigned choice)
{
    uint8_t *const record = (uint8_t *)processor->cabinet_extras->tail;
    uint32_t flash_offset;
    const bool there = choice != 0u && processor->asset_read != NULL &&
        gp100_cabinet_flash_offset(choice - 1u, &flash_offset) &&
        processor->asset_read(processor->asset_context, flash_offset, record, GP100_CABINET_RECORD_SIZE);

    _Static_assert(sizeof(processor->cabinet_extras->tail) >= GP100_CABINET_RECORD_SIZE, "The record is read into the room's memory");
    const uint8_t *const first = there ? cabinet_record(processor, processor->cabinet_algorithm, false) : NULL;
    gp100_cabinet_load_second(processor->cabinet, processor->cabinet_extras, choice, first,
                              first != NULL ? record : NULL);
    processor->cabinet_second = (uint16_t)choice;
}

static bool load_user_amp(gp100_effect_processor_t *processor,
                          uint16_t algorithm_index)
{
    uint8_t descriptor[GP100_USER_AMP_DESCRIPTOR_RECORD_BYTES];
    gp100_sysex_user_amp_record_t record;
    uint32_t descriptor_offset;
    uint32_t blob_offset;
    uint8_t user_index;

    if (processor->asset_read == NULL || algorithm_index < 46u ||
        algorithm_index >= 46u + GP100_SYSEX_USER_AMP_SLOT_COUNT) {
        return false;
    }
    user_index = (uint8_t)(algorithm_index - 46u);
    if (!gp100_user_amp_flash_offsets(
            user_index, &descriptor_offset, &blob_offset) ||
        !processor->asset_read(processor->asset_context, descriptor_offset,
                               descriptor, sizeof(descriptor))) {
        return false;
    }
    if (!gp100_user_amp_decode_descriptor_record(
            user_index, descriptor, &record) || !record.present) {
        return gp100_snap_tone_reset_empty(&processor->amplifier->snap_tone);
    }
    asset_scratch_t *const scratch = &s_scratch[processor->preparing];
    scratch->user_amp_owner = NULL;
    if (!processor->asset_read(processor->asset_context, blob_offset,
                               scratch->user_amp_blob,
                               sizeof(scratch->user_amp_blob))) {
        return false;
    }
    scratch->user_amp_owner = processor;
    scratch->user_amp_index = algorithm_index;
    return gp100_snap_tone_load(
        &processor->amplifier->snap_tone, scratch->user_amp_blob,
        sizeof(scratch->user_amp_blob));
}

static bool parameter_value(gp100_effect_family_t family,
                            const gp100_effect_slot_state_t *slot,
                            size_t parameter_index,
                            float *value)
{
    uint8_t storage_slot;

    if (slot == NULL || value == NULL ||
        !gp100_effect_parameter_storage_slot(
            family,
            slot->algorithm_index,
            parameter_index,
            &storage_slot)) {
        return false;
    }
    *value = slot->parameters[storage_slot];
    return true;
}

_Static_assert(sizeof(gp100_psyche_delay_t) <= sizeof(gp100_m_echo_t),
               "Psyche must fit in the space the other delays take");
_Static_assert(sizeof(gp100_c_wah2_t) <= sizeof(gp100_pitch_shifter_t),
               "C-Wah2 must fit in the space the other Pre FX take");
_Static_assert(sizeof(gp100_rotary_t) <= sizeof(gp100_flanger_t),
               "Rotary must fit in the space the other modulations take");
/* Effect builder state (the user slots) is bigger than the modulation union, so it lives in a pool state
 * of gp100_effect_processor_state_size_for(): [builder][delay memory]. */
#define FXB_MEMORY_OFFSET ((sizeof(gp100_fx_builder_t) + 31u) & ~(size_t)31u)

static gp100_fx_builder_t *fx_builder_state(gp100_effect_processor_t *processor)
{
    return (gp100_fx_builder_t *)(void *)processor->modulation;
}

static bool is_builder_algorithm(size_t algorithm_index)
{
    return gp100_fx_slot_for_algorithm(algorithm_index, NULL);
}

/* A recipe that is empty, too new or damaged is not an error: the effect passes the audio through. */
static bool reset_fx_builder(gp100_effect_processor_t *processor, size_t algorithm_index, const float *parameter)
{
    gp100_fx_builder_t *builder = fx_builder_state(processor);
    unsigned slot;

    if (gp100_fx_slot_for_algorithm(algorithm_index, &slot)) {
        size_t length = 0u;
        const uint8_t *blob = gp100_fx_slot_blob(slot, &length);
        const gp100_fx_slot_info_t *info = gp100_fx_slot_info(slot);

        memset(builder, 0, sizeof(*builder));
        builder->generation = gp100_fx_slots_generation();
        if (blob != NULL && info->state == GP100_FX_SLOT_OK) {
            const uint32_t generation = builder->generation;
            (void)gp100_fx_builder_reset_blob(builder, blob, length, parameter,
                                              (uint8_t *)(void *)builder + FXB_MEMORY_OFFSET, info->memory);
            builder->generation = generation;
        }
        return true;
    }
    return false;
}

/* Rotary: parameter[0] Speed (Slow/Fast), then Mix, Balance, Distance, Spread, H-Slow, H-Fast, D-Slow, D-Fast,
 * Accel, all 0..99. Floats are used as they are so an expression pedal moves them smoothly. */
static gp100_rotary_params_t rotary_params(const float *parameter)
{
    gp100_rotary_params_t p;

    p.fast = control_bool(parameter[0]);
    p.mix = parameter[1] / 99.0f;
    p.balance = parameter[2] / 99.0f;
    p.distance = parameter[3] / 99.0f;
    p.spread = parameter[4] / 99.0f;
    p.horn_slow = parameter[5] / 99.0f;
    p.horn_fast = parameter[6] / 99.0f;
    p.drum_slow = parameter[7] / 99.0f;
    p.drum_fast = parameter[8] / 99.0f;
    p.accel = parameter[9] / 99.0f;
    return p;
}

/* parameter[9] = Sync: Time is then a note value (0..10) of the patch tempo. */
static gp100_psyche_params_t psyche_params(const float *parameter, uint16_t period_ms)
{
    gp100_psyche_params_t p;
    float time = parameter[1];

    p.mix = (float)control_u8(parameter[0]) / 99.0f;
    if (control_bool(parameter[9])) {
        time = (float)period_ms * gp100_effect_tempo_beats_for_rate(time);
    }
    p.time_ms = time < GP100_PSYCHE_DELAY_MIN_TIME_MS ? GP100_PSYCHE_DELAY_MIN_TIME_MS
              : time > GP100_PSYCHE_DELAY_MAX_TIME_MS ? GP100_PSYCHE_DELAY_MAX_TIME_MS
              : time;
    p.feedback = (float)control_u8(parameter[2]) / 99.0f;
    p.cross = (float)control_u8(parameter[3]) / 99.0f;
    p.pitch = (int)control_i8(parameter[4]);
    p.detune = (float)control_i8(parameter[5]) * 0.01f;
    p.reverse = control_bool(parameter[6]);
    p.spread = (float)control_u8(parameter[7]) / 99.0f;
    p.stereo_reverse = ((unsigned)control_u8(parameter[8]) & 1u) != 0u;
    p.stereo_detune = ((unsigned)control_u8(parameter[8]) & 2u) != 0u;
    return p;
}

static bool reset_delay(gp100_effect_processor_t *processor,
                        const gp100_effect_slot_state_t *slot,
                        const float parameter[GP100_EFFECT_MAX_PARAMETERS])
{
    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(DELAY, 0u)
        return gp100_sweet_delay_reset(
            &processor->delay->sweet, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]),
            control_bool(parameter[4]));
    GP100_EFFECT_CASE(DELAY, 1u)
        return gp100_p_echo_reset(
            &processor->delay->p_echo, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]),
            control_bool(parameter[4]));
    GP100_EFFECT_CASE(DELAY, 2u)
        return gp100_m_echo_reset(
            &processor->delay->m_echo, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]),
            control_bool(parameter[4]));
    GP100_EFFECT_CASE(DELAY, 3u)
        return gp100_t_echo_reset(
            &processor->delay->t_echo, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]),
            control_bool(parameter[4]));
    GP100_EFFECT_CASE(DELAY, 4u)
        return gp100_echo_999_reset(
            &processor->delay->echo_999, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]),
            control_bool(parameter[4]));
    GP100_EFFECT_CASE(DELAY, 5u)
        return gp100_rev_echo_reset(
            &processor->delay->rev_echo, control_u8(parameter[0]), parameter[2],
            control_u8(parameter[1]), control_bool(parameter[3]),
            control_bool(parameter[4]));
    GP100_EFFECT_CASE(DELAY, 6u)
        return gp100_slapback_reset(
            &processor->delay->slapback, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]));
    GP100_EFFECT_CASE(DELAY, 7u)
        return gp100_vin_rack_reset(
            &processor->delay->vin_rack, control_u8(parameter[0]),
            control_u8(parameter[1]), parameter[2], control_u8(parameter[3]),
            control_u8(parameter[4]), control_bool(parameter[5]),
            control_bool(parameter[6]));
    GP100_EFFECT_CASE(DELAY, 8u)
        return gp100_sweep_echo_reset(
            &processor->delay->sweep_echo, control_u8(parameter[0]),
            control_u8(parameter[1]), parameter[2], control_u8(parameter[3]),
            parameter[4],
            control_bool(parameter[6]) /* TimeSync */,
            control_bool(parameter[5]) /* SwpSync */,
            control_bool(parameter[7]));
    GP100_EFFECT_CASE(DELAY, 9u)
        return gp100_ping_pong_reset(
            &processor->delay->ping_pong, control_u8(parameter[0]),
            control_u8(parameter[1]), parameter[2], control_bool(parameter[3]),
            control_bool(parameter[4]));
    GP100_EFFECT_CASE(DELAY, 10u)
        return gp100_m_echo2_reset(
            &processor->delay->m_echo2, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_u8(parameter[3]),
            control_bool(parameter[4]), control_bool(parameter[5]));
    GP100_EFFECT_CASE(DELAY, 11u)
        return gp100_dual_echo_reset(
            &processor->delay->dual_echo, control_u8(parameter[0]),
            control_u8(parameter[1]), parameter[2], control_u8(parameter[3]),
            control_u8(parameter[4]), parameter[5], control_bool(parameter[6]),
            control_bool(parameter[7]), control_bool(parameter[8]));
    GP100_EFFECT_CASE(DELAY, 12u)
        {
            const gp100_psyche_params_t psyche =
                psyche_params(parameter, processor->tempo_period_ms);
            return gp100_psyche_delay_reset(&processor->delay->psyche, &psyche);
        }
    default:
        return false;
    }
}

static bool process_delay(gp100_effect_processor_t *processor,
                          const gp100_effect_slot_state_t *slot,
                          const float parameter[GP100_EFFECT_MAX_PARAMETERS],
                          float *samples,
                          size_t frame_count)
{
    const bool enabled = slot->enabled;
    const uint16_t period = processor->tempo_period_ms;

    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(DELAY, 0u)
        return gp100_sweet_delay_process(
            &processor->delay->sweet, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]),
            control_bool(parameter[4]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 1u)
        return gp100_p_echo_process(
            &processor->delay->p_echo, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]),
            control_bool(parameter[4]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 2u)
        return gp100_m_echo_process(
            &processor->delay->m_echo, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]),
            control_bool(parameter[4]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 3u)
        return gp100_t_echo_process(
            &processor->delay->t_echo, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]),
            control_bool(parameter[4]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 4u)
        return gp100_echo_999_process(
            &processor->delay->echo_999, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]),
            control_bool(parameter[4]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 5u)
        return gp100_rev_echo_process(
            &processor->delay->rev_echo, control_u8(parameter[0]), parameter[2],
            control_u8(parameter[1]), control_bool(parameter[3]),
            control_bool(parameter[4]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 6u)
        return gp100_slapback_process(
            &processor->delay->slapback, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]), samples,
            frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 7u)
        return gp100_vin_rack_process(
            &processor->delay->vin_rack, control_u8(parameter[0]),
            control_u8(parameter[1]), parameter[2], control_u8(parameter[3]),
            control_u8(parameter[4]), control_bool(parameter[5]),
            control_bool(parameter[6]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 8u)
        return gp100_sweep_echo_process(
            &processor->delay->sweep_echo, control_u8(parameter[0]),
            control_u8(parameter[1]), parameter[2], control_u8(parameter[3]),
            parameter[4],
            control_bool(parameter[6]) /* TimeSync */,
            control_bool(parameter[5]) /* SwpSync */,
            control_bool(parameter[7]), period, samples, frame_count,
            enabled);
    GP100_EFFECT_CASE(DELAY, 9u)
        return gp100_ping_pong_process(
            &processor->delay->ping_pong, control_u8(parameter[0]),
            control_u8(parameter[1]), parameter[2], control_bool(parameter[3]),
            control_bool(parameter[4]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 10u)
        return gp100_m_echo2_process(
            &processor->delay->m_echo2, control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_u8(parameter[3]),
            control_bool(parameter[4]), control_bool(parameter[5]), period,
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 11u)
        return gp100_dual_echo_process(
            &processor->delay->dual_echo, control_u8(parameter[0]),
            control_u8(parameter[1]), parameter[2], control_u8(parameter[3]),
            control_u8(parameter[4]), parameter[5], control_bool(parameter[6]),
            control_bool(parameter[7]), control_bool(parameter[8]), period,
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(DELAY, 12u)
        {
            const gp100_psyche_params_t psyche = psyche_params(parameter, period);
            return gp100_psyche_delay_process(&processor->delay->psyche, &psyche,
                                              samples, frame_count, enabled);
        }
    default:
        return false;
    }
}

static bool reset_reverb(gp100_effect_processor_t *processor,
                         const gp100_effect_slot_state_t *slot,
                         const float parameter[GP100_EFFECT_MAX_PARAMETERS])
{
    /* Every reverb resets through gp100_reverb_fdn_reset, which clears the whole state itself. */
    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(REVERB, 0u)
        return gp100_room_reverb_reset(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_bool(parameter[3]));
    GP100_EFFECT_CASE(REVERB, 1u)
        return gp100_hall_reverb_reset(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_bool(parameter[3]));
    GP100_EFFECT_CASE(REVERB, 2u)
        return gp100_church_reverb_reset(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_bool(parameter[3]));
    GP100_EFFECT_CASE(REVERB, 3u)
        return gp100_plate_reverb_reset(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_bool(parameter[3]));
    GP100_EFFECT_CASE(REVERB, 4u)
        return gp100_spring_reverb_reset(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_bool(parameter[3]));
    GP100_EFFECT_CASE(REVERB, 5u)
        return gp100_n_star_reverb_reset(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_bool(parameter[2]));
    GP100_EFFECT_CASE(REVERB, 6u)
        return gp100_deep_sea_reverb_reset(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_bool(parameter[2]));
    GP100_EFFECT_CASE(REVERB, 7u)
        return gp100_mod_verb_reverb_reset(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_i8(parameter[3]), control_i8(parameter[4]),
            control_bool(parameter[5]));
    GP100_EFFECT_CASE(REVERB, 8u)
        return gp100_clear_sky_reverb_reset(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_bool(parameter[2]));
    GP100_EFFECT_CASE(REVERB, 9u)
        return gp100_shimmer_reverb_reset(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_i8(parameter[3]), control_i8(parameter[4]),
            control_bool(parameter[5]));
    default:
        return false;
    }
}

static bool process_reverb(gp100_effect_processor_t *processor,
                           const gp100_effect_slot_state_t *slot,
                           const float parameter[GP100_EFFECT_MAX_PARAMETERS],
                           float *samples,
                           size_t frame_count)
{
    const bool enabled = slot->enabled;

    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(REVERB, 0u)
        return gp100_room_reverb_process(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_bool(parameter[3]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(REVERB, 1u)
        return gp100_hall_reverb_process(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_bool(parameter[3]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(REVERB, 2u)
        return gp100_church_reverb_process(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_bool(parameter[3]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(REVERB, 3u)
        return gp100_plate_reverb_process(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_bool(parameter[3]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(REVERB, 4u)
        return gp100_spring_reverb_process(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_bool(parameter[3]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(REVERB, 5u)
        return gp100_n_star_reverb_process(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_bool(parameter[2]),
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(REVERB, 6u)
        return gp100_deep_sea_reverb_process(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_bool(parameter[2]),
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(REVERB, 7u)
        return gp100_mod_verb_reverb_process(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_i8(parameter[3]), control_i8(parameter[4]),
            control_bool(parameter[5]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(REVERB, 8u)
        return gp100_clear_sky_reverb_process(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_bool(parameter[2]),
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(REVERB, 9u)
        return gp100_shimmer_reverb_process(
            processor->reverb, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_i8(parameter[3]), control_i8(parameter[4]),
            control_bool(parameter[5]), samples, frame_count, enabled);
    default:
        return false;
    }
}

static int16_t limitter_control(float value, int16_t minimum, int16_t maximum)
{
    if (!(value >= (float)minimum)) return minimum;
    if (value >= (float)maximum) return maximum;
    return control_i8(value);
}

static void configure_limitter(gp100_pre_fx_processor_state_t *pre_fx,
                               bool enabled, const float parameter[GP100_EFFECT_MAX_PARAMETERS])
{
    gp100_output_limiter_configure(
        &pre_fx->limitter.config, enabled,
        limitter_control(parameter[0], GP100_LIMITER_MIN_THRESHOLD_DB, GP100_LIMITER_MAX_THRESHOLD_DB),
        limitter_control(parameter[1], GP100_LIMITER_MIN_CEILING_DB, GP100_LIMITER_MAX_CEILING_DB),
        limitter_control(parameter[2], GP100_LIMITER_MIN_RELEASE_DB_PER_SEC,
                         GP100_LIMITER_MAX_RELEASE_DB_PER_SEC),
        GP100_EFFECT_DSP_FULL_SCALE);
}

static bool reset_pre_fx(gp100_effect_processor_t *processor,
                         const gp100_effect_slot_state_t *slot,
                         const float parameter[GP100_EFFECT_MAX_PARAMETERS])
{
    if (GP100_EFFECT_INCLUDED(PRE_FX, 4u) && slot->algorithm_index == 4u) {
        gp100_ac_sim_t *simulator = &processor->pre_fx->ac_sim;
        const bool same_algorithm = processor->pre_fx_loaded &&
            processor->pre_fx_algorithm == slot->algorithm_index;
        /* The factory initializer leaves both mode fade gains in place. */
        const float fade_in = same_algorithm ? simulator->mode_gain : 0.0f;
        const float fade_out = same_algorithm ? simulator->mode_fade_out_gain : 0.0f;
        if (!gp100_ac_sim_reset(
                simulator, control_u8(parameter[0]), control_u8(parameter[1]),
                control_u8(parameter[2]), control_u8(parameter[3]))) {
            return false;
        }
        simulator->mode_gain = fade_in;
        simulator->mode_fade_out_gain = fade_out;
        return true;
    }
    memset(processor->pre_fx, 0, sizeof(*processor->pre_fx));
    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(PRE_FX, 0u)
        return gp100_comp_reset(
            &processor->pre_fx->comp, control_u8(parameter[0]),
            control_u8(parameter[1]));
    GP100_EFFECT_CASE(PRE_FX, 1u)
        return gp100_comp4_reset(
            &processor->pre_fx->comp4, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]));
    GP100_EFFECT_CASE(PRE_FX, 2u)
        return gp100_boost_reset(
            &processor->pre_fx->boost, control_u8(parameter[0]),
            control_bool(parameter[1]));
    GP100_EFFECT_CASE(PRE_FX, 3u)
        return gp100_boost14_reset(
            &processor->pre_fx->boost14, control_u8(parameter[0]));
    GP100_EFFECT_CASE(PRE_FX, 5u)
        return gp100_touch_wah_reset(
            &processor->pre_fx->touch_wah, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(PRE_FX, 6u)
        return gp100_auto_wah_reset(
            &processor->pre_fx->auto_wah, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_u8(parameter[3]), control_u8(parameter[4]),
            control_u8(parameter[5]), control_bool(parameter[6]));
    GP100_EFFECT_CASE(PRE_FX, 7u)
        return gp100_vintage_wah_reset(
            &processor->pre_fx->vintage_wah, parameter[0],
            control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(PRE_FX, 8u)
        return gp100_classic_wah_reset(
            &processor->pre_fx->classic_wah, parameter[0],
            control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(PRE_FX, 9u)
        return gp100_octaver_reset(
            &processor->pre_fx->octaver, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(PRE_FX, 10u)
        return gp100_pitch_shifter_reset(
            &processor->pre_fx->pitch_shifter, control_i8(parameter[0]),
            control_i8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(PRE_FX, 11u)
        return gp100_pitch_bender_reset(
            &processor->pre_fx->pitch_bender, control_i8(parameter[0]),
            control_i8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), parameter[4]);
    GP100_EFFECT_CASE(PRE_FX, 12u)
        return gp100_hammy_reset(
            &processor->pre_fx->hammy, control_u8(parameter[0]),
            control_bool(parameter[1]), parameter[2], parameter[3]);
    GP100_EFFECT_CASE(PRE_FX, 13u)
        return gp100_saturate_reset(
            &processor->pre_fx->saturate, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]));
    GP100_EFFECT_CASE(PRE_FX, 14u)
        return gp100_step_filter_reset(
            &processor->pre_fx->step_filter, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), parameter[4],
            control_bool(parameter[5]));
    GP100_EFFECT_CASE(PRE_FX, 15u)
        return gp100_ring_modulator_reset(
            &processor->pre_fx->ring_modulator, control_u8(parameter[0]),
            control_u8(parameter[1]), control_i8(parameter[2]),
            control_u8(parameter[3]));
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_LIMITTER)
        configure_limitter(processor->pre_fx, slot->enabled, parameter);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_OCTB)
        gp100_octb_reset(&processor->pre_fx->octb, parameter);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_BALLS)
        gp100_balls_reset(&processor->pre_fx->balls, parameter[0]);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_ENVELOPE)
        gp100_envelope_reset(&processor->pre_fx->envelope, parameter);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_STUDIO_COMP)
        gp100_studio_comp_reset(&processor->pre_fx->studio_comp, parameter);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_NAM)
        /* No usable capture is not an error: the block just passes the audio through. */
        (void)gp100_nam_reset(nam_state(processor), parameter);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_C_WAH2)
        gp100_c_wah2_reset(&processor->pre_fx->c_wah2, parameter[0]);
        return true;
    default:
        return false;
    }
}

static bool process_pre_fx(gp100_effect_processor_t *processor,
                           const gp100_effect_slot_state_t *slot,
                           const float parameter[GP100_EFFECT_MAX_PARAMETERS],
                           float *samples,
                           size_t frame_count)
{
    const bool enabled = slot->enabled;

    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(PRE_FX, 0u)
        return gp100_comp_process(
            &processor->pre_fx->comp, control_u8(parameter[0]),
            control_u8(parameter[1]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 1u)
        return gp100_comp4_process(
            &processor->pre_fx->comp4, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 2u)
        return gp100_boost_process(
            &processor->pre_fx->boost, control_u8(parameter[0]),
            control_bool(parameter[1]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 3u)
        return gp100_boost14_process(
            &processor->pre_fx->boost14, control_u8(parameter[0]),
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 4u)
        return gp100_ac_sim_process(
            &processor->pre_fx->ac_sim, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 5u)
        return gp100_touch_wah_process(
            &processor->pre_fx->touch_wah, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), control_u8(parameter[4]),
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 6u)
        return gp100_auto_wah_process(
            &processor->pre_fx->auto_wah, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_u8(parameter[3]), control_u8(parameter[4]),
            control_u8(parameter[5]), control_bool(parameter[6]),
            processor->tempo_period_ms, samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 7u)
        return gp100_vintage_wah_process(
            &processor->pre_fx->vintage_wah, parameter[0],
            control_u8(parameter[1]), control_u8(parameter[2]),
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 8u)
        return gp100_classic_wah_process(
            &processor->pre_fx->classic_wah, parameter[0],
            control_u8(parameter[1]), control_u8(parameter[2]),
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 9u)
        return gp100_octaver_process(
            &processor->pre_fx->octaver, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 10u)
        return gp100_pitch_shifter_process(
            &processor->pre_fx->pitch_shifter, control_i8(parameter[0]),
            control_i8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), control_u8(parameter[4]),
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 11u)
        return gp100_pitch_bender_process(
            &processor->pre_fx->pitch_bender, control_i8(parameter[0]),
            control_i8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), parameter[4],
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 12u)
        return gp100_hammy_process(
            &processor->pre_fx->hammy, control_u8(parameter[0]),
            control_bool(parameter[1]), parameter[2], parameter[3],
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 13u)
        return gp100_saturate_process(
            &processor->pre_fx->saturate, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 14u)
        return gp100_step_filter_process(
            &processor->pre_fx->step_filter, control_u8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            control_u8(parameter[3]), parameter[4], control_bool(parameter[5]),
            processor->tempo_period_ms, samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, 15u)
        return gp100_ring_modulator_process(
            &processor->pre_fx->ring_modulator, control_u8(parameter[0]),
            control_u8(parameter[1]), control_i8(parameter[2]),
            control_u8(parameter[3]), samples, frame_count, enabled);
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_LIMITTER)
        configure_limitter(processor->pre_fx, enabled, parameter);
        gp100_output_limiter_process(&processor->pre_fx->limitter.state,
                                     &processor->pre_fx->limitter.config,
                                     samples, frame_count);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_OCTB)
        gp100_octb_process(&processor->pre_fx->octb, parameter,
                            samples, frame_count, enabled);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_BALLS)
        gp100_balls_process(&processor->pre_fx->balls, parameter[0],
                               samples, frame_count, enabled);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_ENVELOPE)
        gp100_envelope_process(&processor->pre_fx->envelope, parameter,
                               samples, frame_count, enabled);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_STUDIO_COMP)
        gp100_studio_comp_process(&processor->pre_fx->studio_comp, parameter,
                                  samples, frame_count, enabled);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_NAM)
        gp100_nam_process(nam_state(processor), parameter, samples, frame_count, enabled);
        return true;
    GP100_EFFECT_CASE(PRE_FX, GP100_PRE_FX_C_WAH2)
        gp100_c_wah2_process(&processor->pre_fx->c_wah2, parameter[0], parameter[1],
                             samples, frame_count, enabled);
        return true;
    default:
        return false;
    }
}

static bool reset_noise_reduction(
    gp100_effect_processor_t *processor,
    const gp100_effect_slot_state_t *slot,
    const float parameter[GP100_EFFECT_MAX_PARAMETERS])
{
    if (slot->algorithm_index > 1u) return false;
    return gp100_noise_gate_reset(
        processor->noise_reduction,
        (gp100_noise_gate_type_t)slot->algorithm_index,
        parameter);
}

static bool process_noise_reduction(
    gp100_effect_processor_t *processor,
    const gp100_effect_slot_state_t *slot,
    const float parameter[GP100_EFFECT_MAX_PARAMETERS],
    float *samples,
    size_t frame_count)
{
    const float *detector = processor->gate_detector_frames >= frame_count
        ? processor->gate_detector : NULL;
    return gp100_noise_gate_process(
        processor->noise_reduction, parameter, samples,
        detector != NULL ? detector : samples, frame_count, slot->enabled);
}

static bool reset_equalizer(gp100_effect_processor_t *processor,
                            const gp100_effect_slot_state_t *slot,
                            const float parameter[GP100_EFFECT_MAX_PARAMETERS])
{
    if (slot->algorithm_index > 2u) return false;
    return gp100_equalizer_reset(
        processor->equalizer,
        (gp100_equalizer_type_t)slot->algorithm_index,
        parameter);
}

static bool process_equalizer(gp100_effect_processor_t *processor,
                              const gp100_effect_slot_state_t *slot,
                              const float parameter[GP100_EFFECT_MAX_PARAMETERS],
                              float *samples,
                              size_t frame_count)
{
    return gp100_equalizer_process(
        processor->equalizer, parameter, samples, frame_count, slot->enabled);
}

static bool reset_distortion(gp100_effect_processor_t *processor,
                             const gp100_effect_slot_state_t *slot,
                             const float parameter[GP100_EFFECT_MAX_PARAMETERS])
{
    memset(processor->distortion, 0, sizeof(*processor->distortion));
    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(DISTORTION, 0u) return gp100_penesas_reset(
        &processor->distortion->penesas, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(DISTORTION, 1u) return gp100_scream_overdrive_reset(
        &processor->distortion->scream_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_bool(parameter[3]), control_bool(parameter[4]));
    GP100_EFFECT_CASE(DISTORTION, 2u) return gp100_tube_clipper_reset(
        &processor->distortion->tube_clipper, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_u8(parameter[3]));
    GP100_EFFECT_CASE(DISTORTION, 3u) return gp100_taichi_overdrive_reset(
        &processor->distortion->taichi_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_u8(parameter[3]));
    GP100_EFFECT_CASE(DISTORTION, 4u) return gp100_plustortion_reset(
        &processor->distortion->plustortion, control_u8(parameter[0]),
        control_u8(parameter[1]));
    GP100_EFFECT_CASE(DISTORTION, 5u) return gp100_chief_reset(
        &processor->distortion->chief, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(DISTORTION, 6u) return gp100_green_overdrive_reset(
        &processor->distortion->green_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(DISTORTION, 7u) return gp100_yellow_overdrive_reset(
        &processor->distortion->yellow_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]));
    GP100_EFFECT_CASE(DISTORTION, 8u) return gp100_super_overdrive_reset(
        &processor->distortion->super_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(DISTORTION, 9u) return gp100_blues_overdrive_reset(
        &processor->distortion->blues_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(DISTORTION, 10u) return gp100_lazaro_reset(
        &processor->distortion->lazaro, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(DISTORTION, 11u) return gp100_red_haze_reset(
        &processor->distortion->red_haze, control_u8(parameter[0]),
        control_u8(parameter[1]));
    GP100_EFFECT_CASE(DISTORTION, 12u) return gp100_darktale_reset(
        &processor->distortion->darktale, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(DISTORTION, 13u) return gp100_flex_overdrive_reset(
        &processor->distortion->flex_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(DISTORTION, 14u) return gp100_sm_distortion_reset(
        &processor->distortion->sm_distortion, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(DISTORTION, 15u) return gp100_la_charger_reset(
        &processor->distortion->la_charger, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(DISTORTION, 16u) return gp100_bass_distortion_reset(
        &processor->distortion->bass_distortion, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(DISTORTION, 17u) return gp100_boost_reset(
        &processor->distortion->boost, control_u8(parameter[0]),
        control_bool(parameter[1]));
    GP100_EFFECT_CASE(DISTORTION, 18u) return gp100_boost14_reset(
        &processor->distortion->boost14, control_u8(parameter[0]));
    GP100_EFFECT_CASE(DISTORTION, GP100_DISTORTION_MUFF)
        gp100_muff_reset(&processor->distortion->muff, parameter);
        return true;
    default: return false;
    }
}

static bool process_distortion(gp100_effect_processor_t *processor,
                               const gp100_effect_slot_state_t *slot,
                               const float parameter[GP100_EFFECT_MAX_PARAMETERS],
                               float *samples,
                               size_t frames)
{
    const bool enabled = slot->enabled;
    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(DISTORTION, 0u) return gp100_penesas_process(
        &processor->distortion->penesas, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 1u) return gp100_scream_overdrive_process(
        &processor->distortion->scream_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_bool(parameter[3]), control_bool(parameter[4]), samples,
        frames, enabled);
    GP100_EFFECT_CASE(DISTORTION, 2u) return gp100_tube_clipper_process(
        &processor->distortion->tube_clipper, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_u8(parameter[3]), samples, frames, enabled);
    GP100_EFFECT_CASE(DISTORTION, 3u) return gp100_taichi_overdrive_process(
        &processor->distortion->taichi_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_u8(parameter[3]), samples, frames, enabled);
    GP100_EFFECT_CASE(DISTORTION, 4u) return gp100_plustortion_process(
        &processor->distortion->plustortion, control_u8(parameter[0]),
        control_u8(parameter[1]), samples, frames, enabled);
    GP100_EFFECT_CASE(DISTORTION, 5u) return gp100_chief_process(
        &processor->distortion->chief, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_u8(parameter[3]), control_u8(parameter[4]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 6u) return gp100_green_overdrive_process(
        &processor->distortion->green_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 7u) return gp100_yellow_overdrive_process(
        &processor->distortion->yellow_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), samples, frames, enabled);
    GP100_EFFECT_CASE(DISTORTION, 8u) return gp100_super_overdrive_process(
        &processor->distortion->super_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 9u) return gp100_blues_overdrive_process(
        &processor->distortion->blues_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 10u) return gp100_lazaro_process(
        &processor->distortion->lazaro, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 11u) return gp100_red_haze_process(
        &processor->distortion->red_haze, control_u8(parameter[0]),
        control_u8(parameter[1]), samples, frames, enabled);
    GP100_EFFECT_CASE(DISTORTION, 12u) return gp100_darktale_process(
        &processor->distortion->darktale, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 13u) return gp100_flex_overdrive_process(
        &processor->distortion->flex_overdrive, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_u8(parameter[3]), control_u8(parameter[4]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 14u) return gp100_sm_distortion_process(
        &processor->distortion->sm_distortion, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 15u) return gp100_la_charger_process(
        &processor->distortion->la_charger, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 16u) return gp100_bass_distortion_process(
        &processor->distortion->bass_distortion, control_u8(parameter[0]),
        control_u8(parameter[1]), control_u8(parameter[2]),
        control_u8(parameter[3]), control_u8(parameter[4]), samples, frames,
        enabled);
    GP100_EFFECT_CASE(DISTORTION, 17u) return gp100_boost_process(
        &processor->distortion->boost, control_u8(parameter[0]),
        control_bool(parameter[1]), samples, frames, enabled);
    GP100_EFFECT_CASE(DISTORTION, 18u) return gp100_boost14_process(
        &processor->distortion->boost14, control_u8(parameter[0]), samples,
        frames, enabled);
    GP100_EFFECT_CASE(DISTORTION, GP100_DISTORTION_MUFF)
        gp100_muff_process(&processor->distortion->muff, parameter,
                                samples, frames, enabled);
        return true;
    default: return false;
    }
}

static bool reset_amplifier(
    gp100_effect_processor_t *processor,
    const gp100_effect_slot_state_t *slot,
    const float parameter[GP100_EFFECT_MAX_PARAMETERS],
    bool reuse_asset)
{
    if ((GP100_PROFILE_AMPLIFIER >> 46u) != 0u && slot->algorithm_index >= 46u) {
        if (!reuse_asset) {
            return load_user_amp(processor, slot->algorithm_index);
        }
        if (!processor->amplifier->snap_tone.loaded) {
            return gp100_snap_tone_reset_empty(&processor->amplifier->snap_tone);
        }
        const asset_scratch_t *const scratch = &s_scratch[processor->preparing];
        if (scratch->user_amp_owner != processor || scratch->user_amp_index != slot->algorithm_index) {
            return load_user_amp(processor, slot->algorithm_index);
        }
        return gp100_snap_tone_load(
            &processor->amplifier->snap_tone, scratch->user_amp_blob,
            sizeof(scratch->user_amp_blob));
    }
    memset(processor->amplifier, 0, sizeof(*processor->amplifier));
    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(AMPLIFIER, 0u)
        return gp100_tweedy_amplifier_reset(
            &processor->amplifier->tweedy, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(AMPLIFIER, 1u)
        return gp100_bellman59n_amplifier_reset(
            &processor->amplifier->bellman59n, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 2u)
        return gp100_dark_twin_amplifier_reset(
            &processor->amplifier->dark_twin, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 3u)
        return gp100_lstar_cl_amplifier_reset(
            &processor->amplifier->lstar_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 4u)
        return gp100_foxy30n_amplifier_reset(
            &processor->amplifier->foxy30n, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]));
    GP100_EFFECT_CASE(AMPLIFIER, 5u)
        return gp100_bogsv_cl_amplifier_reset(
            &processor->amplifier->bogsv_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 6u)
        return gp100_j120_cl_amplifier_reset(
            &processor->amplifier->j120_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(AMPLIFIER, 7u)
        return gp100_match_cl_amplifier_reset(
            &processor->amplifier->match_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 8u)
        return gp100_z38_cl_amplifier_reset(
            &processor->amplifier->z38_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 9u)
        return gp100_knights_cl_amplifier_reset(
            &processor->amplifier->knights_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(AMPLIFIER, 10u)
        return gp100_bad_kt_cl_amplifier_reset(
            &processor->amplifier->bad_kt_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(AMPLIFIER, 11u)
        return gp100_uk45_amplifier_reset(
            &processor->amplifier->uk45, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 12u)
        return gp100_uk50jp_amplifier_reset(
            &processor->amplifier->uk50jp, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]), control_u8(parameter[6]));
    GP100_EFFECT_CASE(AMPLIFIER, 13u)
        return gp100_uk800_amplifier_reset(
            &processor->amplifier->uk800, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 14u)
        return gp100_flagman_amplifier_reset(
            &processor->amplifier->flagman, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 15u)
        return gp100_z38_od_amplifier_reset(
            &processor->amplifier->z38_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 16u)
        return gp100_bogsv_od_amplifier_reset(
            &processor->amplifier->bogsv_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 17u)
        return gp100_bellman59b_amplifier_reset(
            &processor->amplifier->bellman59b, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 18u)
        return gp100_foxy30tb_amplifier_reset(
            &processor->amplifier->foxy30tb, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 19u)
        return gp100_supdual_od_amplifier_reset(
            &processor->amplifier->supdual_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(AMPLIFIER, 20u)
        return gp100_match_od_amplifier_reset(
            &processor->amplifier->match_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 21u)
        return gp100_solo100_od_amplifier_reset(
            &processor->amplifier->solo100_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 22u)
        return gp100_lstar_od_amplifier_reset(
            &processor->amplifier->lstar_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 23u)
        return gp100_bad_kt_od_amplifier_reset(
            &processor->amplifier->bad_kt_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 24u)
        return gp100_mess2c1_amplifier_reset(
            &processor->amplifier->mess2c1, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 25u)
        return gp100_mess2c2_amplifier_reset(
            &processor->amplifier->mess2c2, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 26u)
        return gp100_knights_od_amplifier_reset(
            &processor->amplifier->knights_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(AMPLIFIER, 27u)
        return gp100_dizz_vh_amplifier_reset(
            &processor->amplifier->dizz_vh, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 28u)
        return gp100_eagle120_amplifier_reset(
            &processor->amplifier->eagle120, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 29u)
        return gp100_ev51_amplifier_reset(
            &processor->amplifier->ev51, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 30u)
        return gp100_solo100_ld_amplifier_reset(
            &processor->amplifier->solo100_ld, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 31u)
        return gp100_mess4_ld_amplifier_reset(
            &processor->amplifier->mess4_ld, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 32u)
        return gp100_mess_dualv_amplifier_reset(
            &processor->amplifier->mess_dualv, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 33u)
        return gp100_power_ld_amplifier_reset(
            &processor->amplifier->power_ld, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 34u)
        return gp100_flagman_plus_amplifier_reset(
            &processor->amplifier->flagman_plus, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 35u)
        return gp100_juice_r100_amplifier_reset(
            &processor->amplifier->juice_r100, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(AMPLIFIER, 36u)
        return gp100_mess_dualm_amplifier_reset(
            &processor->amplifier->mess_dualm, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 37u)
        return gp100_bog_bluev_amplifier_reset(
            &processor->amplifier->bog_bluev, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 38u)
        return gp100_bog_redm_amplifier_reset(
            &processor->amplifier->bog_redm, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 39u)
        return gp100_uk900_amplifier_reset(
            &processor->amplifier->uk900, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 40u)
        return gp100_classic_bass_amplifier_reset(
            &processor->amplifier->classic_bass, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    GP100_EFFECT_CASE(AMPLIFIER, 41u)
        return gp100_bass_pre_amplifier_reset(
            &processor->amplifier->bass_pre, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(AMPLIFIER, 42u)
        return gp100_mini_bass_amplifier_reset(
            &processor->amplifier->mini_bass, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(AMPLIFIER, 43u)
        return gp100_foxy_bass_amplifier_reset(
            &processor->amplifier->foxy_bass, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(AMPLIFIER, 44u)
        return gp100_mess_bass_amplifier_reset(
            &processor->amplifier->mess_bass, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(AMPLIFIER, 45u)
        return gp100_ac_pre_amplifier_reset(
            &processor->amplifier->ac_pre, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]));
    default:
        return false;
    }
}

static bool process_amplifier(
    gp100_effect_processor_t *processor,
    const gp100_effect_slot_state_t *slot,
    const float parameter[GP100_EFFECT_MAX_PARAMETERS],
    float *samples,
    size_t frame_count)
{
    if ((GP100_PROFILE_AMPLIFIER >> 46u) != 0u &&
        slot->algorithm_index >= 46u && slot->algorithm_index <= 50u) {
        return gp100_snap_tone_process_stereo(
            &processor->amplifier->snap_tone, parameter, slot->enabled,
            samples, frame_count);
    }
    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(AMPLIFIER, 0u)
        return gp100_tweedy_amplifier_process(
            &processor->amplifier->tweedy, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 1u)
        return gp100_bellman59n_amplifier_process(
            &processor->amplifier->bellman59n, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 2u)
        return gp100_dark_twin_amplifier_process(
            &processor->amplifier->dark_twin, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 3u)
        return gp100_lstar_cl_amplifier_process(
            &processor->amplifier->lstar_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 4u)
        return gp100_foxy30n_amplifier_process(
            &processor->amplifier->foxy30n, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 5u)
        return gp100_bogsv_cl_amplifier_process(
            &processor->amplifier->bogsv_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 6u)
        return gp100_j120_cl_amplifier_process(
            &processor->amplifier->j120_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 7u)
        return gp100_match_cl_amplifier_process(
            &processor->amplifier->match_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 8u)
        return gp100_z38_cl_amplifier_process(
            &processor->amplifier->z38_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 9u)
        return gp100_knights_cl_amplifier_process(
            &processor->amplifier->knights_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 10u)
        return gp100_bad_kt_cl_amplifier_process(
            &processor->amplifier->bad_kt_cl, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 11u)
        return gp100_uk45_amplifier_process(
            &processor->amplifier->uk45, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 12u)
        return gp100_uk50jp_amplifier_process(
            &processor->amplifier->uk50jp, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]), control_u8(parameter[6]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 13u)
        return gp100_uk800_amplifier_process(
            &processor->amplifier->uk800, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 14u)
        return gp100_flagman_amplifier_process(
            &processor->amplifier->flagman, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 15u)
        return gp100_z38_od_amplifier_process(
            &processor->amplifier->z38_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 16u)
        return gp100_bogsv_od_amplifier_process(
            &processor->amplifier->bogsv_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 17u)
        return gp100_bellman59b_amplifier_process(
            &processor->amplifier->bellman59b, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 18u)
        return gp100_foxy30tb_amplifier_process(
            &processor->amplifier->foxy30tb, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 19u)
        return gp100_supdual_od_amplifier_process(
            &processor->amplifier->supdual_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 20u)
        return gp100_match_od_amplifier_process(
            &processor->amplifier->match_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 21u)
        return gp100_solo100_od_amplifier_process(
            &processor->amplifier->solo100_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 22u)
        return gp100_lstar_od_amplifier_process(
            &processor->amplifier->lstar_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 23u)
        return gp100_bad_kt_od_amplifier_process(
            &processor->amplifier->bad_kt_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 24u)
        return gp100_mess2c1_amplifier_process(
            &processor->amplifier->mess2c1, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 25u)
        return gp100_mess2c2_amplifier_process(
            &processor->amplifier->mess2c2, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 26u)
        return gp100_knights_od_amplifier_process(
            &processor->amplifier->knights_od, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 27u)
        return gp100_dizz_vh_amplifier_process(
            &processor->amplifier->dizz_vh, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 28u)
        return gp100_eagle120_amplifier_process(
            &processor->amplifier->eagle120, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 29u)
        return gp100_ev51_amplifier_process(
            &processor->amplifier->ev51, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 30u)
        return gp100_solo100_ld_amplifier_process(
            &processor->amplifier->solo100_ld, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 31u)
        return gp100_mess4_ld_amplifier_process(
            &processor->amplifier->mess4_ld, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 32u)
        return gp100_mess_dualv_amplifier_process(
            &processor->amplifier->mess_dualv, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 33u)
        return gp100_power_ld_amplifier_process(
            &processor->amplifier->power_ld, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 34u)
        return gp100_flagman_plus_amplifier_process(
            &processor->amplifier->flagman_plus, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 35u)
        return gp100_juice_r100_amplifier_process(
            &processor->amplifier->juice_r100, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 36u)
        return gp100_mess_dualm_amplifier_process(
            &processor->amplifier->mess_dualm, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 37u)
        return gp100_bog_bluev_amplifier_process(
            &processor->amplifier->bog_bluev, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 38u)
        return gp100_bog_redm_amplifier_process(
            &processor->amplifier->bog_redm, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 39u)
        return gp100_uk900_amplifier_process(
            &processor->amplifier->uk900, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 40u)
        return gp100_classic_bass_amplifier_process(
            &processor->amplifier->classic_bass, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 41u)
        return gp100_bass_pre_amplifier_process(
            &processor->amplifier->bass_pre, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 42u)
        return gp100_mini_bass_amplifier_process(
            &processor->amplifier->mini_bass, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 43u)
        return gp100_foxy_bass_amplifier_process(
            &processor->amplifier->foxy_bass, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 44u)
        return gp100_mess_bass_amplifier_process(
            &processor->amplifier->mess_bass, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]),
            samples, frame_count, slot->enabled);
    GP100_EFFECT_CASE(AMPLIFIER, 45u)
        return gp100_ac_pre_amplifier_process(
            &processor->amplifier->ac_pre, control_u8(parameter[0]), control_u8(parameter[1]), control_u8(parameter[2]), control_u8(parameter[3]), control_u8(parameter[4]), control_u8(parameter[5]),
            samples, frame_count, slot->enabled);
    default:
        return false;
    }
}

static uint8_t control_u8(float value)
{
    if (value <= 0.0f) return 0u;
    if (value >= 255.0f) return 255u;
    return (uint8_t)(value + 0.5f);
}

static int8_t control_i8(float value)
{
    if (value <= -128.0f) return INT8_MIN;
    if (value >= 127.0f) return INT8_MAX;
    return (int8_t)(value < 0.0f ? value - 0.5f : value + 0.5f);
}

static bool control_bool(float value)
{
    return value >= 0.5f;
}

static bool reset_modulation(gp100_effect_processor_t *processor,
                             const gp100_effect_slot_state_t *slot,
                             const float parameter[5])
{
    if (slot->algorithm_index == 1u) {
        gp100_g_chorus_t *chorus = &processor->modulation->g_chorus;
        const bool same_algorithm = processor->modulation_loaded &&
            processor->modulation_algorithm == slot->algorithm_index;
        float oldest_input[2] = {0.0f, 0.0f};
        float oldest_output[2] = {0.0f, 0.0f};

        /* The initializer clears only the three newer taps in each history. */
        if (same_algorithm) {
            for (size_t channel = 0u; channel < 2u; ++channel) {
                oldest_input[channel] = chorus->output_filter[channel].x[3];
                oldest_output[channel] = chorus->output_filter[channel].y[3];
            }
        }
        if (!gp100_g_chorus_reset(
                chorus, control_u8(parameter[0]), parameter[1],
                control_u8(parameter[2]), control_bool(parameter[3]))) {
            return false;
        }
        for (size_t channel = 0u; channel < 2u; ++channel) {
            chorus->output_filter[channel].x[3] = oldest_input[channel];
            chorus->output_filter[channel].y[3] = oldest_output[channel];
        }
        return true;
    }
    /* Each reset below clears its own state; the union is as large as Detune (33 KB). */
    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(MODULATION, 0u)
        return gp100_a_chorus_reset(
            &processor->modulation->a_chorus, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_bool(parameter[3]));
    GP100_EFFECT_CASE(MODULATION, 2u)
        return gp100_b_chorus_reset(
            &processor->modulation->b_chorus, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_bool(parameter[3]));
    GP100_EFFECT_CASE(MODULATION, 3u)
        return gp100_detune_reset(
            &processor->modulation->detune, control_i8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]));
    GP100_EFFECT_CASE(MODULATION, 4u)
        return gp100_flanger_reset(
            &processor->modulation->flanger, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_u8(parameter[3]), control_bool(parameter[4]));
    GP100_EFFECT_CASE(MODULATION, 5u)
        return gp100_vibrato_reset(
            &processor->modulation->vibrato, control_u8(parameter[0]),
            parameter[1], control_bool(parameter[2]));
    GP100_EFFECT_CASE(MODULATION, 6u)
        return gp100_phaser_reset(
            &processor->modulation->phaser, parameter[0],
            control_bool(parameter[1]));
    GP100_EFFECT_CASE(MODULATION, 7u)
        return gp100_vibe_reset(
            &processor->modulation->vibe, control_u8(parameter[0]),
            parameter[1], control_bool(parameter[2]));
    GP100_EFFECT_CASE(MODULATION, 8u)
        return gp100_opto_trem_reset(
            &processor->modulation->opto_trem, control_u8(parameter[0]),
            parameter[1], control_bool(parameter[2]));
    GP100_EFFECT_CASE(MODULATION, 9u)
        return gp100_sine_trem_reset(
            &processor->modulation->sine_trem, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_bool(parameter[3]));
    GP100_EFFECT_CASE(MODULATION, 10u)
        return gp100_triangle_trem_reset(
            &processor->modulation->triangle_trem,
            control_u8(parameter[0]), parameter[1],
            control_u8(parameter[2]), control_bool(parameter[3]));
    GP100_EFFECT_CASE(MODULATION, 11u)
        return gp100_bias_trem_reset(
            &processor->modulation->bias_trem, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_bool(parameter[3]), control_u8(parameter[4]));
    GP100_EFFECT_CASE(MODULATION, GP100_MODULATION_ROTARY) {
        const gp100_rotary_params_t p = rotary_params(parameter);
        gp100_rotary_reset(&processor->modulation->rotary, &p);
        return true;
    }
    default:
        return is_builder_algorithm(slot->algorithm_index) &&
               reset_fx_builder(processor, slot->algorithm_index, parameter);
    }
}

static bool process_modulation(gp100_effect_processor_t *processor,
                               const gp100_effect_slot_state_t *slot,
                               const float parameter[5],
                               float *samples,
                               size_t frame_count)
{
    const bool enabled = slot->enabled;
    const uint16_t period = processor->tempo_period_ms;

    switch (slot->algorithm_index) {
    GP100_EFFECT_CASE(MODULATION, 0u)
        return gp100_a_chorus_process(
            &processor->modulation->a_chorus, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_bool(parameter[3]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 1u)
        return gp100_g_chorus_process(
            &processor->modulation->g_chorus, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_bool(parameter[3]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 2u)
        return gp100_b_chorus_process(
            &processor->modulation->b_chorus, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_bool(parameter[3]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 3u)
        return gp100_detune_process(
            &processor->modulation->detune, control_i8(parameter[0]),
            control_u8(parameter[1]), control_u8(parameter[2]),
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 4u)
        return gp100_flanger_process(
            &processor->modulation->flanger, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_u8(parameter[3]), control_bool(parameter[4]), period,
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 5u)
        return gp100_vibrato_process(
            &processor->modulation->vibrato, control_u8(parameter[0]),
            parameter[1], control_bool(parameter[2]), period,
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 6u)
        return gp100_phaser_process(
            &processor->modulation->phaser, parameter[0],
            control_bool(parameter[1]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 7u)
        return gp100_vibe_process(
            &processor->modulation->vibe, control_u8(parameter[0]),
            parameter[1], control_bool(parameter[2]), period,
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 8u)
        return gp100_opto_trem_process(
            &processor->modulation->opto_trem, control_u8(parameter[0]),
            parameter[1], control_bool(parameter[2]), period,
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 9u)
        return gp100_sine_trem_process(
            &processor->modulation->sine_trem, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_bool(parameter[3]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 10u)
        return gp100_triangle_trem_process(
            &processor->modulation->triangle_trem, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_bool(parameter[3]), period, samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, 11u)
        return gp100_bias_trem_process(
            &processor->modulation->bias_trem, control_u8(parameter[0]),
            parameter[1], control_u8(parameter[2]),
            control_bool(parameter[3]), control_u8(parameter[4]), period,
            samples, frame_count, enabled);
    GP100_EFFECT_CASE(MODULATION, GP100_MODULATION_ROTARY) {
        const gp100_rotary_params_t p = rotary_params(parameter);
        gp100_rotary_process(&processor->modulation->rotary, &p, samples, frame_count, enabled);
        return true;
    }
    default:
        if (!is_builder_algorithm(slot->algorithm_index)) return false;
        if (!fx_builder_state(processor)->configured) return true;   /* empty / refused slot: audio untouched */
        if (period != 0u) gp100_fx_builder_set_tempo(fx_builder_state(processor), 60000.0f / (float)period);
        return gp100_fx_builder_process(fx_builder_state(processor), parameter, samples, frame_count, enabled);
    }
}

void gp100_effect_processor_reset(
    gp100_effect_processor_t *processor)
{
    if (processor == NULL) return;
    memset(processor, 0, sizeof(*processor));
    processor->tempo_period_ms = 60000u /
        GP100_EFFECT_PROCESSOR_DEFAULT_TEMPO_BPM;
}

size_t gp100_effect_processor_state_size(gp100_effect_family_t family)
{
    static const size_t sizes[] = {
        [GP100_EFFECT_PRE_FX] = sizeof(gp100_pre_fx_processor_state_t),
        [GP100_EFFECT_DISTORTION] = sizeof(gp100_distortion_processor_state_t),
        [GP100_EFFECT_AMPLIFIER] = sizeof(gp100_amplifier_processor_state_t),
        [GP100_EFFECT_MODULATION] = sizeof(gp100_modulation_processor_state_t),
        [GP100_EFFECT_DELAY] = sizeof(gp100_delay_processor_state_t),
        [GP100_EFFECT_REVERB] = sizeof(gp100_room_reverb_t),
        [GP100_EFFECT_NOISE_REDUCTION] = sizeof(gp100_noise_gate_t),
        [GP100_EFFECT_EQUALIZER] = sizeof(gp100_equalizer_t),
        [GP100_EFFECT_CABINET] = sizeof(gp100_cabinet_memory_t),
    };
    return (unsigned)family < GP100_EFFECT_FAMILY_COUNT ? sizes[family] : 0u;
}

/* A delay is 40 times as big as the biggest other effect, so each gets only its own: Slapback has 0.3 s, Sweet Echo and 999 Echo are mono. */
static const uint32_t s_delay_state_bytes[] = {
    sizeof(gp100_sweet_delay_t), sizeof(gp100_p_echo_t), sizeof(gp100_m_echo_t), sizeof(gp100_t_echo_t),
    sizeof(gp100_echo_999_t), sizeof(gp100_rev_echo_t), sizeof(gp100_slapback_t), sizeof(gp100_vin_rack_t),
    sizeof(gp100_sweep_echo_t), sizeof(gp100_ping_pong_t), sizeof(gp100_m_echo2_t), sizeof(gp100_dual_echo_t),
    sizeof(gp100_psyche_delay_t),
};

size_t gp100_effect_processor_state_size_for(gp100_effect_family_t family, size_t algorithm_index)
{
    const size_t family_size = gp100_effect_processor_state_size(family);
    if (family == GP100_EFFECT_PRE_FX && algorithm_index == GP100_PRE_FX_NAM &&
        sizeof(gp100_nam_t) > family_size) {
        return sizeof(gp100_nam_t);
    }
    if (family == GP100_EFFECT_MODULATION) {
        unsigned slot;
        size_t need = 0u;
        if (gp100_fx_slot_for_algorithm(algorithm_index, &slot)) {
            need = FXB_MEMORY_OFFSET + gp100_fx_slot_info(slot)->memory;
        }
        if (need > family_size) return need;
    }
    if (family == GP100_EFFECT_DELAY && algorithm_index < sizeof(s_delay_state_bytes) / sizeof(s_delay_state_bytes[0])) {
        return s_delay_state_bytes[algorithm_index];
    }
    const gp100_extra_effect_t *extra = gp100_extra_effect(family, algorithm_index);
    if (extra != NULL && extra->state_bytes > family_size) {
        return extra->state_bytes;
    }
    return family_size;
}

bool gp100_effect_processor_bind(gp100_effect_processor_t *processor,
                                 gp100_effect_family_t family,
                                 void *state)
{
    if (processor == NULL || state == NULL) {
        return false;
    }
    switch (family) {
    case GP100_EFFECT_PRE_FX: processor->pre_fx = state; break;
    case GP100_EFFECT_DISTORTION: processor->distortion = state; break;
    case GP100_EFFECT_AMPLIFIER: processor->amplifier = state; break;
    case GP100_EFFECT_MODULATION: processor->modulation = state; break;
    case GP100_EFFECT_DELAY: processor->delay = state; break;
    case GP100_EFFECT_REVERB: processor->reverb = state; break;
    case GP100_EFFECT_NOISE_REDUCTION: processor->noise_reduction = state; break;
    case GP100_EFFECT_EQUALIZER: processor->equalizer = state; break;
    case GP100_EFFECT_CABINET:
        processor->cabinet = &((gp100_cabinet_memory_t *)state)->cabinet;
        processor->cabinet_extras = &((gp100_cabinet_memory_t *)state)->extras;
        break;
    default: return false;
    }
    processor->bound_families |= (uint16_t)(1u << family);
    return true;
}

void gp100_effect_processor_set_cabinet_extras(gp100_effect_processor_t *processor, gp100_cabinet_extras_t *extras)
{
    processor->cabinet_extras = extras;
}

bool gp100_effect_processor_set_tempo_bpm(
    gp100_effect_processor_t *processor,
    uint16_t tempo_bpm)
{
    if (processor == NULL || tempo_bpm < 40u || tempo_bpm > 250u) {
        return false;
    }
    processor->tempo_period_ms =
        (uint16_t)((60000u + tempo_bpm / 2u) / tempo_bpm);
    return true;
}

bool gp100_effect_processor_set_asset_reader(
    gp100_effect_processor_t *processor,
    gp100_effect_asset_read_fn read_asset,
    void *context)
{
    if (processor == NULL) {
        return false;
    }
    processor->asset_read = read_asset;
    processor->asset_context = context;
    processor->cabinet_loaded = false;
    if (processor->cabinet != NULL) {
        gp100_cabinet_reset(processor->cabinet);
    }
    if (processor->amplifier_loaded && processor->amplifier_algorithm >= 46u) {
        processor->amplifier_loaded = false;
        memset(&processor->amplifier->snap_tone, 0,
               sizeof(processor->amplifier->snap_tone));
    }
    return true;
}

void gp100_effect_processor_set_gate_detector(
    gp100_effect_processor_t *processor,
    const float *interleaved_stereo,
    size_t frame_count)
{
    if (processor != NULL) {
        processor->gate_detector = interleaved_stereo;
        processor->gate_detector_frames = interleaved_stereo == NULL ? 0u : frame_count;
    }
}

void gp100_effect_processor_recall_preset(
    gp100_effect_processor_t *processor,
    const gp100_effect_runtime_t *effects)
{
    if (processor != NULL && effects != NULL) {
        uint16_t initialize = 0u;
        for (size_t family = 0u; family < GP100_EFFECT_FAMILY_COUNT;
             ++family) {
            if (effects->slots[family].algorithm_loaded) {
                initialize |= (uint16_t)(UINT16_C(1) << family);
            }
        }
        processor->recall_initialize_mask = initialize;
    }
}

bool gp100_effect_processor_invalidate_cabinet(
    gp100_effect_processor_t *processor,
    uint16_t cabinet_index)
{
    if (processor == NULL || cabinet_index >= GP100_CABINET_COUNT) {
        return false;
    }
    if (processor->cabinet_loaded &&
        (processor->cabinet_algorithm == cabinet_index || processor->cabinet_second == cabinet_index + 1u)) {
        processor->cabinet_reload_pending = true;
    }
    return true;
}

bool gp100_effect_processor_invalidate_user_amp(
    gp100_effect_processor_t *processor,
    uint8_t user_index)
{
    uint16_t algorithm_index;

    if (processor == NULL ||
        user_index >= GP100_SYSEX_USER_AMP_SLOT_COUNT) {
        return false;
    }
    algorithm_index = (uint16_t)(46u + user_index);
    if (processor->amplifier_loaded &&
        processor->amplifier_algorithm == algorithm_index) {
        processor->amplifier_loaded = false;
        memset(&processor->amplifier->snap_tone, 0,
               sizeof(processor->amplifier->snap_tone));
    }
    return true;
}

uint16_t gp100_effect_processor_supported_families(void)
{
    return GP100_EFFECT_PROCESSOR_PRE_FX_MASK |
           GP100_EFFECT_PROCESSOR_DISTORTION_MASK |
           GP100_EFFECT_PROCESSOR_AMPLIFIER_MASK |
           GP100_EFFECT_PROCESSOR_NOISE_REDUCTION_MASK |
           GP100_EFFECT_PROCESSOR_CABINET_MASK |
           GP100_EFFECT_PROCESSOR_EQUALIZER_MASK |
           GP100_EFFECT_PROCESSOR_MODULATION_MASK |
           GP100_EFFECT_PROCESSOR_DELAY_MASK |
           GP100_EFFECT_PROCESSOR_REVERB_MASK;
}

static gp100_effect_processor_result_t process_slot(
    gp100_effect_processor_t *processor,
    gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot,
    float *interleaved_stereo,
    size_t frame_count,
    bool prepare_only)
{
    float parameter[GP100_EFFECT_MAX_PARAMETERS];
    size_t parameter_count;
    size_t index;
    bool reset_required;
    uint16_t family_bit;
    bool preset_recalled;

    if (processor == NULL || slot == NULL ||
        (frame_count != 0u && interleaved_stereo == NULL) ||
        (unsigned)family >= GP100_EFFECT_FAMILY_COUNT ||
        frame_count > SIZE_MAX / 2u) {
        return GP100_EFFECT_PROCESSOR_INVALID;
    }
    if (family != GP100_EFFECT_PRE_FX &&
        family != GP100_EFFECT_DISTORTION &&
        family != GP100_EFFECT_AMPLIFIER &&
        family != GP100_EFFECT_NOISE_REDUCTION &&
        family != GP100_EFFECT_CABINET &&
        family != GP100_EFFECT_EQUALIZER &&
        family != GP100_EFFECT_MODULATION &&
        family != GP100_EFFECT_DELAY &&
        family != GP100_EFFECT_REVERB) {
        ++processor->unsupported_blocks;
        return GP100_EFFECT_PROCESSOR_UNSUPPORTED;
    }
    if (!slot->algorithm_loaded) {
        ++processor->bypassed_blocks;
        return GP100_EFFECT_PROCESSOR_BYPASSED;
    }
    /* Left out by the build's profile or by the player (gp100_effect_installed): its code may not be there. */
    if (!gp100_effect_available(family, slot->algorithm_index)) {
        if (slot->algorithm_index >= gp100_effect_algorithm_count(family)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
        if (prepare_only) return GP100_EFFECT_PROCESSOR_PROCESSED;
        ++processor->bypassed_blocks;
        return GP100_EFFECT_PROCESSOR_BYPASSED;
    }
    if ((processor->bound_families & (1u << family)) == 0u) {
        return GP100_EFFECT_PROCESSOR_INVALID;
    }
    if ((family == GP100_EFFECT_CABINET ||
         (family == GP100_EFFECT_AMPLIFIER &&
          slot->algorithm_index >= 46u)) &&
        processor->asset_read == NULL) {
        ++processor->unsupported_blocks;
        return GP100_EFFECT_PROCESSOR_UNSUPPORTED;
    }
    if (!prepare_only &&
        processor->transition[family].settled != (uint8_t)slot->enabled) {
        return gp100_effect_transition_process(processor, family, slot,
                                               interleaved_stereo, frame_count);
    }
    processor->preparing = prepare_only;
    parameter_count = gp100_effect_parameter_count(
        family, slot->algorithm_index);
    if (parameter_count == 0u || parameter_count > GP100_EFFECT_MAX_PARAMETERS) {
        ++processor->processing_errors;
        return GP100_EFFECT_PROCESSOR_ERROR;
    }
    /* Ten stores: the initializer this replaces, or a plain loop, is a call to memset for these 40 bytes in
     * every slot and block. */
#pragma GCC unroll 10
    for (index = 0u; index < GP100_EFFECT_MAX_PARAMETERS; ++index) {
        parameter[index] = 0.0f;
    }
    for (index = 0u; index < parameter_count; ++index) {
        if (!parameter_value(family, slot, index, &parameter[index])) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    }
    family_bit = (uint16_t)(UINT16_C(1) << family);
    preset_recalled = (processor->recall_initialize_mask & family_bit) != 0u;
    processor->recall_initialize_mask &= (uint16_t)~family_bit;
    const gp100_extra_effect_t *extra = gp100_extra_effect(family, slot->algorithm_index);
    if (extra != NULL) {
        if (!gp100_extra_run(processor, family, slot, extra, parameter, interleaved_stereo, frame_count, prepare_only,
                             preset_recalled)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    } else if (GP100_PROFILE_PRE_FX && family == GP100_EFFECT_PRE_FX) {
        reset_required = preset_recalled || !processor->pre_fx_loaded ||
            processor->pre_fx_algorithm != slot->algorithm_index;
        if (!reset_required && slot->family == GP100_EFFECT_PRE_FX &&
            slot->algorithm_index == GP100_PRE_FX_NAM) {
            /* A new Capture choice, or a changed capture store, rebinds the network without a preset recall. */
            reset_required = (prepare_only || !gp100_nam_deferred()) &&
                gp100_nam_needs_reload(nam_state(processor), parameter);
        }
        if (reset_required && !reset_pre_fx(processor, slot, parameter)) {
            processor->pre_fx_loaded = false;
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
        if (reset_required) {
            processor->pre_fx_algorithm = slot->algorithm_index;
            processor->pre_fx_loaded = true;
        }
        if (!prepare_only && !process_pre_fx(processor, slot, parameter,
                            interleaved_stereo, frame_count)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    } else if (GP100_PROFILE_DISTORTION && family == GP100_EFFECT_DISTORTION) {
        reset_required = preset_recalled || !processor->distortion_loaded ||
            processor->distortion_algorithm != slot->algorithm_index;
        if (reset_required && !reset_distortion(processor, slot, parameter)) {
            processor->distortion_loaded = false;
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
        if (reset_required) {
            processor->distortion_algorithm = slot->algorithm_index;
            processor->distortion_loaded = true;
        }
        if (!prepare_only && !process_distortion(processor, slot, parameter,
                                interleaved_stereo, frame_count)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    } else if (GP100_PROFILE_AMPLIFIER && family == GP100_EFFECT_AMPLIFIER) {
        reset_required = !processor->amplifier_loaded ||
            processor->amplifier_algorithm != slot->algorithm_index;
        const bool reuse_asset = !reset_required && !slot->enabled;
        reset_required = reset_required || preset_recalled;
        if (reset_required &&
            !reset_amplifier(processor, slot, parameter, reuse_asset)) {
            processor->amplifier_loaded = false;
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
        if (reset_required) {
            processor->amplifier_algorithm = slot->algorithm_index;
            processor->amplifier_loaded = true;
        }
        if (!prepare_only && !process_amplifier(processor, slot, parameter,
                               interleaved_stereo, frame_count)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    } else if (GP100_PROFILE_NOISE_REDUCTION && family == GP100_EFFECT_NOISE_REDUCTION) {
        reset_required = preset_recalled || !processor->noise_reduction_loaded ||
            processor->noise_reduction_algorithm != slot->algorithm_index;
        if (reset_required &&
            !reset_noise_reduction(processor, slot, parameter)) {
            processor->noise_reduction_loaded = false;
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
        if (reset_required) {
            processor->noise_reduction_algorithm = slot->algorithm_index;
            processor->noise_reduction_loaded = true;
        }
        if (!prepare_only && !process_noise_reduction(processor, slot, parameter,
                                     interleaved_stereo, frame_count)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    } else if (GP100_PROFILE_CABINET && family == GP100_EFFECT_CABINET) {
        reset_required = !processor->cabinet_loaded ||
            processor->cabinet_algorithm != slot->algorithm_index;
        /* A rewritten record is read again only by a prepare (main loop). */
        const bool rewritten =
            prepare_only && processor->cabinet_reload_pending;
        const unsigned second = gp100_cabinet_second_choice(parameter[GP100_CABINET_SECOND]);
        const bool loads = reset_required || preset_recalled || rewritten;
        if (loads) {
            const bool from_flash =
                reset_required || rewritten || slot->enabled;
            if (!load_cabinet(processor, slot->algorithm_index, from_flash)) {
                processor->cabinet_loaded = false;
                ++processor->processing_errors;
                return GP100_EFFECT_PROCESSOR_ERROR;
            }
            gp100_cabinet_set_trim(processor->cabinet, gp100_cabinet_trim_db(slot->algorithm_index));
            processor->cabinet_algorithm = slot->algorithm_index;
            processor->cabinet_loaded = true;
            if (from_flash) {
                processor->cabinet_reload_pending = false;
            }
        }
        /* It is fitted to the first one, so it comes with it. Another choice alone waits for the next prepare. */
        if (loads ? second != 0u || processor->cabinet_second != 0u : prepare_only && second != processor->cabinet_second) {
            load_second_cabinet(processor, second);
        }
        if (!prepare_only && !gp100_cabinet_process_shaped(
                processor->cabinet, processor->cabinet_extras, parameter, interleaved_stereo,
                frame_count, slot->enabled)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    } else if (GP100_PROFILE_EQUALIZER && family == GP100_EFFECT_EQUALIZER) {
        reset_required = preset_recalled || !processor->equalizer_loaded ||
            processor->equalizer_algorithm != slot->algorithm_index;
        if (reset_required && !reset_equalizer(processor, slot, parameter)) {
            processor->equalizer_loaded = false;
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
        if (reset_required) {
            processor->equalizer_algorithm = slot->algorithm_index;
            processor->equalizer_loaded = true;
        }
        if (!prepare_only && !process_equalizer(processor, slot, parameter,
                               interleaved_stereo, frame_count)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    } else if (GP100_PROFILE_MODULATION && family == GP100_EFFECT_MODULATION) {
        reset_required = preset_recalled || !processor->modulation_loaded ||
            processor->modulation_algorithm != slot->algorithm_index;
        if (prepare_only && !reset_required && gp100_fx_slot_for_algorithm(slot->algorithm_index, NULL)) {
            /* The recipe in the slot was replaced: rebuild. Not in the audio interrupt: the new one may need more memory
             * than this state was given, so the old one (the builder has its own copy) plays on until the chain is prepared. */
            reset_required = fx_builder_state(processor)->generation != gp100_fx_slots_generation();
        }
        if (reset_required && !reset_modulation(processor, slot, parameter)) {
            processor->modulation_loaded = false;
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
        if (reset_required) {
            processor->modulation_algorithm = slot->algorithm_index;
            processor->modulation_loaded = true;
        }
        if (!prepare_only && !process_modulation(processor, slot, parameter,
                                interleaved_stereo, frame_count)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    } else if (GP100_PROFILE_DELAY && family == GP100_EFFECT_DELAY) {
        reset_required = preset_recalled || !processor->delay_loaded ||
            processor->delay_algorithm != slot->algorithm_index;
        if (reset_required && !reset_delay(processor, slot, parameter)) {
            processor->delay_loaded = false;
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
        if (reset_required) {
            processor->delay_algorithm = slot->algorithm_index;
            processor->delay_loaded = true;
        }
        if (!prepare_only && !process_delay(processor, slot, parameter,
                           interleaved_stereo, frame_count)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    } else if (GP100_PROFILE_REVERB) {
        reset_required = preset_recalled || !processor->reverb_loaded ||
            processor->reverb_algorithm != slot->algorithm_index;
        if (reset_required && !reset_reverb(processor, slot, parameter)) {
            processor->reverb_loaded = false;
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
        if (reset_required) {
            processor->reverb_algorithm = slot->algorithm_index;
            processor->reverb_loaded = true;
        }
        if (!prepare_only && !process_reverb(processor, slot, parameter,
                            interleaved_stereo, frame_count)) {
            ++processor->processing_errors;
            return GP100_EFFECT_PROCESSOR_ERROR;
        }
    }
    if (prepare_only) {
        gp100_effect_transition_prepared(processor, family, slot);
        return GP100_EFFECT_PROCESSOR_PROCESSED;
    }
    if (!slot->enabled) {
        ++processor->bypassed_blocks;
        return GP100_EFFECT_PROCESSOR_BYPASSED;
    }
    ++processor->processed_blocks;
    return GP100_EFFECT_PROCESSOR_PROCESSED;
}

bool gp100_effect_processor_prepare(
    gp100_effect_processor_t *processor,
    const gp100_effect_runtime_t *effects)
{
    bool ready = true;

    if (processor == NULL || effects == NULL) {
        return false;
    }
    for (size_t family = 0u; family < GP100_EFFECT_FAMILY_COUNT; ++family) {
        const gp100_effect_slot_state_t *slot = &effects->slots[family];
        if (slot->algorithm_loaded &&
            process_slot(processor, (gp100_effect_family_t)family,
                         slot, NULL, 0u, true) !=
                GP100_EFFECT_PROCESSOR_PROCESSED) {
            ready = false;
        }
    }
    return ready;
}

bool gp100_effect_processor_prepare_slot(
    gp100_effect_processor_t *processor,
    gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot)
{
    return process_slot(processor, family, slot, NULL, 0u, true) ==
           GP100_EFFECT_PROCESSOR_PROCESSED;
}

gp100_effect_processor_result_t gp100_effect_processor_process(
    gp100_effect_processor_t *processor,
    gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot,
    float *interleaved_stereo,
    size_t frame_count)
{
    return process_slot(processor, family, slot, interleaved_stereo,
                        frame_count, false);
}

void gp100_effect_processor_chain_callback(
    void *context,
    gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot,
    float *interleaved_stereo,
    size_t frame_count)
{
    (void)gp100_effect_processor_process(
        (gp100_effect_processor_t *)context, family, slot,
        interleaved_stereo, frame_count);
}

gp100_effect_chain_ops_t gp100_effect_processor_chain_ops(
    gp100_effect_processor_t *processor)
{
    gp100_effect_chain_ops_t ops;

    ops.context = processor;
    ops.process_effect = processor == NULL
        ? NULL : gp100_effect_processor_chain_callback;
    ops.post_process = NULL;
    return ops;
}
