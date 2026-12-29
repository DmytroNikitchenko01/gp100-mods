#ifndef GP100_EFFECT_PROCESSOR_H
#define GP100_EFFECT_PROCESSOR_H

#include "audio/effects/dynamics/output_limiter.h"
#include "audio/effects/builder/fx_builder.h"
#include "audio/effects/modulation/a_chorus.h"
#include "audio/effects/tone/acoustic_simulator.h"
#include "audio/effects/wah/auto_wah.h"
#include "audio/effects/wah/balls.h"
#include "audio/effects/modulation/b_chorus.h"
#include "audio/effects/modulation/bias_trem.h"
#include "audio/effects/drive/booster.h"
#include "audio/effects/cab/cabinet.h"
#include "audio/effects/wah/classic_wah.h"
#include "audio/effects/wah/c_wah2.h"
#include "audio/effects/reverb/church_reverb.h"
#include "audio/effects/reverb/clear_sky_reverb.h"
#include "audio/effects/reverb/deep_sea_reverb.h"
#include "audio/effects/dynamics/compressor.h"
#include "audio/effects/pitch/detune.h"
#include "audio/effects/delay/dual_echo.h"
#include "audio/effects/delay/psyche_delay.h"
#include "audio/effects/delay/echo_999.h"
#include "audio/effects/wah/envelope.h"
#include "audio/effects/tone/equalizer.h"
#include "effect_chain.h"
#include "audio/effects/modulation/flanger.h"
#include "audio/effects/modulation/g_chorus.h"
#include "audio/effects/reverb/hall_reverb.h"
#include "audio/effects/pitch/hammy.h"
#include "audio/effects/delay/m_echo.h"
#include "audio/effects/delay/m_echo2.h"
#include "audio/effects/reverb/mod_verb_reverb.h"
#include "audio/effects/reverb/n_star_reverb.h"
#include "audio/effects/dynamics/noise_gate.h"
#include "audio/effects/pitch/octaver.h"
#include "audio/effects/pitch/octb.h"
#include "audio/effects/modulation/opto_trem.h"
#include "audio/effects/modulation/phaser.h"
#include "audio/effects/reverb/plate_reverb.h"
#include "audio/effects/pitch/pitch_bender.h"
#include "audio/effects/pitch/pitch_shifter.h"
#include "audio/effects/delay/p_echo.h"
#include "audio/effects/delay/ping_pong.h"
#include "audio/effects/delay/rev_echo.h"
#include "audio/effects/reverb/room_reverb.h"
#include "audio/effects/modulation/ring_modulator.h"
#include "audio/effects/modulation/rotary.h"
#include "audio/effects/drive/saturate.h"
#include "audio/effects/reverb/shimmer_reverb.h"
#include "audio/effects/modulation/sine_trem.h"
#include "audio/effects/delay/slapback.h"
#include "audio/effects/reverb/spring_reverb.h"
#include "audio/effects/amp/snap_tone.h"
#include "audio/effects/wah/step_filter.h"
#include "audio/effects/dynamics/studio_comp.h"
#include "audio/effects/delay/sweep_echo.h"
#include "audio/effects/delay/sweet_delay.h"
#include "audio/effects/delay/t_echo.h"
#include "audio/effects/wah/touch_wah.h"
#include "audio/effects/modulation/triangle_trem.h"
#include "audio/effects/modulation/vibe.h"
#include "audio/effects/modulation/vibrato.h"
#include "audio/effects/wah/vintage_wah.h"
#include "audio/effects/delay/vin_rack.h"
#include "audio/effects/drive/bass_distortion.h"
#include "audio/effects/drive/blues_overdrive.h"
#include "audio/effects/drive/chief.h"
#include "audio/effects/drive/darktale.h"
#include "audio/effects/drive/flex_overdrive.h"
#include "audio/effects/drive/green_overdrive.h"
#include "audio/effects/drive/la_charger.h"
#include "audio/effects/drive/lazaro.h"
#include "audio/effects/drive/penesas.h"
#include "audio/effects/drive/plustortion.h"
#include "audio/effects/drive/red_haze.h"
#include "audio/effects/drive/muff.h"
#include "audio/effects/drive/scream_overdrive.h"
#include "audio/effects/drive/sm_distortion.h"
#include "audio/effects/drive/super_overdrive.h"
#include "audio/effects/drive/taichi_overdrive.h"
#include "audio/effects/drive/tube_clipper.h"
#include "audio/effects/drive/yellow_overdrive.h"
#include "audio/effects/amp/tweedy_amplifier.h"
#include "audio/effects/amp/bellman59n_amplifier.h"
#include "audio/effects/amp/dark_twin_amplifier.h"
#include "audio/effects/amp/lstar_cl_amplifier.h"
#include "audio/effects/amp/foxy30n_amplifier.h"
#include "audio/effects/amp/bogsv_cl_amplifier.h"
#include "audio/effects/amp/j120_cl_amplifier.h"
#include "audio/effects/amp/match_cl_amplifier.h"
#include "audio/effects/amp/z38_cl_amplifier.h"
#include "audio/effects/amp/knights_cl_amplifier.h"
#include "audio/effects/amp/bad_kt_cl_amplifier.h"
#include "audio/effects/amp/uk45_amplifier.h"
#include "audio/effects/amp/uk50jp_amplifier.h"
#include "audio/effects/amp/uk800_amplifier.h"
#include "audio/effects/amp/flagman_amplifier.h"
#include "audio/effects/amp/z38_od_amplifier.h"
#include "audio/effects/amp/bogsv_od_amplifier.h"
#include "audio/effects/amp/bellman59b_amplifier.h"
#include "audio/effects/amp/foxy30tb_amplifier.h"
#include "audio/effects/amp/supdual_od_amplifier.h"
#include "audio/effects/amp/match_od_amplifier.h"
#include "audio/effects/amp/solo100_od_amplifier.h"
#include "audio/effects/amp/lstar_od_amplifier.h"
#include "audio/effects/amp/bad_kt_od_amplifier.h"
#include "audio/effects/amp/mess2c1_amplifier.h"
#include "audio/effects/amp/mess2c2_amplifier.h"
#include "audio/effects/amp/knights_od_amplifier.h"
#include "audio/effects/amp/dizz_vh_amplifier.h"
#include "audio/effects/amp/eagle120_amplifier.h"
#include "audio/effects/amp/ev51_amplifier.h"
#include "audio/effects/amp/solo100_ld_amplifier.h"
#include "audio/effects/amp/mess4_ld_amplifier.h"
#include "audio/effects/amp/mess_dualv_amplifier.h"
#include "audio/effects/amp/power_ld_amplifier.h"
#include "audio/effects/amp/flagman_plus_amplifier.h"
#include "audio/effects/amp/juice_r100_amplifier.h"
#include "audio/effects/amp/mess_dualm_amplifier.h"
#include "audio/effects/amp/bog_bluev_amplifier.h"
#include "audio/effects/amp/bog_redm_amplifier.h"
#include "audio/effects/amp/uk900_amplifier.h"
#include "audio/effects/nam/nam.h"
#include "audio/effects/amp/classic_bass_amplifier.h"
#include "audio/effects/amp/bass_pre_amplifier.h"
#include "audio/effects/amp/mini_bass_amplifier.h"
#include "audio/effects/amp/foxy_bass_amplifier.h"
#include "audio/effects/amp/mess_bass_amplifier.h"
#include "audio/effects/amp/ac_pre_amplifier.h"
#include "audio/effects/effect_transition.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define GP100_EFFECT_PROCESSOR_DEFAULT_TEMPO_BPM 120u
#define GP100_EFFECT_PROCESSOR_MODULATION_MASK \
    (UINT16_C(1) << GP100_EFFECT_MODULATION)
