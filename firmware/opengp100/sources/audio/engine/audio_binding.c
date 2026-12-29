#include "audio/effects/builder/fx_slots.h"
#include "audio_binding.h"
#include "audio/engine/car_engine.h"

#include "app/feature_flags.h"
#include "audio/transport/audio_transport.h"
#include "board/board.h"
#include "board/peripherals.h"
#include "rhythm/rhythm_clock.h"
#include "protocol/usb/usb_device_adapter.h"

#include "audio/dsp/audio_biquad.h"
#include "audio_engine.h"
#include "effect_pool.h"
#include "audio/effects/dynamics/output_limiter.h"
#include "audio/dsp/audio_pcm.h"
#include "audio/effects/effect_processor.h"
#include "audio/effects/tone/global_equalizer.h"
#include "rhythm/rhythm_assets.h"
#include "storage/patch_chain.h"
#include "protocol/usb/usb_audio_capture.h"

#include "fsl_common.h"

#include <string.h>

#define GP100_FLEXSPI_MAPPED_BASE UINT32_C(0x60000000)
#define GP100_PCM24_SCALE 8388608.0f
#define GP100_DSP_PCM_SCALE 7612500.0f
#define GP100_POOL_SLICE ((size_t)32u * 1024u)   /* a tenth of a millisecond */
#define GP100_SILENT_PCM (INT32_C(1) << 11)       /* -72 dB of full scale */
#define GP100_QUIET_PCM (INT32_C(1) << 14)        /* -54 dB */

_Static_assert(GP100_AUDIO_BLOCK_FRAMES == GP100_LOOPER_FACTORY_BLOCK_FRAMES,
               "looper and DMA transport must use the same block size");
_Static_assert(GP100_AUDIO_SAMPLE_RATE_HZ == GP100_LIMITER_SAMPLE_RATE &&
               GP100_AUDIO_CHANNEL_COUNT == 2u,
               "output limiter expects the 44.1 kHz stereo DAC stream");

typedef struct gp100_audio_patch
{
    gp100_effect_chain_t chain;
    gp100_effect_runtime_t effects;
    uint16_t tempoBpm;
    uint8_t volumePedalPercent;
    gp100_volume_pedal_position_t volumePedalPosition;
} gp100_audio_patch_t;

static gp100_audio_engine_t s_engine;
static gp100_audio_mode_t s_monitorMode;
static gp100_audio_boundaries_t s_audioBoundaries;
static gp100_effect_chain_t s_chain;
static gp100_effect_runtime_t s_effects;
static gp100_audio_patch_t s_pendingPatch;
static gp100_audio_mode_t s_pendingMode;
static bool s_patchPending;
static bool s_presetRecallPending;
static bool s_cabinetReloadPending;   /* a rewritten cabinet waits for GP100_AudioBindingService */
/* The state of the chain's first cabinet, in DTCM (.bss). A cabinet reads nearly all of it in every block: from SDRAM
 * that takes three to four times as long whenever the other blocks have used the data cache. */
static gp100_cabinet_t s_firstCabinet __attribute__((aligned(GP100_PATCH_DSP_ALIGNMENT)));
/* Its second impulse and its room: too much for the DTCM. */
static gp100_cabinet_extras_t s_firstCabinetExtras __attribute__((section(".ocram_cached"), aligned(32)));
static volatile bool s_chainPreparing;   /* stopped for a patch or a cabinet that is being prepared */
static gp100_effect_chain_ops_t s_effectOps;
static gp100_global_equalizer_t s_globalEqualizer;
static gp100_audio_mix_fade_t s_mixFade;
static uint8_t s_computerInputFade;  /* frames of GP100_AUDIO_MIX_FADE_FRAMES from the guitar to the computer's sound */
static gp100_audio_master_level_t s_masterLevel;
static volatile char s_markerTouch;
static gp100_audio_master_fine_t s_masterFine;
static gp100_audio_balance_t s_balance;
static bool s_masterFineEnabled;     /* feature flag, read once at start-up (the flag block lives in flash) */
static gp100_output_source_t s_outputLeft;
static gp100_output_source_t s_outputRight;
static gp100_output_limiter_t s_outputLimiter;
static gp100_output_limiter_config_t s_outputLimiterConfig;
static gp100_audio_input_level_t s_inputLevel;
static gp100_audio_volume_pedal_t s_volumePedalLevel;
static gp100_volume_pedal_position_t s_volumePedalPosition;
static gp100_rhythm_assets_t s_rhythmAssets;
static gp100_rhythm_player_t s_rhythmPlayer;
static gp100_rhythm_state_t s_rhythmState;
static gp100_rhythm_settings_t s_rhythmSettings;
static gp100_rhythm_hooks_t s_rhythmHooks;
static int32_t s_rhythmMono[GP100_RHYTHM_BLOCK_SAMPLES];
static gp100_looper_engine_t *s_looper;
/* Drum menu options (written in Sync, read by the audio callback) and their callback state. */
static bool s_drumBpmFromPatch;
static bool s_looperDrumsIn;         /* DRUM in the Looper: the drums play with the loop */
static bool s_drumCountIn;
static uint16_t s_patchTempoBpm = 120u;
static uint16_t s_drumLockedTempo;   /* tempo kept while a loop exists (BPM from patch) */
static bool s_drumUiEnabled;         /* drums on as the UI last asked */
static bool s_drumWaitLoop;          /* started: waiting for the loop's beat 1 */
static bool s_looperCountIn;         /* the count-in for a recording is playing */
static bool s_looperWrapped;         /* the loop passed its end in this block */
static bool s_looperStartNow;        /* no count-in: the take starts with the drums' first block */
static bool s_drumRestart;           /* stop the running drums for one block so they start from the top */
static bool s_drumMuted;             /* drums taken out during a synced first take: silent, still counting */
static bool s_drumHushed;            /* and faded out until the sounds that still ring are over */
static int32_t s_looperInputPcm[GP100_AUDIO_BLOCK_SAMPLES];
static int32_t s_looperWetPcm[GP100_AUDIO_BLOCK_SAMPLES];
GP100_SDRAM_BSS_SECTION_ALIGN(
    static gp100_effect_processor_t s_banks[2][GP100_PATCH_MAX_BLOCKS], 32);
/* The bank that plays. The other one takes the next patch while this one goes on playing (GP100_AudioBindingStage). */
static gp100_effect_processor_t *s_effectProcessors = s_banks[0];
extern uint8_t __effect_state_start__[];
extern uint8_t __effect_state_end__[];
static gp100_effect_pool_t s_effectPool;
static bool s_stageWanted;            /* the pending patch is to be built beside the playing one */
static bool s_stageRefused;           /* it does not fit beside the old one: prepared in the silence */
static bool s_staged;                 /* and is: the chain fades out, then the banks change places */
/* Blocks since the outputs were last above -72 and above -54 dB of full scale. */
static volatile uint32_t s_silentBlocks;
static volatile uint32_t s_quietBlocks;
static gp100_tuner_pitch_t *volatile s_tunerPitch;    /* the open tuner's; NULL: closed */
static bool s_effectLayoutDirty;
static uint32_t s_fxSlotsSeen;   /* user effect slots changed: state sizes may differ, so rebind everything */
static bool s_gateActive;
static volatile uint32_t s_computerInputBlocks;      /* for so many blocks the computer plays instead of the guitar */
/* Gates switched off that still fade out (bit = slot): their detector is fed until the fade has ended. */
static uint32_t s_gateLeaving;
static uint16_t s_effectTempoBpm;

static bool GP100_AudioBindingReadAsset(void *context, uint32_t flashOffset,
                                       uint8_t *destination, size_t size);
static void GP100_AudioBindingProcessEffect(
    void *context, gp100_effect_family_t family,
    const gp100_effect_slot_state_t *slot, float *audio, size_t frames)
{
    (void)context;
    (void)gp100_effect_processor_process(&s_effectProcessors[slot->instance_id],
                                         family, slot, audio, frames);
}
static float s_interleaved[GP100_AUDIO_BLOCK_SAMPLES];
static float s_gateDetector[GP100_AUDIO_BLOCK_SAMPLES];
static float s_channelScratch[GP100_AUDIO_BLOCK_FRAMES];
static int32_t s_usbPlaybackPcm[GP100_AUDIO_BLOCK_SAMPLES];
static int32_t s_usbDryPcm[GP100_AUDIO_BLOCK_SAMPLES];
static int32_t s_usbEffectPcm[GP100_AUDIO_BLOCK_SAMPLES];
static int32_t s_usbCapturePcm[GP100_AUDIO_BLOCK_SAMPLES];
static gp100_usb_record_source_t s_usbRecordLeft;
static gp100_usb_record_source_t s_usbRecordRight;
static volatile gp100_audio_binding_status_t s_status;

static bool GP100_AudioBindingModelsChanged(
    const gp100_effect_runtime_t *from, const gp100_effect_runtime_t *to)
{
    for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
    {
        const gp100_effect_slot_state_t *next = &to->slots[i];
        const gp100_effect_slot_state_t *current = &from->slots[i];
        if (next->algorithm_loaded != current->algorithm_loaded ||
            (next->algorithm_loaded &&
             (next->family != current->family ||
              next->algorithm_index != current->algorithm_index ||
              (next->family == GP100_EFFECT_CABINET &&
               gp100_patch_second_cabinet(next) != gp100_patch_second_cabinet(current)))))
        {
            return true;
        }
    }
    return false;
}

