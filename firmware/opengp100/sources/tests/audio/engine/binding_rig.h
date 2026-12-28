/* The whole audio callback of the pedal on the computer: audio_binding.c with the board, the USB and the DMA replaced.
 * Include it once, in the test's own C file; it gives the test the statics of audio_binding.c too. */
#ifndef GP100_TEST_BINDING_RIG_H
#define GP100_TEST_BINDING_RIG_H

#define _GNU_SOURCE
#include "audio/engine/audio_binding.c"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>

#define RIG_FLASH ((uint8_t *)(uintptr_t)GP100_FLEXSPI_MAPPED_BASE)
#define RIG_LOOPER_SAMPLES (2u * 44100u * 8u)

/* The linker script's effect pool. */
__asm__(".bss\n.balign 32\n.globl __effect_state_start__\n__effect_state_start__:\n.skip 0x00e00000\n"
        ".globl __effect_state_end__\n__effect_state_end__:\n.skip 32\n.text\n");

static gp100_firmware_runtime_t rig_runtime;
static int32_t rig_loop[RIG_LOOPER_SAMPLES];
static uint32_t rig_undo[GP100_LOOPER_UNDO_WORDS];
static gp100_rhythm_frame_clock_t rig_clock;
static gp100_audio_block_callback_t rig_callback;
static float rig_played;       /* what the computer plays: the amplitude of a 311 Hz sine */
static uint32_t rig_played_at;

uint32_t gp100_feature_flags(void) { return 0u; }
void GP100_AudioTransportSetCallback(gp100_audio_block_callback_t callback, void *data)
{
    (void)data;
    rig_callback = callback;
}
bool GP100_AudioTransportStart(void) { return true; }
void GP100_AudioTransportStop(void) {}
void GP100_AudioTransportWaitForSlack(void) {}
void GP100_AudioTransportResetPeak(void) {}
void GP100_RhythmClockGetPlayerClock(gp100_rhythm_clock_t *clock) { gp100_rhythm_frame_clock_bind(&rig_clock, clock); }
void GP100_USB_AudioBlockStart(bool early) { (void)early; }
bool GP100_USB_SetAudioLevels(int16_t monitor, int16_t record) { return monitor > -99 && record > -99; }
void GP100_USB_SetAudioActive(bool active) { (void)active; }
bool GP100_USB_CaptureStreaming(void) { return false; }
bool GP100_USB_CaptureIdle(size_t frames) { return frames != 0u; }
bool GP100_USB_CaptureWrite(const int32_t *samples, size_t frames) { return samples != NULL && frames != 0u; }
bool GP100_USB_PlaybackRead(int32_t *samples, size_t frames)
{
    for (size_t i = 0u; i < frames; ++i, ++rig_played_at) {
        const double phase = fmod(311.0 * rig_played_at / 44100.0, 1.0) * 6.283185307179586;
        samples[2u * i] = samples[2u * i + 1u] = (int32_t)(8388607.0 * (double)rig_played * sin(phase));
    }
    return true;
}

static void rig_put32(uint32_t offset, uint32_t value)
{
    memcpy(RIG_FLASH + offset, &value, sizeof(value));
}

/* Drums of our own: style 0 a sound every quarter, style 1 another one every eighth. The sounds are dying tones that
 * start from zero; the first one rings for 0.7 s, like a cymbal. */