#define GP100_EFFECT_PROCESSOR_DELAY_MASK \
    (UINT16_C(1) << GP100_EFFECT_DELAY)
#define GP100_EFFECT_PROCESSOR_REVERB_MASK \
    (UINT16_C(1) << GP100_EFFECT_REVERB)
#define GP100_EFFECT_PROCESSOR_PRE_FX_MASK \
    (UINT16_C(1) << GP100_EFFECT_PRE_FX)
#define GP100_EFFECT_PROCESSOR_NOISE_REDUCTION_MASK \
    (UINT16_C(1) << GP100_EFFECT_NOISE_REDUCTION)
#define GP100_EFFECT_PROCESSOR_EQUALIZER_MASK \
    (UINT16_C(1) << GP100_EFFECT_EQUALIZER)
#define GP100_EFFECT_PROCESSOR_DISTORTION_MASK \
    (UINT16_C(1) << GP100_EFFECT_DISTORTION)
#define GP100_EFFECT_PROCESSOR_AMPLIFIER_MASK \
    (UINT16_C(1) << GP100_EFFECT_AMPLIFIER)
#define GP100_EFFECT_PROCESSOR_CABINET_MASK \
    (UINT16_C(1) << GP100_EFFECT_CABINET)

typedef bool (*gp100_effect_asset_read_fn)(
    void *context,
    uint32_t flash_offset,
    uint8_t *destination,
    size_t size);