static void GP100_AudioBindingPublishPatch(
    const gp100_audio_patch_t *patch, bool presetRecalled)
{
    s_effectLayoutDirty |= presetRecalled ||
        GP100_AudioBindingModelsChanged(&s_effects, &patch->effects);
    s_chain = patch->chain;
    s_effects = patch->effects;
    s_effectTempoBpm = patch->tempoBpm;
    s_gateActive = false;
    s_gateLeaving = gp100_effect_transition_leaving(s_effectProcessors, GP100_PATCH_MAX_BLOCKS,
                                                    s_effects.slots, GP100_PATCH_MAX_BLOCKS,
                                                    1u << GP100_EFFECT_NOISE_REDUCTION);
    for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
    {
        const gp100_effect_slot_state_t *slot = &s_effects.slots[i];
        s_gateActive |= slot->enabled && slot->family == GP100_EFFECT_NOISE_REDUCTION &&
                        gp100_effect_available(slot->family, slot->algorithm_index);
        if (!s_effectLayoutDirty && slot->algorithm_loaded)
        {
            (void)gp100_effect_processor_set_tempo_bpm(
                &s_effectProcessors[i], s_effectTempoBpm);
        }
    }
    (void)gp100_looper_set_tempo(s_looper, GP100_AUDIO_SAMPLE_RATE_HZ, patch->tempoBpm);
    s_volumePedalLevel.target_percent = patch->volumePedalPercent;
    s_volumePedalPosition = patch->volumePedalPosition;
}

/* The chain is silent: prepares it in the bank that plays. For the start, a rewritten cabinet, and a patch that
 * GP100_AudioBindingStage could not build beside the old one. */
static bool GP100_AudioBindingPrepareEffects(void)
{
    if (s_effectOps.process_effect != GP100_AudioBindingProcessEffect)
    {
        return true;
    }
    size_t used = 0;
    if (gp100_fx_slots_generation() != s_fxSlotsSeen)
    {
        s_fxSlotsSeen = gp100_fx_slots_generation();
        s_effectLayoutDirty = true;
    }
    const bool rebuild = s_effectLayoutDirty;
    const size_t fastCabinet = gp100_patch_fast_cabinet(s_effects.slots);
    for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
    {
        const gp100_effect_slot_state_t *slot = &s_effects.slots[i];
        gp100_effect_processor_t *processor = &s_effectProcessors[i];
        if (rebuild)
        {
            gp100_effect_processor_reset(processor);
            if (i == 0u)
            {
                gp100_nam_chain_reset();
                GP100_AudioTransportResetPeak();
                gp100_nam_reset_peak();
            }
        }
        if (!slot->algorithm_loaded ||
            !gp100_effect_available(slot->family, slot->algorithm_index))
        {
            continue;
        }
        if (rebuild)
        {
            if (i == fastCabinet)
            {
                if (!gp100_effect_processor_bind(processor, slot->family, &s_firstCabinet))
                {
                    return false;
                }
                memset(&s_firstCabinet, 0, sizeof(s_firstCabinet));
                gp100_effect_processor_set_cabinet_extras(processor, &s_firstCabinetExtras);
                memset(&s_firstCabinetExtras, 0, sizeof(s_firstCabinetExtras));
            }
            else
            {
                const size_t bytes = gp100_patch_state_bytes(slot->family, slot->algorithm_index);
                if (bytes == 0u || bytes > GP100_PATCH_DSP_BYTES - used ||
                    !gp100_effect_processor_bind(
                        processor, slot->family, __effect_state_start__ + used))
                {
                    return false;
                }
                memset(__effect_state_start__ + used, 0, bytes);
                used += bytes;
            }
            if (!gp100_effect_processor_set_asset_reader(
                    processor, GP100_AudioBindingReadAsset, NULL))
            {
                return false;
            }
            gp100_effect_processor_set_gate_detector(
                processor, s_gateDetector, GP100_AUDIO_BLOCK_FRAMES);
        }
        if (!gp100_effect_processor_set_tempo_bpm(processor, s_effectTempoBpm) ||
            !gp100_effect_processor_prepare_slot(processor, slot->family, slot))
        {
            return false;
        }
    }
    if (rebuild)
    {
        gp100_effect_pool_rebuilt(&s_effectPool, used);
    }
    s_effectLayoutDirty = false;
    return true;
}

/* The first cabinet and NAM have one fast memory each, which the playing chain may be using: they wait for the switch. */
static bool GP100_AudioBindingWaitsForSwitch(const gp100_effect_slot_state_t *slots, size_t i, size_t fastCabinet)
{
    return i == fastCabinet ||
           (slots[i].family == GP100_EFFECT_PRE_FX && slots[i].algorithm_index == GP100_PRE_FX_NAM);
}

/* In the main loop, while the old chain plays: builds the pending patch in the other bank and at the free end of the pool.
 * False: it does not fit beside the old one, or user effects have changed. Then GP100_AudioBindingPrepareEffects does it all
 * in the silence. */
static bool GP100_AudioBindingStage(void)
{
    const gp100_effect_slot_state_t *slots = s_pendingPatch.effects.slots;
    const size_t fastCabinet = gp100_patch_fast_cabinet(slots);
    gp100_effect_processor_t *bank = s_effectProcessors == s_banks[0] ? s_banks[1] : s_banks[0];
    size_t need = 0u;

    if (s_effectOps.process_effect != GP100_AudioBindingProcessEffect ||
        gp100_fx_slots_generation() != s_fxSlotsSeen)
    {
        return false;
    }
    for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
    {
        if (i != fastCabinet && slots[i].algorithm_loaded &&
            gp100_effect_available(slots[i].family, slots[i].algorithm_index))
        {
            need += gp100_patch_state_bytes(slots[i].family, slots[i].algorithm_index);
        }
    }
    uint8_t *at = gp100_effect_pool_stage(&s_effectPool, need);
    if (at == NULL)
    {
        return false;
    }
    for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
    {
        const gp100_effect_slot_state_t *slot = &slots[i];

        gp100_effect_processor_reset(&bank[i]);
        if (i == fastCabinet || !slot->algorithm_loaded ||
            !gp100_effect_available(slot->family, slot->algorithm_index))
        {
            continue;
        }
        const size_t bytes = gp100_patch_state_bytes(slot->family, slot->algorithm_index);
        if (bytes == 0u || !gp100_effect_processor_bind(&bank[i], slot->family, at) ||
            !gp100_effect_processor_set_asset_reader(&bank[i], GP100_AudioBindingReadAsset, NULL))
        {
            return false;
        }
        at += bytes;
        gp100_effect_processor_set_gate_detector(&bank[i], s_gateDetector, GP100_AUDIO_BLOCK_FRAMES);
        if (!GP100_AudioBindingWaitsForSwitch(slots, i, fastCabinet) &&
            (!gp100_effect_processor_set_tempo_bpm(&bank[i], s_pendingPatch.tempoBpm) ||
             !gp100_effect_processor_prepare_slot(&bank[i], slot->family, slot)))
        {
            return false;
        }
    }
    return true;
}

/* The chain is silent and the banks have changed places: what had to wait for the fast memories. */
static bool GP100_AudioBindingFinishStaged(void)
{
    const size_t fastCabinet = gp100_patch_fast_cabinet(s_effects.slots);

    gp100_nam_chain_reset();
    GP100_AudioTransportResetPeak();
    gp100_nam_reset_peak();
    for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
    {
        const gp100_effect_slot_state_t *slot = &s_effects.slots[i];
        gp100_effect_processor_t *processor = &s_effectProcessors[i];

        if (!slot->algorithm_loaded || !gp100_effect_available(slot->family, slot->algorithm_index))
        {
            continue;
        }
        if (i == fastCabinet)
        {
            if (!gp100_effect_processor_bind(processor, slot->family, &s_firstCabinet) ||
                !gp100_effect_processor_set_asset_reader(processor, GP100_AudioBindingReadAsset, NULL))
            {
                return false;
            }
            memset(&s_firstCabinet, 0, sizeof(s_firstCabinet));
            gp100_effect_processor_set_cabinet_extras(processor, &s_firstCabinetExtras);
            memset(&s_firstCabinetExtras, 0, sizeof(s_firstCabinetExtras));
        }
        /* The tempo may have been tapped since. */
        if (!gp100_effect_processor_set_tempo_bpm(processor, s_effectTempoBpm) ||
            (GP100_AudioBindingWaitsForSwitch(s_effects.slots, i, fastCabinet) &&
             !gp100_effect_processor_prepare_slot(processor, slot->family, slot)))
        {
            return false;
        }
    }
    return true;
}

/* An asset the staged chain may have read was rewritten: build it again. */
static void GP100_AudioBindingDropStaged(void)
{
    if (s_patchPending && s_staged)
    {
        s_staged = false;
        s_stageWanted = true;
    }
}

/* An empty looper that is idle with nothing pending (no clear, transition, fade or drum clock, levels at their
 * targets) passes its input through: gp100_looper_process_factory_block runs 64 frames that do nothing, and the
 * wet block is zero. Once a block has left the wet buffer zero in that state, skip the conversion, the copy, the
 * looper and the subtraction; the buffer stays zero. The test is wider than the looper needs. */