static void rig_make_drums(void)
{
    const uint32_t patterns = GP100_RHYTHM_PATTERN_BANK_OFFSET;
    const uint32_t samples = GP100_RHYTHM_SAMPLE_BANK_OFFSET;
    const uint32_t blocks = 480u;

    rig_put32(patterns, GP100_RHYTHM_FACTORY_PATTERN_COUNT);
    for (uint32_t i = 0u; i < GP100_RHYTHM_FACTORY_PATTERN_COUNT; ++i) {
        const uint32_t at = 4u * (1u + GP100_RHYTHM_FACTORY_PATTERN_COUNT) + (i % 40u) * 2u * GP100_RHYTHM_PATTERN_EVENTS;
        const uint16_t events[3] = {(uint16_t)(0x8000u | ((i % 2u) << 8) | 100u), i % 2u ? 60u : 120u, 0xffffu};

        rig_put32(patterns + 4u * (1u + i), at);
        memcpy(RIG_FLASH + patterns + at, events, sizeof(events));
    }
    rig_put32(samples, GP100_RHYTHM_FACTORY_SAMPLE_COUNT);
    for (uint32_t i = 0u; i < GP100_RHYTHM_FACTORY_SAMPLE_COUNT; ++i) {
        rig_put32(samples + 4u * (1u + i), 256u);
        rig_put32(samples + 4u * (1u + GP100_RHYTHM_FACTORY_SAMPLE_COUNT + i), (blocks * 64u + 43u) / 44u);
    }
    for (uint32_t n = 0u; n < blocks * 64u; ++n) {
        const double t = n / 44100.0;
        const int16_t pcm = (int16_t)(20000.0 * sin(6.283185307179586 * 500.0 * t) * (1.0 - n / (blocks * 64.0)) *
                                      (t < 0.01 ? t / 0.01 : 1.0));
        memcpy(RIG_FLASH + samples + 256u + 2u * n, &pcm, sizeof(pcm));
    }
}

static void rig_set(gp100_settings_field_t field, int value)
{
    if (!gp100_settings_set_i16(&rig_runtime.settings, field, (int16_t)value)) {
        abort();
    }
    gp100_settings_update_crc(&rig_runtime.settings);
}

static void rig_sync(void)
{
    if (!GP100_AudioBindingSync(&rig_runtime)) {
        fprintf(stderr, "the settings were not taken\n");
        abort();
    }
}

/* A fresh pedal with every block off, all levels at 100 and 0 dB. False: this computer has no room at the flash's address. */
static bool rig_start(void)
{
    static bool mapped;
    gp100_preset_record_t preset;
    gp100_settings_record_t settings;

    if (!mapped) {
        if (mmap(RIG_FLASH, BOARD_FLASH_SIZE, PROT_READ | PROT_WRITE,
                 MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED_NOREPLACE, -1, 0) != (void *)RIG_FLASH) {
            return false;
        }
        rig_make_drums();
        mapped = true;
    }
    memset(rig_loop, 0, sizeof(rig_loop));
    memset(&rig_runtime, 0, sizeof(rig_runtime));
    s_monitorMode = GP100_AUDIO_MODE_EFFECTS;
    s_computerInputBlocks = 0u;
    rig_played = 0.0f;
    rig_played_at = 0u;
    s_looperWetZero = false;
    s_drumWaitLoop = s_looperCountIn = s_looperStartNow = s_drumRestart = s_drumMuted = s_drumUiEnabled = false;
    if (!gp100_make_development_preset(&preset, "Rig") || !gp100_make_development_settings(&settings) ||
        !gp100_firmware_runtime_init(&rig_runtime, 0u, &preset, &settings, rig_loop, RIG_LOOPER_SAMPLES, 10u, 4090u) ||
        !gp100_looper_set_undo_memory(&rig_runtime.looper, rig_undo, GP100_LOOPER_UNDO_WORDS)) {
        return false;
    }
    for (size_t i = 0u; i < GP100_PATCH_MAX_BLOCKS; ++i) {
        rig_runtime.effects.slots[i].enabled = false;
    }
    rig_set(GP100_SETTINGS_MASTER_VOLUME, 100);
    GP100_AudioBindingStop();
    return GP100_AudioBindingInitialize(&rig_runtime) && GP100_AudioBindingStart();
}

/* One block, as the main loop and the interrupt do it. Input and output are +-1, the input is the guitar's channel. */
static void rig_block(const float *guitar, float *stereo)
{
    int32_t in[GP100_AUDIO_BLOCK_SAMPLES];
    int32_t out[GP100_AUDIO_BLOCK_SAMPLES];

    for (size_t i = 0u; i < GP100_AUDIO_BLOCK_FRAMES; ++i) {
        in[2u * i] = in[2u * i + 1u] = (int32_t)(guitar[i] * 8388607.0f);
    }
    rig_callback(in, out, 0u, NULL);
    (void)GP100_AudioBindingService();
    for (size_t i = 0u; i < GP100_AUDIO_BLOCK_SAMPLES; ++i) {
        stereo[i] = (float)out[i] / 8388608.0f;
    }
}

#endif