typedef union gp100_pre_fx_processor_state {
    gp100_comp_t comp;
    gp100_comp4_t comp4;
    gp100_boost_t boost;
    gp100_boost14_t boost14;
    gp100_ac_sim_t ac_sim;
    gp100_touch_wah_t touch_wah;
    gp100_auto_wah_t auto_wah;
    gp100_balls_t balls;
    gp100_envelope_t envelope;
    gp100_studio_comp_t studio_comp;
    gp100_vintage_wah_t vintage_wah;
    gp100_classic_wah_t classic_wah;
    gp100_c_wah2_t c_wah2;
    gp100_octaver_t octaver;
    gp100_octb_t octb;
    gp100_pitch_shifter_t pitch_shifter;
    gp100_pitch_bender_t pitch_bender;
    gp100_hammy_t hammy;
    gp100_saturate_t saturate;
    gp100_step_filter_t step_filter;
    gp100_ring_modulator_t ring_modulator;
    struct {
        gp100_output_limiter_t state;
        gp100_output_limiter_config_t config;
    } limitter;
} gp100_pre_fx_processor_state_t;

typedef union gp100_distortion_processor_state {
    gp100_penesas_t penesas;
    gp100_scream_overdrive_t scream_overdrive;
    gp100_tube_clipper_t tube_clipper;
    gp100_taichi_overdrive_t taichi_overdrive;
    gp100_plustortion_t plustortion;
    gp100_chief_t chief;
    gp100_green_overdrive_t green_overdrive;
    gp100_yellow_overdrive_t yellow_overdrive;
    gp100_super_overdrive_t super_overdrive;
    gp100_blues_overdrive_t blues_overdrive;
    gp100_lazaro_t lazaro;
    gp100_red_haze_t red_haze;
    gp100_muff_t muff;
    gp100_darktale_t darktale;
    gp100_flex_overdrive_t flex_overdrive;
    gp100_sm_distortion_t sm_distortion;
    gp100_la_charger_t la_charger;
    gp100_bass_distortion_t bass_distortion;
    gp100_boost_t boost;
    gp100_boost14_t boost14;
} gp100_distortion_processor_state_t;