static bool s_looperWetZero;

static bool GP100_AudioBindingLooperQuiet(const gp100_looper_engine_t *looper)
{
    return looper->state == GP100_LOOPER_IDLE && looper->recorded_samples == 0u &&
           looper->playback_position == 0u && looper->drum_bpm == 0u && !looper->synced_loop &&
           !looper->waiting_for_grid && !looper->count_in_wait && !looper->dub_at_end &&
           !looper->stop_at_end && !looper->fade_out_active && looper->clear_blocks == 0u &&
           looper->recording_preroll_blocks == 0u && looper->recording_exit_blocks == 0u &&
           looper->playback_entry_blocks == 0u && looper->wrap_transition_blocks == 0u &&
           looper->playback_mode_switch_blocks == 0u && looper->seam_frames_remaining == 0u &&
           looper->record_level == looper->record_level_target &&
           looper->playback_level == looper->playback_level_target &&
           looper->last_callback_was_factory_block;
}

static bool GP100_AudioBindingProcessLooper(const float *interleavedStereo)
{
    gp100_looper_process_result_t result;
    size_t sample;

    if (s_looperWetZero && GP100_AudioBindingLooperQuiet(s_looper))
    {
        ++s_status.looper_blocks;
        s_looperWrapped = false;
        return true;
    }
    s_looperWetZero = false;
    if (!gp100_audio_float_to_pcm24(
            interleavedStereo, s_looperInputPcm, GP100_AUDIO_BLOCK_SAMPLES, NULL))
    {
        return false;
    }
    memcpy(s_looperWetPcm, s_looperInputPcm, sizeof(s_looperWetPcm));
    if (!gp100_looper_process_factory_block(
            s_looper, s_looperWetPcm, &result))
    {
        return false;
    }
    /* The Looper API adds wet to its input. The board needs wet separately
     * for the effect input, USB capture, and the monitor mix. */
    for (sample = 0u; sample < GP100_AUDIO_BLOCK_SAMPLES; ++sample)
    {
        s_looperWetPcm[sample] -= s_looperInputPcm[sample];
    }
    ++s_status.looper_blocks;
    if (GP100_AudioBindingLooperQuiet(s_looper))
    {
        bool zero = true;

        for (sample = 0u; zero && sample < GP100_AUDIO_BLOCK_SAMPLES; ++sample)
        {
            zero = s_looperWetPcm[sample] == 0;
        }
        s_looperWetZero = zero;
    }
    s_looperWrapped = result.loop_wrapped;
    if (result.loop_wrapped)
    {
        ++s_status.looper_wraps;
    }
    if (result.capacity_reached)
    {
        ++s_status.looper_capacity_stops;
    }
    return true;
}

static const uint8_t *GP100_AudioBindingAssetPointer(
    uint32_t flashOffset,
    size_t size)
{
    if (flashOffset > BOARD_FLASH_SIZE ||
        size > BOARD_FLASH_SIZE - flashOffset)
    {
        return NULL;
    }
    return (const uint8_t *)(uintptr_t)(
        GP100_FLEXSPI_MAPPED_BASE + flashOffset);
}

static bool GP100_AudioBindingReadAsset(
    void *context,
    uint32_t flashOffset,
    uint8_t *destination,
    size_t size)
{
    const uint8_t *source;

    (void)context;
    if (destination == NULL)
    {
        return false;
    }
    source = GP100_AudioBindingAssetPointer(flashOffset, size);
    if (source == NULL)
    {
        return false;
    }
    memcpy(destination, source, size);
    return true;
}

/* Drum menu behaviour, once per block before the drums run: tempo from the
 * patch (kept while a loop exists), starting on the loop's beat 1, and the
 * count-ins (before the pattern, or before a Looper recording with the drums off). */
static void GP100_AudioBindingDrumControl(gp100_rhythm_settings_t *rhythm)
{
    const bool uiEnabled = rhythm->enabled;
    const bool loopExists = s_looper != NULL &&
        (s_looper->recorded_samples != 0u || s_looper->state == GP100_LOOPER_RECORDING);
    const bool loopPlaying = s_looper != NULL && s_looper->recorded_samples != 0u &&
        (s_looper->state == GP100_LOOPER_PLAYING || s_looper->state == GP100_LOOPER_OVERDUBBING);

    if (s_drumBpmFromPatch)
    {
        if (!loopExists || s_drumLockedTempo == 0u)
        {
            s_drumLockedTempo = s_patchTempoBpm;
        }
        rhythm->tempo_bpm = s_drumLockedTempo;
    }
    else
    {
        s_drumLockedTempo = 0u;
    }

    if (s_looperCountIn && uiEnabled != s_drumUiEnabled)
    {
        gp100_rhythm_player_request_count_in(&s_rhythmPlayer, uiEnabled
            ? GP100_RHYTHM_COUNT_IN_THEN_PATTERN : GP100_RHYTHM_COUNT_IN_ONLY);
    }
    else if (uiEnabled && !s_drumUiEnabled)
    {
        if (loopPlaying)
        {
            /* The drums join the loop at its start; right after PLAY that is now. */
            const size_t channels = s_looper->position == GP100_LOOPER_PRE_EFFECTS ? 1u : 2u;
            if (s_looper->playback_position > (GP100_AUDIO_SAMPLE_RATE_HZ / 10u) * channels)
            {
                s_drumWaitLoop = true;
            }
        }
        else if (s_drumCountIn && (s_looper == NULL || !s_looper->count_in_wait))
        {
            gp100_rhythm_player_request_count_in(&s_rhythmPlayer, GP100_RHYTHM_COUNT_IN_THEN_PATTERN);
        }
    }
    s_drumUiEnabled = uiEnabled;
    if (!uiEnabled)
    {
        s_drumWaitLoop = false;
    }
    if (s_drumWaitLoop)
    {
        if (s_looperWrapped || !loopPlaying)
        {
            s_drumWaitLoop = false;
        }
        else
        {
            rhythm->enabled = false;
        }
    }

    if (s_looper != NULL && s_looper->count_in_wait)
    {
        if (!s_looperCountIn && !s_looperStartNow)
        {
            /* A new take (Boss style): the drums start from the top with it. Running drums
             * stop for one block first; the count-in, if on, plays before them. */
            s_drumRestart = s_rhythmPlayer.enabled && !s_rhythmPlayer.pattern_is_count_in;
            s_rhythmPlayer.count_in_done = false;  /* a stale flag from an earlier count-in */
            if (s_drumCountIn)
            {
                gp100_rhythm_player_request_count_in(&s_rhythmPlayer, s_looperDrumsIn
                    ? GP100_RHYTHM_COUNT_IN_THEN_PATTERN : GP100_RHYTHM_COUNT_IN_ONLY);
                s_looperCountIn = true;
            }
            else if (s_looperDrumsIn)
            {
                s_looperStartNow = true;
            }
            else
            {
                gp100_looper_count_in_done(s_looper, false);
            }
        }
        if (s_looperCountIn || s_looperStartNow)
        {
            rhythm->enabled = !s_drumRestart;
        }
        s_drumRestart = false;
    }
    else
    {
        s_looperCountIn = false;                   /* done, or cancelled with a footswitch */
        s_looperStartNow = false;
    }

    /* Drums taken out during a synced first take: keep their clock running, silently, so the
     * take still ends on the grid. */
    s_drumMuted = !rhythm->enabled && s_looper != NULL && s_rhythmPlayer.enabled &&
                  s_looper->state == GP100_LOOPER_RECORDING && s_looper->synced_loop &&
                  !s_looper->count_in_wait;
    if (s_drumMuted)
    {
        rhythm->enabled = true;
    }
}

/* The drums mix 16 voices into 64 samples, clear or advance 16 voice blocks and scale the result in every block,
 * also while they are off. A render that starts with the player stopped, nothing queued and no voice playing clears
 * every voice block; if the player is still stopped after it, the renders that follow mix and clear zeros only,
 * until the sequencer starts the player (it queues voices only while it runs). In those blocks skip the render, step
 * the gain as its 64 samples would and mix no drums. The output is the same: the chain keeps x where it got x + 0.0f,
 * which differs only for -0.0f, and the USB playback add that follows makes that +0.0f either way. */
static bool s_rhythmVoicesSilent;
static bool s_rhythmBlockSilent;

/* Out of line: it is used three times and ITCM is nearly full. */
__attribute__((noinline)) static bool GP100_AudioBindingRhythmIdle(void)
{
    if (s_rhythmPlayer.enabled || s_rhythmPlayer.trigger_count != 0u)
    {
        return false;
    }
    for (size_t voice = 0u; voice < GP100_RHYTHM_MAX_VOICES; ++voice)
    {
        if (s_rhythmPlayer.voices[voice].blocks_remaining != 0u)
        {
            return false;
        }
    }
    return true;
}

static bool GP100_AudioBindingRhythmSequencerDone(
    void *context, uint16_t patternIndex, bool enabled, uint16_t tempoBpm)
{
    (void)context;
    (void)patternIndex;
    (void)enabled;
    (void)tempoBpm;
    return true;
}

