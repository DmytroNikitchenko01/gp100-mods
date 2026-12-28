#ifndef GP100_AUDIO_BINDING_H
#define GP100_AUDIO_BINDING_H

#include "app/firmware_runtime.h"
#include "tuner/tuner_pitch.h"

#include <stdbool.h>
#include <stdint.h>

typedef struct gp100_audio_binding_status {
    bool initialized;
    bool running;
    uint32_t shed_mask;    /* bit n = the block with id n is one of them */
    uint8_t shed_blocks;   /* blocks switched off in what runs because the chain is over the current CPU limit */
    uint32_t processed_blocks;
    uint32_t processing_errors;
    uint32_t clipped_samples;
    uint32_t last_sequence;
    uint32_t rhythm_blocks;
    uint32_t rhythm_errors;
    uint32_t rhythm_dropped_triggers;
    uint32_t looper_blocks;
    uint32_t looper_errors;
    uint32_t looper_wraps;
    uint32_t looper_capacity_stops;
    uint32_t global_eq_blocks;
    uint32_t global_eq_errors;
    uint32_t master_output_errors;
    uint32_t volume_pedal_errors;
    uint32_t input_level_errors;
    uint32_t boundary_filter_errors;
    uint32_t usb_playback_blocks;
    uint32_t usb_playback_errors;
    uint32_t usb_capture_blocks;
    uint32_t usb_capture_errors;
} gp100_audio_binding_status_t;

/* Bind the portable engine to the SAI callback. The built-in dispatcher
 * processes the catalog algorithms across the nine families. CAB
 * records and the factory rhythm banks are loaded from bounded FlexSPI XIP
 * ranges. The runtime's Looper is inserted PRE or POST at its selected factory
 * boundary. USB effected capture includes the chain and Looper. The analog
 * output path mixes and routes the chain, Looper, drums and USB playback,
 * then runs the post biquad, Master, Global EQ and Output Limiter before
 * DAC conversion. Input level uses the
 * recovered -20..+20 dB table, per-frame gain slew, and clamp at the input
 * boundary. The recovered complementary pre/post biquads surround that route,
 * with independent histories reset when audio is initialized. USB capture
 * selects dry or effected audio for each channel.
 * The mapped expression volume uses its
 * preset-selected PRE/POST boundary. User-AMP models are loaded from their
 * bounded FlexSPI descriptors and VTSI blobs. The transport remains stopped
 * until Start is requested. */
bool GP100_AudioBindingInitialize(
    gp100_firmware_runtime_t *runtime);

/* Publish a coherent foreground runtime snapshot to the audio interrupt. */
bool GP100_AudioBindingSync(
    const gp100_firmware_runtime_t *runtime);

/* Queue the recalled patch for preparation at zero core gain. */
bool GP100_AudioBindingRecallPreset(
    const gp100_firmware_runtime_t *runtime);

/* Build a queued patch beside the one that plays, and change over once the audio fade completes. With nothing queued, clear
 * effect memory ahead for the next one, a slice at a time. */
bool GP100_AudioBindingService(void);

/* What the computer plays runs through the effects in place of the guitar (its left side; it is not mixed to the outputs then).
 * It lasts GP100_COMPUTER_INPUT_SECONDS and has to be asked for again: a program that crashed never leaves the guitar silent. */
#define GP100_COMPUTER_INPUT_SECONDS 10u
void GP100_AudioBindingSetComputerInput(bool on);

/* True from the moment a patch is queued until GP100_AudioBindingService has prepared it. */
bool GP100_AudioBindingPatchPending(void);

/* For how long the outputs have been below -72 and below -54 dB of full scale: when a write to the flash, which silences
 * them, is not heard. */
void GP100_AudioBindingSilence(uint32_t *silentMs, uint32_t *quietMs);

/* Mark a rewritten factory/user cabinet record stale. If it is active, the
 * next audio block reloads it through the bounded FlexSPI asset reader. */
bool GP100_AudioBindingInvalidateCabinet(uint16_t cabinetIndex);

/* Mark a rewritten user-AMP descriptor/model stale. If it is active, the next
 * audio block reloads the descriptor and VTSI blob from FlexSPI. */
bool GP100_AudioBindingInvalidateUserAmp(uint8_t userIndex);

/* Install replacement family processors. NULL selects a fully dry path. */
void GP100_AudioBindingSetEffectOps(
    const gp100_effect_chain_ops_t *ops);

bool GP100_AudioBindingStart(void);
void GP100_AudioBindingStop(void);
void GP100_AudioBindingGetStatus(gp100_audio_binding_status_t *status);

/* The callback feeds the guitar, before the input level, to an open tuner; NULL when it is closed. */
void GP100_AudioBindingSetTuner(gp100_tuner_pitch_t *pitch);

#endif