typedef union gp100_amplifier_processor_state {
    gp100_tweedy_amplifier_t tweedy;
    gp100_bellman59n_amplifier_t bellman59n;
    gp100_dark_twin_amplifier_t dark_twin;
    gp100_lstar_cl_amplifier_t lstar_cl;
    gp100_foxy30n_amplifier_t foxy30n;
    gp100_bogsv_cl_amplifier_t bogsv_cl;
    gp100_j120_cl_amplifier_t j120_cl;
    gp100_match_cl_amplifier_t match_cl;
    gp100_z38_cl_amplifier_t z38_cl;
    gp100_knights_cl_amplifier_t knights_cl;
    gp100_bad_kt_cl_amplifier_t bad_kt_cl;
    gp100_uk45_amplifier_t uk45;
    gp100_uk50jp_amplifier_t uk50jp;
    gp100_uk800_amplifier_t uk800;
    gp100_flagman_amplifier_t flagman;
    gp100_z38_od_amplifier_t z38_od;
    gp100_bogsv_od_amplifier_t bogsv_od;
    gp100_bellman59b_amplifier_t bellman59b;
    gp100_foxy30tb_amplifier_t foxy30tb;
    gp100_supdual_od_amplifier_t supdual_od;
    gp100_match_od_amplifier_t match_od;
    gp100_solo100_od_amplifier_t solo100_od;
    gp100_lstar_od_amplifier_t lstar_od;
    gp100_bad_kt_od_amplifier_t bad_kt_od;
    gp100_mess2c1_amplifier_t mess2c1;
    gp100_mess2c2_amplifier_t mess2c2;
    gp100_knights_od_amplifier_t knights_od;
    gp100_dizz_vh_amplifier_t dizz_vh;
    gp100_eagle120_amplifier_t eagle120;
    gp100_ev51_amplifier_t ev51;
    gp100_solo100_ld_amplifier_t solo100_ld;
    gp100_mess4_ld_amplifier_t mess4_ld;
    gp100_mess_dualv_amplifier_t mess_dualv;
    gp100_power_ld_amplifier_t power_ld;
    gp100_flagman_plus_amplifier_t flagman_plus;
    gp100_juice_r100_amplifier_t juice_r100;
    gp100_mess_dualm_amplifier_t mess_dualm;
    gp100_bog_bluev_amplifier_t bog_bluev;
    gp100_bog_redm_amplifier_t bog_redm;
    gp100_uk900_amplifier_t uk900;
    gp100_classic_bass_amplifier_t classic_bass;
    gp100_bass_pre_amplifier_t bass_pre;
    gp100_mini_bass_amplifier_t mini_bass;
    gp100_foxy_bass_amplifier_t foxy_bass;
    gp100_mess_bass_amplifier_t mess_bass;
    gp100_ac_pre_amplifier_t ac_pre;
    gp100_snap_tone_t snap_tone;
} gp100_amplifier_processor_state_t;

typedef union gp100_modulation_processor_state {
    gp100_a_chorus_t a_chorus;
    gp100_g_chorus_t g_chorus;
    gp100_b_chorus_t b_chorus;
    gp100_detune_t detune;
    gp100_flanger_t flanger;
    gp100_vibrato_t vibrato;
    gp100_phaser_t phaser;
    gp100_vibe_t vibe;
    gp100_opto_trem_t opto_trem;
    gp100_sine_trem_t sine_trem;
    gp100_triangle_trem_t triangle_trem;
    gp100_bias_trem_t bias_trem;
    gp100_rotary_t rotary;
} gp100_modulation_processor_state_t;

typedef union gp100_delay_processor_state {
    gp100_sweet_delay_t sweet;
    gp100_p_echo_t p_echo;
    gp100_m_echo_t m_echo;
    gp100_t_echo_t t_echo;
    gp100_echo_999_t echo_999;
    gp100_rev_echo_t rev_echo;
    gp100_slapback_t slapback;
    gp100_vin_rack_t vin_rack;
    gp100_sweep_echo_t sweep_echo;
    gp100_ping_pong_t ping_pong;
    gp100_m_echo2_t m_echo2;
    gp100_dual_echo_t dual_echo;
    gp100_psyche_delay_t psyche;
} gp100_delay_processor_state_t;

typedef struct gp100_effect_processor_storage {
    gp100_pre_fx_processor_state_t pre_fx;
    gp100_distortion_processor_state_t distortion;
    gp100_amplifier_processor_state_t amplifier;
    gp100_modulation_processor_state_t modulation;
    gp100_delay_processor_state_t delay;
    gp100_room_reverb_t reverb;
    gp100_noise_gate_t noise_reduction;
    gp100_equalizer_t equalizer;
    gp100_cabinet_memory_t cabinet;
} gp100_effect_processor_storage_t;