static bool GP100_AudioBindingRhythmBlock(const gp100_rhythm_settings_t *rhythm)
{
    s_rhythmBlockSilent = false;
    if (s_rhythmVoicesSilent)
    {
        if (!gp100_rhythm_player_update(&s_rhythmPlayer, rhythm->pattern_index,
                                        rhythm->enabled, rhythm->tempo_bpm))
        {
            return false;
        }
        if (GP100_AudioBindingRhythmIdle())
        {
            int32_t step = (int32_t)rhythm->target_gain_q8 - s_rhythmState.current_gain_q8;

            if (step > (int32_t)GP100_RHYTHM_BLOCK_SAMPLES)
            {
                step = (int32_t)GP100_RHYTHM_BLOCK_SAMPLES;
            }
            else if (step < -(int32_t)GP100_RHYTHM_BLOCK_SAMPLES)
            {
                step = -(int32_t)GP100_RHYTHM_BLOCK_SAMPLES;
            }
            s_rhythmState.current_gain_q8 += step;
            s_rhythmBlockSilent = true;
            return true;
        }
        /* Started again: the sequencer has run for this block, render and scale. */
        s_rhythmVoicesSilent = false;
        const gp100_rhythm_hooks_t renderOnly = {
            GP100_AudioBindingRhythmSequencerDone, s_rhythmHooks.render_voices, s_rhythmHooks.context};
        return gp100_rhythm_process_block(&s_rhythmState, rhythm, &renderOnly,
                                          s_rhythmMono, GP100_RHYTHM_BLOCK_SAMPLES);
    }
    const bool idleBefore = GP100_AudioBindingRhythmIdle();
    const bool ready = gp100_rhythm_process_block(&s_rhythmState, rhythm, &s_rhythmHooks,
                                                  s_rhythmMono, GP100_RHYTHM_BLOCK_SAMPLES);
    s_rhythmVoicesSilent = ready && idleBefore && GP100_AudioBindingRhythmIdle();
    return ready;
}

static void GP100_AudioBindingAddPcm(
    float *interleavedStereo,
    const int32_t *source)
{
    size_t sample;

    for (sample = 0u; sample < GP100_AUDIO_BLOCK_SAMPLES; ++sample)
    {
        interleavedStereo[sample] +=
            (float)source[sample] / GP100_PCM24_SCALE;
    }
}

static void GP100_AudioBindingMixOutputs(
    float *interleavedStereo,
    const int32_t *loopStereo,
    size_t frameCount,
    float loopGain,
    float gain)
{
    gp100_rhythm_settings_t rhythm = s_rhythmSettings;
    GP100_AudioBindingDrumControl(&rhythm);
    s_drumHushed = s_drumMuted || (s_drumHushed && !rhythm.enabled && !s_rhythmVoicesSilent);
    if (s_drumHushed)
    {
        rhythm.target_gain_q8 = 0;
    }
    s_looperWrapped = false;
    const bool rhythmReady = frameCount == GP100_RHYTHM_BLOCK_SAMPLES &&
        GP100_AudioBindingRhythmBlock(&rhythm);
    if (s_looperCountIn && s_rhythmPlayer.count_in_done)
    {
        /* The count-in ended on this beat: record from the next block, with no pre-roll. */
        s_looperCountIn = false;
        gp100_looper_count_in_done(s_looper, s_rhythmPlayer.count_in_then_pattern);
    }
    else if (s_looperStartNow && rhythmReady && s_rhythmPlayer.enabled &&
             !s_rhythmPlayer.pattern_is_count_in)
    {
        /* The pattern started from the top in this block: record from the next one. */
        s_looperStartNow = false;
        gp100_looper_count_in_done(s_looper, true);
    }
    if (s_looper != NULL)
    {
        const bool playing = rhythmReady && s_rhythmPlayer.enabled && !s_rhythmPlayer.pattern_is_count_in;
        s_looper->drum_pattern_ticks = playing ? s_rhythmPlayer.pattern_ticks : 0u;
        s_looper->drum_pattern_position = s_rhythmPlayer.pattern_position;
        s_looper->drum_tempo = rhythm.tempo_bpm;
        s_looper->count_in_beat = s_rhythmPlayer.count_in_beat;
        s_looper->count_in_beats = s_rhythmPlayer.count_in_beats;
        s_looper->drum_waiting = s_drumWaitLoop;
    }
    if (s_looper != NULL) {
        gp100_looper_drum_clock(s_looper,
            rhythmReady && s_rhythmPlayer.enabled && !s_rhythmPlayer.pattern_is_count_in
                ? s_rhythmPlayer.tempo_bpm : 0u,
            s_rhythmPlayer.quarter_tick, GP100_RHYTHM_TICKS_PER_QUARTER);
    }
    if (!rhythmReady)
    {
        ++s_status.rhythm_errors;
    }
    else
    {
        ++s_status.rhythm_blocks;
        s_status.rhythm_dropped_triggers =
            gp100_rhythm_player_dropped_triggers(&s_rhythmPlayer);
    }
    const int32_t *drums = rhythmReady && !s_rhythmBlockSilent ? s_rhythmMono : NULL;
    const float gains[GP100_AUDIO_MIX_BUS_COUNT] = {
        [GP100_AUDIO_MIX_LOOP] = loopGain,
        [GP100_AUDIO_MIX_CHAIN_LEFT] = s_outputLeft != GP100_OUTPUT_DRUMS ? 1.0f : 0.0f,
        [GP100_AUDIO_MIX_CHAIN_RIGHT] = s_outputRight != GP100_OUTPUT_DRUMS ? 1.0f : 0.0f,
        [GP100_AUDIO_MIX_DRUMS_LEFT] = s_outputLeft != GP100_OUTPUT_CHAIN ? gain : 0.0f,
        [GP100_AUDIO_MIX_DRUMS_RIGHT] = s_outputRight != GP100_OUTPUT_CHAIN ? gain : 0.0f
    };
    if (gp100_audio_mix_fade_set(&s_mixFade, gains))
    {
        gp100_audio_mix_fade_process(&s_mixFade, interleavedStereo, loopStereo, drums, frameCount,
                                     1.0f / GP100_PCM24_SCALE);
        return;
    }
    if (loopGain != 0.0f && loopStereo != NULL)
    {
        GP100_AudioBindingAddPcm(interleavedStereo, loopStereo);
    }
    gp100_audio_mix_output(interleavedStereo, gain != 0.0f ? drums : NULL, frameCount, gain / GP100_PCM24_SCALE,
                           s_outputLeft, s_outputRight);
}

static bool GP100_AudioBindingWriteUsbCapture(bool looperWetReady, bool captureStreaming)
{
    size_t sample;

    if (!captureStreaming)
    {
        /* Nobody reads these samples: keep only the record gain moving. */
        return GP100_USB_CaptureIdle(GP100_AUDIO_BLOCK_FRAMES);
    }
    if (!gp100_audio_float_to_pcm24(
            s_interleaved, s_usbEffectPcm, GP100_AUDIO_BLOCK_SAMPLES, NULL))
    {
        return false;
    }
    if (looperWetReady && !s_looperWetZero)
    {
        for (sample = 0u; sample < GP100_AUDIO_BLOCK_SAMPLES; ++sample)
        {
            s_usbEffectPcm[sample] += s_looperWetPcm[sample];
        }
    }
    return gp100_usb_capture_select_sources(
               s_usbDryPcm, s_usbEffectPcm, s_usbCapturePcm,
               GP100_AUDIO_BLOCK_FRAMES, s_usbRecordLeft, s_usbRecordRight) &&
           GP100_USB_CaptureWrite(s_usbCapturePcm, GP100_AUDIO_BLOCK_FRAMES);
}

static bool GP100_AudioBindingCabinetBypass(
    const gp100_settings_record_t *settings,
    gp100_cabinet_bypass_t *bypass)
{
    int16_t left;
    int16_t right;
    uint32_t value = 0u;

    if (settings == NULL || bypass == NULL ||
        !gp100_settings_get_i16(
            settings, GP100_SETTINGS_NO_CAB_LEFT, &left) ||
        !gp100_settings_get_i16(
            settings, GP100_SETTINGS_NO_CAB_RIGHT, &right))
    {
        return false;
    }
    if (left != 0)
    {
        value |= GP100_CABINET_BYPASS_LEFT;
    }
    if (right != 0)
    {
        value |= GP100_CABINET_BYPASS_RIGHT;
    }
    *bypass = (gp100_cabinet_bypass_t)value;
    return true;
}

void GP100_AudioBindingSetTuner(gp100_tuner_pitch_t *pitch)
{
    s_tunerPitch = pitch;
}

void GP100_AudioBindingSetComputerInput(bool on)
{
    s_computerInputBlocks = on
        ? GP100_COMPUTER_INPUT_SECONDS * GP100_AUDIO_SAMPLE_RATE_HZ / GP100_AUDIO_BLOCK_FRAMES : 0u;
}

static bool GP100_AudioBindingDesiredMode(
    const gp100_firmware_runtime_t *runtime,
    gp100_audio_mode_t *mode)
{
    gp100_tuner_audio_source_t source;

    if (runtime == NULL || mode == NULL)
    {
        return false;
    }
    if (runtime->ui.mode != GP100_UI_MODE_TUNER)
    {
        *mode = runtime->ui.hardware_test.effect_enabled
                    ? GP100_AUDIO_MODE_EFFECTS
                    : GP100_AUDIO_MODE_BYPASS;
        return true;
    }
    if ((uint32_t)runtime->ui.tuner.output_mode >
        (uint32_t)GP100_TUNER_OUTPUT_BYPASS)
    {
        return false;
    }
    source = gp100_tuner_audio_source(
        runtime->ui.tuner.output_mode);
    *mode = source == GP100_TUNER_AUDIO_DRY
                ? GP100_AUDIO_MODE_BYPASS
                : source == GP100_TUNER_AUDIO_EFFECTS
                      ? GP100_AUDIO_MODE_EFFECTS
                      : GP100_AUDIO_MODE_STOPPED;
    return true;
}

static void GP100_AudioBindingProcess(
    const int32_t input[GP100_AUDIO_BLOCK_SAMPLES],
    int32_t output[GP100_AUDIO_BLOCK_SAMPLES],
    uint32_t sequence,
    void *userData)
{
    gp100_audio_block_result_t result;
    bool masterApplied;
    bool looperWetReady = false;
    const bool preLooper = s_looper != NULL &&
        gp100_looper_sounding_position(s_looper) == GP100_LOOPER_PRE_EFFECTS;
    const bool monitorEffects = s_monitorMode == GP100_AUDIO_MODE_EFFECTS;
    const bool monitorMuted = s_monitorMode == GP100_AUDIO_MODE_STOPPED;
    const bool effectsActive = gp100_audio_engine_runs_effects(&s_engine);
    size_t clipped = 0u;
    size_t frame;
    /* The dry guitar goes to the computer as soon as it is there, not when the effects are done. */
    const bool captureDryOnly = s_usbRecordLeft == GP100_USB_RECORD_SOURCE_DRY &&
        s_usbRecordRight == GP100_USB_RECORD_SOURCE_DRY;
    bool usbDryReady;
    bool captureStreaming;
    bool captureWritten;

    (void)userData;
    GP100_USB_AudioBlockStart(captureDryOnly);
    if (!gp100_audio_pcm24_to_float(
            input, s_interleaved, GP100_AUDIO_BLOCK_SAMPLES))
    {
        memset(output, 0, sizeof(int32_t) * GP100_AUDIO_BLOCK_SAMPLES);
        ++s_status.input_level_errors;
        ++s_status.processing_errors;
        return;
    }
    /* The factory conditions the guitar's left ADC channel as dual mono. */
    for (frame = 0u; frame < GP100_AUDIO_BLOCK_FRAMES; ++frame)
    {
        const float guitar = s_interleaved[2u * frame] * GP100_EFFECT_DSP_FULL_SCALE;
        s_interleaved[2u * frame] = guitar;
        s_interleaved[2u * frame + 1u] = guitar;
    }
    if (!gp100_audio_boundaries_process_pre_dual_mono(
            &s_audioBoundaries, s_interleaved, GP100_AUDIO_BLOCK_FRAMES))
    {
        memset(output, 0, sizeof(int32_t) * GP100_AUDIO_BLOCK_SAMPLES);
        ++s_status.boundary_filter_errors;
        ++s_status.processing_errors;
        return;
    }
    /* Input to the stable ADC biquad is PCM24-bounded. Its output fits in
     * int32_t PCM units before the separately smoothed input gain. */
    for (frame = 0u; frame < GP100_AUDIO_BLOCK_SAMPLES; ++frame)
    {
        const int32_t pcm = (int32_t)(s_interleaved[frame] * GP100_DSP_PCM_SCALE);
        s_interleaved[frame] = (float)pcm / GP100_PCM24_SCALE;
    }
    if (s_tunerPitch != NULL)
    {
        gp100_tuner_pitch_feed(s_tunerPitch, s_interleaved, GP100_AUDIO_BLOCK_FRAMES, 2u);
    }
    if (!gp100_audio_input_level_apply(
            &s_inputLevel, s_interleaved, GP100_AUDIO_BLOCK_FRAMES))
    {
        memset(output, 0, sizeof(int32_t) * GP100_AUDIO_BLOCK_SAMPLES);
        ++s_status.input_level_errors;
        ++s_status.processing_errors;
        return;
    }
    for (frame = 0u; frame < GP100_AUDIO_BLOCK_SAMPLES; ++frame)
    {
        const int32_t pcm = (int32_t)(s_interleaved[frame] * (float)GP100_PCM24_MAX);
        s_interleaved[frame] = (float)pcm / GP100_PCM24_SCALE;
    }
    /* The host playback buffer stays separate until the monitor mix. */
    if (!GP100_USB_PlaybackRead(
            s_usbPlaybackPcm, GP100_AUDIO_BLOCK_FRAMES))
    {
        memset(s_usbPlaybackPcm, 0, sizeof(s_usbPlaybackPcm));
        ++s_status.usb_playback_errors;
    }
    else
    {
        ++s_status.usb_playback_blocks;
    }
    const uint32_t computerInput = s_computerInputBlocks;
    if (computerInput != 0u)
    {
        s_computerInputBlocks = computerInput - 1u;
    }
    if (s_computerInputFade != (computerInput != 0u ? GP100_AUDIO_MIX_FADE_FRAMES : 0u))
    {
        /* On the way between the guitar and the computer's sound, and the latter from the output to the input. */
        for (frame = 0u; frame < GP100_AUDIO_BLOCK_FRAMES; ++frame)
        {
            if (computerInput != 0u && s_computerInputFade < GP100_AUDIO_MIX_FADE_FRAMES)
            {
                ++s_computerInputFade;
            }
            else if (computerInput == 0u && s_computerInputFade != 0u)
            {
                --s_computerInputFade;
            }
            const float part = gp100_audio_fade_curve(s_computerInputFade, GP100_AUDIO_MIX_FADE_FRAMES);
            const float played = (float)s_usbPlaybackPcm[2u * frame] / GP100_PCM24_SCALE;
            for (size_t side = 0u; side < 2u; ++side)
            {
                float *const guitar = &s_interleaved[2u * frame + side];
                int32_t *const monitor = &s_usbPlaybackPcm[2u * frame + side];
                *guitar += (played - *guitar) * part;
                *monitor = (int32_t)((float)*monitor * (1.0f - part));
            }
        }
    }
    else if (computerInput != 0u)
    {
        for (frame = 0u; frame < GP100_AUDIO_BLOCK_FRAMES; ++frame)
        {
            const float played = (float)s_usbPlaybackPcm[2u * frame] / GP100_PCM24_SCALE;
            s_interleaved[2u * frame] = played;
            s_interleaved[2u * frame + 1u] = played;
            s_usbPlaybackPcm[2u * frame] = 0;
            s_usbPlaybackPcm[2u * frame + 1u] = 0;
        }
    }
    if (preLooper)
    {
        looperWetReady = GP100_AudioBindingProcessLooper(s_interleaved);
        if (!looperWetReady)
        {
            memset(output, 0, sizeof(int32_t) * GP100_AUDIO_BLOCK_SAMPLES);
            ++s_status.looper_errors;
            ++s_status.processing_errors;
            return;
        }
    }
    if (s_volumePedalPosition == GP100_VOLUME_PEDAL_PRE &&
        !gp100_audio_volume_pedal_apply_pcm(
            &s_volumePedalLevel, s_interleaved,
            GP100_AUDIO_BLOCK_FRAMES))
    {
        memset(output, 0, sizeof(int32_t) * GP100_AUDIO_BLOCK_SAMPLES);
        ++s_status.volume_pedal_errors;
        ++s_status.processing_errors;
        return;
    }
    /* Read once: with a processed side the capture block is built from this dry signal at the end of the callback. */
    captureStreaming = GP100_USB_CaptureStreaming();
    usbDryReady = !captureStreaming || gp100_audio_float_to_pcm24(
        s_interleaved, s_usbDryPcm, GP100_AUDIO_BLOCK_SAMPLES, NULL);
    captureWritten = captureStreaming && captureDryOnly && usbDryReady &&
        GP100_USB_CaptureWrite(s_usbDryPcm, GP100_AUDIO_BLOCK_FRAMES);
    if (looperWetReady)
    {
        GP100_AudioBindingAddPcm(s_interleaved, s_looperWetPcm);
    }
    if (effectsActive)
    {
        /* The nonlinear effects operate in the factory core's PCM units. */
        for (frame = 0u; frame < GP100_AUDIO_BLOCK_SAMPLES; ++frame)
        {
            s_interleaved[frame] *= GP100_EFFECT_DSP_FULL_SCALE;
        }
        gp100_audio_transition_fade_input(&s_engine.transition, s_interleaved, GP100_AUDIO_BLOCK_FRAMES);
        if (s_gateLeaving != 0u)
        {
            s_gateLeaving &= (uint8_t)gp100_effect_transition_leaving(
                s_effectProcessors, GP100_PATCH_MAX_BLOCKS, s_effects.slots, GP100_PATCH_MAX_BLOCKS,
                1u << GP100_EFFECT_NOISE_REDUCTION);
        }
        if (s_gateActive || s_gateLeaving != 0u)
        {
            memcpy(s_gateDetector, s_interleaved, sizeof(s_gateDetector));
        }
    }
    result = gp100_audio_engine_process_block(
        &s_engine, &s_chain, &s_effects,
        s_interleaved, GP100_AUDIO_BLOCK_FRAMES,
        s_channelScratch, GP100_AUDIO_BLOCK_FRAMES, &s_effectOps);
    if (result != GP100_AUDIO_BLOCK_INVALID)
    {
        if (effectsActive)
        {
            for (frame = 0u; frame < GP100_AUDIO_BLOCK_SAMPLES; ++frame)
            {
                s_interleaved[frame] *= GP100_DSP_PCM_SCALE / GP100_PCM24_SCALE;
            }
        }
        if (s_volumePedalPosition == GP100_VOLUME_PEDAL_POST &&
            !gp100_audio_volume_pedal_apply_pcm(
                &s_volumePedalLevel, s_interleaved, GP100_AUDIO_BLOCK_FRAMES))
        {
            ++s_status.volume_pedal_errors;
        }
        if (s_looper != NULL && !preLooper)
        {
            looperWetReady = GP100_AudioBindingProcessLooper(s_interleaved);
            if (!looperWetReady)
            {
                ++s_status.looper_errors;
            }
        }
    }
    if (captureWritten || (result != GP100_AUDIO_BLOCK_INVALID && usbDryReady &&
        GP100_AudioBindingWriteUsbCapture(looperWetReady, captureStreaming)))
    {
        ++s_status.usb_capture_blocks;
    }
    else
    {
        ++s_status.usb_capture_errors;
    }
    if (result != GP100_AUDIO_BLOCK_INVALID)
    {
        /* A zero wet block would only turn -0.0f into +0.0f, as the USB playback add below does anyway.
         * The engine silences the chain itself when it stops. */
        GP100_AudioBindingMixOutputs(
            s_interleaved, looperWetReady && !s_looperWetZero ? s_looperWetPcm : NULL, GP100_AUDIO_BLOCK_FRAMES,
            monitorEffects ? 1.0f : 0.0f,
            monitorMuted ? 0.0f : (monitorEffects ? 4.0f : 2.0f));
        if (gp100_car_engine_active())
        {
            gp100_car_engine_add(s_interleaved, GP100_AUDIO_BLOCK_FRAMES);
        }
        GP100_AudioBindingAddPcm(s_interleaved, s_usbPlaybackPcm);
        /* Foreground publication follows the core acknowledgement. Keep the
         * prior monitor route for the block that changes the core mode. */
        if (s_patchPending || s_cabinetReloadPending || s_chainPreparing)
        {
            /* Only the chain stops for another preset: the loop and the drums play on. */
            s_monitorMode = s_pendingMode;
        }
        else if (s_engine.transition.mode == s_engine.transition.target_mode)
        {
            s_monitorMode = s_engine.transition.mode;
        }
    }
    if (result != GP100_AUDIO_BLOCK_INVALID &&
        !gp100_audio_boundaries_process_post(
            &s_audioBoundaries, s_interleaved,
            GP100_AUDIO_BLOCK_FRAMES))
    {
        result = GP100_AUDIO_BLOCK_INVALID;
        ++s_status.boundary_filter_errors;
    }
    masterApplied = result != GP100_AUDIO_BLOCK_INVALID &&
        (s_masterFineEnabled
            ? gp100_audio_master_fine_apply(
                &s_masterFine, s_interleaved,
                GP100_AUDIO_BLOCK_FRAMES)
            : gp100_audio_master_level_apply(
                &s_masterLevel, s_interleaved,
                GP100_AUDIO_BLOCK_FRAMES));
    if (masterApplied)
    {
        /* Calibrate the entire DAC mix after routing, USB playback and Master. */
        if (gp100_global_equalizer_process(
                &s_globalEqualizer, s_interleaved, GP100_AUDIO_BLOCK_FRAMES))
        {
            ++s_status.global_eq_blocks;
        }
        else
        {
            ++s_status.global_eq_errors;
        }
        gp100_output_limiter_process(&s_outputLimiter, &s_outputLimiterConfig,
                                     s_interleaved, GP100_AUDIO_BLOCK_FRAMES);
        gp100_audio_balance_apply(&s_balance, s_interleaved, GP100_AUDIO_BLOCK_FRAMES);
    }
    if (result == GP100_AUDIO_BLOCK_INVALID ||
        !masterApplied ||
        !gp100_audio_float_to_pcm24(
            s_interleaved, output, GP100_AUDIO_BLOCK_SAMPLES, &clipped))
    {
        memset(output, 0, sizeof(int32_t) * GP100_AUDIO_BLOCK_SAMPLES);
        if (result != GP100_AUDIO_BLOCK_INVALID && !masterApplied)
        {
            ++s_status.master_output_errors;
        }
        ++s_status.processing_errors;
        return;
    }
    int32_t loudest = 0;
    for (frame = 0u; frame < GP100_AUDIO_BLOCK_SAMPLES; ++frame)
    {
        loudest |= output[frame] ^ (output[frame] >> 31);
    }
    s_silentBlocks = loudest < GP100_SILENT_PCM ? s_silentBlocks + 1u : 0u;
    s_quietBlocks = loudest < GP100_QUIET_PCM ? s_quietBlocks + 1u : 0u;
    ++s_status.processed_blocks;
    s_status.clipped_samples += (uint32_t)clipped;
    s_status.last_sequence = sequence;
}