typedef struct gp100_effect_processor {
    gp100_pre_fx_processor_state_t *pre_fx;
    gp100_distortion_processor_state_t *distortion;
    gp100_amplifier_processor_state_t *amplifier;
    gp100_modulation_processor_state_t *modulation;
    gp100_delay_processor_state_t *delay;
    gp100_room_reverb_t *reverb;
    gp100_noise_gate_t *noise_reduction;
    gp100_equalizer_t *equalizer;
    gp100_cabinet_t *cabinet;
    gp100_cabinet_extras_t *cabinet_extras;
    uint16_t bound_families;
    bool preparing;                /* called from the main loop, not from the audio interrupt: which scratch memory it may use */
    gp100_effect_asset_read_fn asset_read;
    void *asset_context;
    const float *gate_detector;
    size_t gate_detector_frames;
    uint16_t tempo_period_ms;
    uint16_t recall_initialize_mask;
    uint16_t pre_fx_algorithm;
    uint16_t distortion_algorithm;
    uint16_t amplifier_algorithm;
    uint16_t modulation_algorithm;
    uint16_t delay_algorithm;
    uint16_t reverb_algorithm;
    uint16_t noise_reduction_algorithm;
    uint16_t equalizer_algorithm;
    uint16_t cabinet_algorithm;
    uint16_t cabinet_second;       /* the second cabinet's knob when it was loaded: 0 = none */
    bool modulation_loaded;
    bool pre_fx_loaded;
    bool distortion_loaded;
    bool amplifier_loaded;
    bool delay_loaded;
    bool reverb_loaded;
    bool noise_reduction_loaded;
    bool equalizer_loaded;
    bool cabinet_loaded;
    bool cabinet_reload_pending;   /* the loaded cabinet's record was rewritten: the next prepare reloads it */
    uint32_t processed_blocks;
    uint32_t bypassed_blocks;
    uint32_t unsupported_blocks;
    uint32_t processing_errors;
    /* Switching a slot on or off fades it (effect_transition.c). */
    gp100_effect_transition_t transition[GP100_EFFECT_FAMILY_COUNT];
} gp100_effect_processor_t;

typedef enum gp100_effect_processor_result {
    GP100_EFFECT_PROCESSOR_INVALID = -1,
    GP100_EFFECT_PROCESSOR_BYPASSED = 0,
    GP100_EFFECT_PROCESSOR_PROCESSED = 1,
    GP100_EFFECT_PROCESSOR_UNSUPPORTED = 2,
    GP100_EFFECT_PROCESSOR_ERROR = 3
} gp100_effect_processor_result_t;

void gp100_effect_processor_reset(
    gp100_effect_processor_t *processor);

/* effect_transition.c: runs a slot whose on/off switch is fading, and ends a fade when the slot is prepared. */
gp100_effect_processor_result_t gp100_effect_transition_process(
    gp100_effect_processor_t *processor,
    gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot,
    float *interleaved_stereo,
    size_t frame_count);
void gp100_effect_transition_prepared(
    gp100_effect_processor_t *processor,
    gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot);
/* Switches a slot off without a fade, from its next block on: for a block switched off to keep the chain
 * within its CPU limit, which must not go on costing what it costs when on. */
void gp100_effect_transition_cut(
    gp100_effect_processor_t *processor,
    gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot);
/* gp100_effect_transition_cut for every slot in `mask` (bit i: slots[i]), on the processor it runs on. */
void gp100_effect_transition_cut_slots(
    gp100_effect_processor_t *processors,
    size_t processor_count,
    const gp100_effect_slot_state_t *slots,
    size_t slot_count,
    uint32_t mask);
/* The slots of the families in `families` (bit f: family f) that are switched off but still run (fading
 * out, or restarting in their next block), which cost CPU like a block that is on: bit i for slots[i]. */
uint32_t gp100_effect_transition_leaving(
    const gp100_effect_processor_t *processors,
    size_t processor_count,
    const gp100_effect_slot_state_t *slots,
    size_t slot_count,
    uint32_t families);