static bool GP100_AudioBindingSyncRuntime(
    const gp100_firmware_runtime_t *runtime, bool presetRecalled)
{
    gp100_audio_patch_t patch;
    gp100_cabinet_bypass_t cabinetBypass;
    gp100_global_equalizer_t equalizerConfiguration;
    gp100_output_limiter_config_t limiterConfiguration = s_outputLimiterConfig;
    gp100_sysex_global_state_t globalState;
    gp100_audio_mode_t desiredMode;
    int16_t masterVolume;
    int16_t inputLevel;
    int16_t outputLeft;
    int16_t outputRight;
    int16_t balance;
    float balanceLeft;
    float balanceRight;
    int16_t limiterEnabled;
    int16_t limiterThreshold;
    int16_t limiterCeiling;
    int16_t limiterRelease;
    int16_t usbRecordLeft;
    int16_t usbRecordRight;
    int16_t usbMonitorLevel;
    int16_t usbRecordLevel;
    uint32_t interruptMask;

    if (runtime == NULL ||
        !GP100_AudioBindingCabinetBypass(
            &runtime->settings, &cabinetBypass) ||
        !GP100_AudioBindingDesiredMode(runtime, &desiredMode) ||
        !gp100_settings_get_global_eq(
            &runtime->settings, &globalState) ||
        !gp100_settings_get_i16(
            &runtime->settings, GP100_SETTINGS_MASTER_VOLUME,
            &masterVolume) ||
        !gp100_settings_get_i16(
            &runtime->settings, GP100_SETTINGS_INPUT_LEVEL_DB,
            &inputLevel) ||
        !gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_OUTPUT_LEFT,
                               &outputLeft) ||
        !gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_OUTPUT_RIGHT,
                               &outputRight) ||
        !gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_OUTPUT_BALANCE,
                               &balance) ||
        !gp100_audio_balance_gains(balance, &balanceLeft, &balanceRight) ||
        !gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_LIMITER_ENABLED,
                               &limiterEnabled) ||
        !gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_LIMITER_THRESHOLD_DB,
                               &limiterThreshold) ||
        !gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_LIMITER_CEILING_DB,
                               &limiterCeiling) ||
        !gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_LIMITER_RELEASE_DB_PER_SEC,
                               &limiterRelease) ||
        !gp100_settings_get_i16(
            &runtime->settings, GP100_SETTINGS_USB_RECORD_SOURCE_LEFT,
            &usbRecordLeft) ||
        !gp100_settings_get_i16(
            &runtime->settings, GP100_SETTINGS_USB_RECORD_SOURCE_RIGHT,
            &usbRecordRight) ||
        !gp100_settings_get_i16(
            &runtime->settings, GP100_SETTINGS_USB_MONITOR_LEVEL_DB,
            &usbMonitorLevel) ||
        !gp100_settings_get_i16(
            &runtime->settings, GP100_SETTINGS_USB_RECORD_LEVEL_DB,
            &usbRecordLevel) ||
        masterVolume < 0 || masterVolume > 100 ||
        inputLevel < -20 || inputLevel > 20 ||
        outputLeft < GP100_OUTPUT_CHAIN_AND_DRUMS || outputLeft > GP100_OUTPUT_DRUMS ||
        outputRight < GP100_OUTPUT_CHAIN_AND_DRUMS || outputRight > GP100_OUTPUT_DRUMS ||
        usbRecordLeft < GP100_USB_RECORD_SOURCE_DRY ||
        usbRecordLeft > GP100_USB_RECORD_SOURCE_EFFECT ||
        usbRecordRight < GP100_USB_RECORD_SOURCE_DRY ||
        usbRecordRight > GP100_USB_RECORD_SOURCE_EFFECT ||
        usbMonitorLevel < -20 || usbMonitorLevel > 6 ||
        usbRecordLevel < GP100_USB_CAPTURE_GAIN_MIN_DB ||
        usbRecordLevel > GP100_USB_CAPTURE_GAIN_MAX_DB ||
        runtime->volume_pedal_percent > 100u ||
        (runtime->volume_pedal_position != GP100_VOLUME_PEDAL_PRE &&
         runtime->volume_pedal_position != GP100_VOLUME_PEDAL_POST))
    {
        return false;
    }
    patch.chain = runtime->chain;
    patch.effects = runtime->effects;
    uint32_t mask = 0u;
    /* Whatever the stored preset says, what runs never exceeds the CPU limit of the moment (USB audio or not). */
    {
        bool wasOn[GP100_PATCH_MAX_BLOCKS];
        for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
        {
            wasOn[i] = patch.effects.slots[i].enabled;
        }
        s_status.shed_blocks = (uint8_t)gp100_patch_shed_slots(patch.effects.slots, gp100_patch_cpu_budget());
        for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
        {
            mask |= (wasOn[i] && !patch.effects.slots[i].enabled) ? (UINT32_C(1) << i) : 0u;
        }
        s_status.shed_mask = mask;
    }
    patch.tempoBpm = gp100_preset_tempo_bpm(&runtime->preset);
    patch.volumePedalPercent = runtime->volume_pedal_percent;
    patch.volumePedalPosition = runtime->volume_pedal_position;
    gp100_global_equalizer_reset(&equalizerConfiguration);
    if (s_looper == NULL || patch.tempoBpm < 40u || patch.tempoBpm > 250u ||
        !gp100_global_equalizer_configure(
            &equalizerConfiguration, &globalState))
    {
        return false;
    }
    gp100_output_limiter_configure(&limiterConfiguration, limiterEnabled != 0,
                                   limiterThreshold, limiterCeiling, limiterRelease, 1.0f);
    int16_t drumFromPatch = 0;
    int16_t drumsOut = 0;
    int16_t drumCountIn = 0;
    (void)gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_DRUM_BPM_FROM_PATCH, &drumFromPatch);
    (void)gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_LOOPER_DRUMS_OUT, &drumsOut);
    (void)gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_DRUM_COUNT_IN, &drumCountIn);
    int16_t clickFirst = 0;
    int16_t clickOther = 0;
    int16_t clickVolume = 0;
    (void)gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_CLICK_FIRST, &clickFirst);
    (void)gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_CLICK_OTHER, &clickOther);
    (void)gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_CLICK_VOLUME, &clickVolume);
    GP100_AudioTransportWaitForSlack();
    interruptMask = DisableGlobalIRQ();
    s_rhythmSettings = runtime->rhythm;
    int16_t globalTempo = 0;
    (void)gp100_settings_get_i16(&runtime->settings, GP100_SETTINGS_TEMPO_SOURCE, &globalTempo);
    s_drumBpmFromPatch = drumFromPatch == 1 || globalTempo == 1;
    s_looperDrumsIn = drumsOut != 1;
    s_drumCountIn = drumCountIn == 1;
    if (s_rhythmPlayer.loud_count_in && clickOther == GP100_SETTINGS_CLICK_OTHER_DEFAULT)
    {
        clickOther = 0;   /* nothing chosen: the loud one has the ride bell on every beat */
    }
    gp100_rhythm_player_set_count_in(&s_rhythmPlayer, (uint8_t)clickFirst, (uint8_t)clickOther, (uint8_t)clickVolume);
    s_patchTempoBpm = patch.tempoBpm;
    s_usbRecordLeft = (gp100_usb_record_source_t)usbRecordLeft;
    s_usbRecordRight = (gp100_usb_record_source_t)usbRecordRight;
    if (!GP100_USB_SetAudioLevels(usbMonitorLevel, usbRecordLevel))
    {
        EnableGlobalIRQ(interruptMask);
        return false;
    }
    if (s_status.running && (s_patchPending || s_cabinetReloadPending ||
        presetRecalled || GP100_AudioBindingModelsChanged(&s_effects, &patch.effects)))
    {
        /* Knobs and switches of a patch that is built already: it stays, they glide. */
        const bool same = s_patchPending && !presetRecalled &&
            !GP100_AudioBindingModelsChanged(&s_pendingPatch.effects, &patch.effects);
        s_staged = same && s_staged;
        s_stageRefused = same && s_stageRefused;
        /* The old chain plays on until the new one is built. */
        s_stageWanted = !s_staged && !s_stageRefused && !s_cabinetReloadPending;
        s_pendingPatch = patch;
        s_pendingMode = desiredMode;
        s_presetRecallPending |= presetRecalled;
        s_patchPending = true;
        desiredMode = s_stageWanted ? s_engine.transition.target_mode : GP100_AUDIO_MODE_STOPPED;
    }
    else
    {
        /* A block switched off goes on running while it fades out. If a block the CPU limit had switched off
         * comes back meanwhile, the two together can exceed the limit: then the leaving blocks stop at once,
         * as a shed block does. Interrupts are off, so no fade moves while this is read. */
        mask |= gp100_effect_transition_over_budget(s_effectProcessors, GP100_PATCH_MAX_BLOCKS,
                                                    patch.effects.slots, GP100_PATCH_MAX_BLOCKS,
                                                    gp100_patch_cpu_budget(), gp100_patch_slot_cpu_cost);
        GP100_AudioBindingPublishPatch(&patch, presetRecalled);
        /* A block switched off for the CPU limit stops at once: a fade would go on costing what it costs on. */
        gp100_effect_transition_cut_slots(s_effectProcessors, GP100_PATCH_MAX_BLOCKS,
                                          patch.effects.slots, GP100_PATCH_MAX_BLOCKS, mask);
        s_patchPending = false;
    }
    if (!gp100_audio_engine_request_mode(&s_engine, desiredMode))
    {
        EnableGlobalIRQ(interruptMask);
        return false;
    }
    s_engine.output_level.target_percent = runtime->output.target_percent;
    s_engine.cabinet_bypass = cabinetBypass;
    gp100_global_equalizer_take(&s_globalEqualizer, &equalizerConfiguration);
    s_outputLeft = (gp100_output_source_t)outputLeft;
    s_outputRight = (gp100_output_source_t)outputRight;
    s_outputLimiterConfig = limiterConfiguration;
    s_masterLevel.target_percent = (uint8_t)masterVolume;
    s_masterFine.target_percent = (uint8_t)masterVolume;
    s_balance.target_left = balanceLeft;
    s_balance.target_right = balanceRight;
    s_inputLevel.target_db = inputLevel;
    __DMB();
    EnableGlobalIRQ(interruptMask);
    return true;
}

bool GP100_AudioBindingSync(const gp100_firmware_runtime_t *runtime)
{
    return GP100_AudioBindingSyncRuntime(runtime, false);
}

bool GP100_AudioBindingRecallPreset(const gp100_firmware_runtime_t *runtime)
{
    return GP100_AudioBindingSyncRuntime(runtime, true);
}

bool GP100_AudioBindingPatchPending(void)
{
    return s_patchPending;
}

void GP100_AudioBindingSilence(uint32_t *silentMs, uint32_t *quietMs)
{
    const uint64_t scale = UINT64_C(1000) * GP100_AUDIO_BLOCK_FRAMES;

    *silentMs = s_status.running ? (uint32_t)(s_silentBlocks * scale / GP100_AUDIO_SAMPLE_RATE_HZ) : UINT32_MAX;
    *quietMs = s_status.running ? (uint32_t)(s_quietBlocks * scale / GP100_AUDIO_SAMPLE_RATE_HZ) : UINT32_MAX;
}

bool GP100_AudioBindingService(void)
{
    uint32_t interruptMask;

    if (gp100_nam_service())
    {
        return true;
    }
    if (!s_patchPending && !s_cabinetReloadPending)
    {
        return s_status.running && !s_effectLayoutDirty && gp100_effect_pool_clear_ahead(&s_effectPool, GP100_POOL_SLICE);
    }
    if (s_patchPending && s_stageWanted)
    {
        s_stageWanted = false;
        s_staged = GP100_AudioBindingStage();
        s_stageRefused = !s_staged;
        interruptMask = DisableGlobalIRQ();
        (void)gp100_audio_engine_request_mode(&s_engine, GP100_AUDIO_MODE_STOPPED);
        EnableGlobalIRQ(interruptMask);
        return true;
    }
    interruptMask = DisableGlobalIRQ();
    if (s_engine.transition.mode != GP100_AUDIO_MODE_STOPPED ||
        s_engine.transition.phase != GP100_AUDIO_TRANSITION_IDLE)
    {
        EnableGlobalIRQ(interruptMask);
        return false;
    }
    const bool staged = s_patchPending && s_staged && !s_cabinetReloadPending;
    if (staged)
    {
        s_effectProcessors = s_effectProcessors == s_banks[0] ? s_banks[1] : s_banks[0];
        gp100_effect_pool_switch(&s_effectPool);
    }
    if (s_patchPending)
    {
        GP100_AudioBindingPublishPatch(&s_pendingPatch, s_presetRecallPending || s_staged);
    }
    if (staged)
    {
        /* Nothing is heard now: what was switched off since it was built needs no fade, which would cost what the block costs. */
        uint32_t off = 0u;
        for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
        {
            off |= s_effects.slots[i].algorithm_loaded && !s_effects.slots[i].enabled ? UINT32_C(1) << i : 0u;
        }
        gp100_effect_transition_cut_slots(s_effectProcessors, GP100_PATCH_MAX_BLOCKS,
                                          s_effects.slots, GP100_PATCH_MAX_BLOCKS, off);
        s_effectLayoutDirty = false;
    }
    s_staged = false;
    s_stageRefused = false;
    s_stageWanted = false;
    s_patchPending = false;
    s_presetRecallPending = false;
    s_cabinetReloadPending = false;
    s_chainPreparing = true;
    __DMB();
    EnableGlobalIRQ(interruptMask);

    /* The DMA interrupt keeps running while the muted core loads assets and
     * clears effect histories. Resume processing only after preparation. */
    const bool ready = staged ? GP100_AudioBindingFinishStaged() : GP100_AudioBindingPrepareEffects();
    interruptMask = DisableGlobalIRQ();
    if (ready)
    {
        /* Start the new patch at its own output level. The output level
         * moves 1% per block towards its target, so after a preset change it
         * used to swell or dip from the previous preset's level for up to
         * 100 blocks (~145 ms). The chain is stopped here, so its output is
         * silent and jumping is inaudible; turning the level knob while
         * playing still glides. */
        s_engine.output_level.current_percent =
            (float)s_engine.output_level.target_percent;
        (void)gp100_audio_engine_request_mode(&s_engine, s_pendingMode);
    }
    else
    {
        ++s_status.processing_errors;
    }
    s_chainPreparing = false;
    __DMB();
    EnableGlobalIRQ(interruptMask);
    return true;
}