/* The leaving slots if what runs, the slots on and the leaving ones, is charged (`cost`) more than
 * `budget`: they must stop at once. 0 when it fits. Call with the audio interrupt off. */
uint32_t gp100_effect_transition_over_budget(
    const gp100_effect_processor_t *processors,
    size_t processor_count,
    const gp100_effect_slot_state_t *slots,
    size_t slot_count,
    unsigned budget,
    unsigned (*cost)(const gp100_effect_slot_state_t *slots, size_t index));

/* Attach caller-owned state for one family. Each native block binds
 * independent state, even when several blocks use the same family. */
size_t gp100_effect_processor_state_size(gp100_effect_family_t family);
/* Same, for a given algorithm (at least the family's size; the NAM block binds a gp100_nam_t). */
size_t gp100_effect_processor_state_size_for(gp100_effect_family_t family, size_t algorithm_index);
bool gp100_effect_processor_bind(gp100_effect_processor_t *processor,
                                 gp100_effect_family_t family,
                                 void *state);
/* Puts what a cabinet needs beside its first impulse somewhere else than behind it. After the bind. */
void gp100_effect_processor_set_cabinet_extras(gp100_effect_processor_t *processor, gp100_cabinet_extras_t *extras);
bool gp100_effect_processor_prepare_slot(
    gp100_effect_processor_t *processor,
    gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot);

bool gp100_effect_processor_set_tempo_bpm(
    gp100_effect_processor_t *processor,
    uint16_t tempo_bpm);

/* Installs the bounded reader used for flash-backed cabinet and user-AMP
 * assets. Changing the reader invalidates any selected flash-backed effect. */
bool gp100_effect_processor_set_asset_reader(
    gp100_effect_processor_t *processor,
    gp100_effect_asset_read_fn read_asset,
    void *context);

/* Bind a caller-owned copy of the input before the ordered effects run.
 * Keep it valid while processing. A NULL buffer restores detection from
 * the block passed to the noise gate. */
void gp100_effect_processor_set_gate_detector(
    gp100_effect_processor_t *processor,
    const float *interleaved_stereo,
    size_t frame_count);

/* Reinitialize each loaded slot at its next processing block. Enabled CAB
 * and user AMP slots refresh their flash assets. */
void gp100_effect_processor_recall_preset(
    gp100_effect_processor_t *processor,
    const gp100_effect_runtime_t *effects);

/* Marks a rewritten cabinet for reloading, only when it is currently
 * selected (cabinet_reload_pending). Process calls keep playing the IR already
 * loaded: loading one takes about 0.3 M instructions, too long for the audio
 * interrupt. The next prepare (gp100_effect_processor_prepare or _prepare_slot,
 * run while the chain is stopped) reloads the record and starts with cleared
 * FIR history. */
bool gp100_effect_processor_invalidate_cabinet(
    gp100_effect_processor_t *processor,
    uint16_t cabinet_index);

/* Invalidates a rewritten user AMP only when it is currently selected. The
 * next process call reloads its descriptor and VTSI model from flash. */
bool gp100_effect_processor_invalidate_user_amp(
    gp100_effect_processor_t *processor,
    uint8_t user_index);

uint16_t gp100_effect_processor_supported_families(void);

/* Initialize loaded slots without rendering samples or advancing their state.
 * Call with exclusive access to the processor before starting audio. */
bool gp100_effect_processor_prepare(
    gp100_effect_processor_t *processor,
    const gp100_effect_runtime_t *effects);

gp100_effect_processor_result_t gp100_effect_processor_process(
    gp100_effect_processor_t *processor,
    gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot,
    float *interleaved_stereo,
    size_t frame_count);

/* Adapter for gp100_effect_chain_ops_t. Errors are retained in the
 * processor counters because the recovered chain callback has a void ABI. */
void gp100_effect_processor_chain_callback(
    void *context,
    gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot,
    float *interleaved_stereo,
    size_t frame_count);

gp100_effect_chain_ops_t gp100_effect_processor_chain_ops(
    gp100_effect_processor_t *processor);

#ifdef __cplusplus
}
#endif

#endif