bool GP100_AudioBindingInvalidateCabinet(uint16_t cabinetIndex)
{
    uint32_t interruptMask;
    bool valid;
    bool reload;

    if (!s_status.initialized)
    {
        return false;
    }
    interruptMask = DisableGlobalIRQ();
    valid = true;
    reload = false;
    for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
    {
        valid &= gp100_effect_processor_invalidate_cabinet(
            &s_effectProcessors[i], cabinetIndex);
        reload |= s_effectProcessors[i].cabinet_reload_pending;
    }
    GP100_AudioBindingDropStaged();
    /* Loading an IR (an FFT per partition) is too long for the audio
     * interrupt. The audio keeps the old IR while it fades out, as for a
     * model change; GP100_AudioBindingService reloads it with the chain
     * stopped and fades back in to the mode the chain was going to. */
    if (reload && s_status.running)
    {
        if (!s_patchPending && !s_cabinetReloadPending)
        {
            s_pendingMode = s_engine.transition.target_mode;
        }
        s_cabinetReloadPending = true;
        (void)gp100_audio_engine_request_mode(&s_engine, GP100_AUDIO_MODE_STOPPED);
    }
    __DMB();
    EnableGlobalIRQ(interruptMask);
    return valid;
}

bool GP100_AudioBindingInvalidateUserAmp(uint8_t userIndex)
{
    uint32_t interruptMask;
    bool valid;

    if (!s_status.initialized)
    {
        return false;
    }
    interruptMask = DisableGlobalIRQ();
    valid = true;
    for (size_t i = 0; i < GP100_PATCH_MAX_BLOCKS; ++i)
    {
        valid &= gp100_effect_processor_invalidate_user_amp(
            &s_effectProcessors[i], userIndex);
    }
    GP100_AudioBindingDropStaged();
    __DMB();
    EnableGlobalIRQ(interruptMask);
    return valid;
}

bool GP100_AudioBindingInitialize(
    gp100_firmware_runtime_t *runtime)
{
    const uint8_t *patternBank = GP100_AudioBindingAssetPointer(
        GP100_RHYTHM_PATTERN_BANK_OFFSET,
        GP100_RHYTHM_PATTERN_BANK_SIZE);
    const uint8_t *sampleBank = GP100_AudioBindingAssetPointer(
        GP100_RHYTHM_SAMPLE_BANK_OFFSET,
        GP100_RHYTHM_SAMPLE_BANK_SIZE);
    gp100_rhythm_clock_t rhythmClock;

    memset((void *)&s_status, 0, sizeof(s_status));
    s_patchPending = false;
    s_presetRecallPending = false;
    s_stageRefused = false;
    s_stageWanted = false;
    s_staged = false;
    if (runtime == NULL)
    {
        return false;
    }
    s_looper = &runtime->looper;
    /* The factory clears the beat-extension gate on startup. */
    s_looper->beat_extension_enabled = false;
    memset(&rhythmClock, 0, sizeof(rhythmClock));
    GP100_RhythmClockGetPlayerClock(&rhythmClock);
    if (patternBank == NULL || sampleBank == NULL ||
        !gp100_rhythm_assets_parse(
            &s_rhythmAssets,
            patternBank, GP100_RHYTHM_PATTERN_BANK_SIZE,
            sampleBank, GP100_RHYTHM_SAMPLE_BANK_SIZE) ||
        !gp100_rhythm_player_init(
            &s_rhythmPlayer,
            s_rhythmAssets.patterns,
            GP100_RHYTHM_FACTORY_PATTERN_COUNT,
            s_rhythmAssets.samples,
            GP100_RHYTHM_FACTORY_SAMPLE_COUNT,
            &rhythmClock))
    {
        return false;
    }
    s_rhythmPlayer.meters = gp100_rhythm_factory_meters;   /* count-in = one bar of the pattern */
    s_rhythmPlayer.loud_count_in = gp100_feature_enabled(GP100_FEATURE_LOUD_COUNT_IN);
    gp100_rhythm_reset(&s_rhythmState);
    s_rhythmVoicesSilent = false;
    s_rhythmHooks.update_sequencer = gp100_rhythm_player_update;
    s_rhythmHooks.render_voices = gp100_rhythm_player_render;
    s_rhythmHooks.context = &s_rhythmPlayer;
    if ((uintptr_t)__effect_state_end__ - (uintptr_t)__effect_state_start__ !=
        GP100_PATCH_DSP_BYTES)
    {
        return false;
    }
    gp100_effect_pool_reset(&s_effectPool, __effect_state_start__, GP100_PATCH_DSP_BYTES);
    gp100_effect_runtime_reset(&s_effects);
    s_effectLayoutDirty = true;
    s_effectOps = (gp100_effect_chain_ops_t){
        .process_effect = GP100_AudioBindingProcessEffect
    };
    gp100_nam_defer_to_service(true);
    gp100_audio_engine_reset(&s_engine);
    gp100_audio_boundaries_reset(&s_audioBoundaries);
    gp100_global_equalizer_reset(&s_globalEqualizer);
    gp100_audio_mix_fade_reset(&s_mixFade);
    s_computerInputFade = 0u;
    s_drumHushed = false;
    gp100_audio_master_level_reset(&s_masterLevel);
    gp100_audio_master_fine_reset(&s_masterFine);
    gp100_audio_balance_reset(&s_balance);
    s_masterFineEnabled = gp100_feature_enabled(GP100_FEATURE_FINE_MASTER_VOLUME);
    s_markerTouch = gp100_fine_master_marker[0];      /* referenced, so --gc-sections keeps the marker string */
    memset(&s_outputLimiter, 0, sizeof(s_outputLimiter));
    gp100_audio_input_level_reset(&s_inputLevel);
    gp100_audio_volume_pedal_reset(&s_volumePedalLevel);
    s_volumePedalPosition = GP100_VOLUME_PEDAL_POST;
    s_engine.transition.mode = GP100_AUDIO_MODE_EFFECTS;
    s_engine.transition.target_mode = GP100_AUDIO_MODE_EFFECTS;
    s_monitorMode = GP100_AUDIO_MODE_EFFECTS;
    if (!GP100_AudioBindingSync(runtime))
    {
        return false;
    }
    s_status.initialized = true;
    return true;
}

void GP100_AudioBindingSetEffectOps(
    const gp100_effect_chain_ops_t *ops)
{
    uint32_t interruptMask = DisableGlobalIRQ();

    if (ops == NULL)
    {
        memset(&s_effectOps, 0, sizeof(s_effectOps));
    }
    else
    {
        s_effectOps = *ops;
    }
    __DMB();
    EnableGlobalIRQ(interruptMask);
}

bool GP100_AudioBindingStart(void)
{
    if (!s_status.initialized)
    {
        return false;
    }
    if (s_status.running)
    {
        return true;
    }
    if (!GP100_AudioBindingPrepareEffects())
    {
        ++s_status.processing_errors;
        return false;
    }
    GP100_AudioTransportSetCallback(GP100_AudioBindingProcess, NULL);
    if (!GP100_AudioTransportStart())
    {
        GP100_AudioTransportSetCallback(NULL, NULL);
        return false;
    }
    GP100_USB_SetAudioActive(true);
    s_status.running = true;
    return true;
}

void GP100_AudioBindingStop(void)
{
    GP100_USB_SetAudioActive(false);
    GP100_AudioTransportStop();
    GP100_AudioTransportSetCallback(NULL, NULL);
    s_status.running = false;
    if (s_patchPending)
    {
        GP100_AudioBindingPublishPatch(&s_pendingPatch, s_presetRecallPending);
    }
    if (s_patchPending || s_cabinetReloadPending)
    {
        /* GP100_AudioBindingStart prepares the effects, a rewritten cabinet too. */
        (void)gp100_audio_engine_request_mode(&s_engine, s_pendingMode);
        s_patchPending = false;
        s_presetRecallPending = false;
        s_cabinetReloadPending = false;
        s_stageRefused = false;
        s_stageWanted = false;
        s_staged = false;
    }
}

void GP100_AudioBindingGetStatus(gp100_audio_binding_status_t *status)
{
    uint32_t interruptMask;

    if (status == NULL)
    {
        return;
    }
    interruptMask = DisableGlobalIRQ();
    *status = *(const gp100_audio_binding_status_t *)&s_status;
    EnableGlobalIRQ(interruptMask);
}
