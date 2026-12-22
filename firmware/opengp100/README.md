# OpenGP100 in this repo

`sources/` is the OpenGP100 source (see [UPSTREAM.md](UPSTREAM.md)) with our changes applied directly on top. There are no
patch files; edit the code like any other. Our changes are the differences from his 0.1.1 tree. (His previous tree is commit
`b915f23`.)

## What we changed

| Change | Where | What |
| --- | --- | --- |
| boot animation | `ui/boot_animation.[ch]`, `app/application.c` | play a user animation from the reserved flash area (`0x1CC000`) at boot; none installed = his built-in logo |
| feature flags | `app/feature_flags.[ch]` | a small flag block at `0x1CBF00` that the app switches (all off in a fresh build) |
| starter preset | `app/starter_preset.[ch]`, `app/application.c` | optional built-in "Starter" preset in slot P01 (flag bit 0); the app no longer offers it |
| factory presets | `app/factory_presets.[ch]`, `app/application.c` | up to 99 presets carried in the update file ("GPPR" block after the boot animation); an empty slot shows its preset until something is saved there |
| fine master volume | `audio/engine/audio_output.[ch]`, `audio/engine/audio_binding.c` | optional finer MASTER curve (flag bit 1): `gain = p*p*(p+60)/32`, so MASTER 20 is about as loud as the stock 2 and 100 is unchanged. Runs before his output limiter |
| pedal UI rework | `ui/screens/patch_editor.[ch]`, `effect_picker.c`, `guide_screen.[ch]`, `global_screen.c`, `edit_screen.c`, `ui/render/mode_chip.[ch]`, `ui/ui_runtime.c`, `app/application.c` | one-list effect picker with live preview (debounced by a synthetic tick event, flag bit 2 turns it off), EDIT opens the picker in Edit mode, PARA adds/changes in Signal Chain, EXIT always goes back, mode chips with colors, `PAGE n/m`, quick remove + undo (setting at settings word 0x16, Global > Editing), on-pedal guide (Global > Guide, hold GLOBAL). See [docs/pedal-ui.md](../../docs/pedal-ui.md) |
| build wiring | `cmake/firmware.cmake` | the four new `.c` files are part of both of his targets |
| version | `VERSION` | our release number (shown under Global > About); the app's bundle uses the same one |
| playing is not editing | `app/firmware_runtime.c`, `protocol/midi/midi_cc_runtime.[ch]`, `app/application.c` | footswitch bypass, expression toe switch, tap tempo (and their MIDI controls) do not mark the preset as unsaved |
| recovery over USB | `app/main.c`, `app/application.c`, `board/flash_storage.[ch]` | on a bootloader or recovery image he does not recognise, enter recovery like Valeton's V2.1 does (erase the device record, reset) instead of refusing; the record is readable whenever it has the expected form |
| presets and reorder | `app/application.c` | an imported preset (or the starter) belongs to its stored slot, so it moves with a reorder, and the reorder and Save screens show its name |
| word-wise memmove | `board/memmove.c`, `audio/dsp/word_memmove.h`, `cmake/firmware.cmake` | newlib-nano's `memmove` copies an overlapping range byte by byte when it moves data up, and 51 effects shift their 36-float FIR history that way every sample (some 16 times, oversampled). Ours copies words and runs from ITCM: same bytes, about 44 % fewer instructions for the median drive and 35 % for the median amp (emulator count) |
| knob math once per block | `audio/effects/amp/` (27 amps), `drive/green_overdrive.c`, `drive/super_overdrive.c`, `wah/vintage_wah.c`, `wah/step_filter.c` | `powf`/`sinf`/`cosf`/`tanf` of knob values that are fixed for the block move out of the sample loop; of values that glide, they are redone only when the value changes. The output is bit-identical (all 130 algorithms compared in the emulator) |
| preset volume | `audio/engine/audio_binding.c` | a recalled preset starts at its own output level while the chain is muted, instead of gliding there from the previous preset's level (1 % per block, up to ~145 ms) |
| capture CRC | `audio/effects/nam/a2f_blob.c` | table-driven CRC-32, same result: a NAM capture change, checked inside the audio callback, costs about 53k instead of 211k instructions |
| word-wise memset and memcpy | `board/memset_memcpy.c`, `cmake/firmware.cmake` | newlib-nano's `memset` and `memcpy` are byte loops in flash. Ours store words and run from ITCM: same bytes; the empty chain costs 16 % fewer instructions per block, a preset change prepares in 1.06 M instead of 8.84 M instructions (emulator count) |
| drums cost nothing while off | `audio/engine/audio_binding.c` | once the player is stopped with no voice left, the binding skips the drum render (16 voices, 16 block clears, the gain loop) and steps the gain as it would: same output; the empty chain costs 41.9 k instead of 54.7 k instructions per block (emulator count) |
| an empty looper costs nothing | `audio/engine/audio_binding.c` | while the looper is empty, idle and has nothing pending, the binding skips its conversion, copy and frame loop (the wet signal is zero): same output; the empty chain costs 34.8 k instead of 41.9 k instructions per block (emulator count) |
| looper levels without a 64-bit division | `looper/looper_engine.c` | the record and playback levels divided a 64-bit product by 100 with a library call for every sample; it is a 32-bit division (a multiply) when the product fits, which a 24-bit sample always does: same result; recording and playing cost 6.3 k fewer instructions per block (emulator count) |
| table-driven CRC-32 | `storage/preset_record.c` | `gp100_crc32` looks up a 1 KB table instead of eight shift-and-xor steps per byte: same CRCs (host test); an Editor knob move (SET_PARAM, interrupts off) takes 24.1 k instead of 56.8 k instructions (emulator count) |
| parameter clear without memset | `audio/effects/effect_processor.c` | `process_slot` clears its ten parameters with ten stores instead of a memset call, for every block of every slot: same values; 56-60 fewer instructions per effect and block (emulator count) |
| no USB capture work without a host | `audio/engine/audio_binding.c`, `protocol/usb/usb_device_adapter.c`, `protocol/usb/usb_audio_capture.c` | while no host has the capture stream open, the callback no longer converts, selects and writes the capture block (the ring is cleared when a stream starts); only the record gain keeps moving, exactly as before (host test): same output; the empty chain costs 26.9 k instead of 34.8 k instructions per block (emulator count) |
| tuner that listens to the audio | `tuner/tuner_pitch.[ch]`, `tuner/tuner_model.[ch]`, `audio/engine/audio_binding.c`, `app/application.c` | his tuner timed the edges of a comparator (GPIO1_IO21, QTMR3) and needed twelve clean periods, then voted over 64 readings: slow on low strings, and overtones upset it. Ours compares the converter's signal with itself one period later (McLeod and Wyvill's method) at 11 kHz and reads the exact pitch from the phase of the first partials. On the pedal, with strings played in over USB (B0 to E6): the note is on the screen 33 to 56 ms after the pick (89 ms for B0) and stays within 0.25 cents; mains hum, noise and a fading string give no wrong note. The capture module, its timer and its interrupt are gone; a closed tuner costs nothing |
| the screen sends only what changed | `ui/render/display_framebuffer.[ch]`, `display/display_transport.c` | a redraw sent all 40,960 bytes over the 10 MHz bus and blocked the main loop for 33 ms, for one digit too. The panel is cut into eight strips, and each goes out from its first to its last changed row: a tuner redraw takes 6 to 15 ms instead of about 38 |
| preset change: sound first, screen second | `app/application.c`, `audio/engine/audio_binding.[ch]` | a redraw requested while a preset change is pending waits until the new chain is prepared (at most 100 ms): the full-frame SPI transfer (32.8 ms, blocking) no longer runs while the output is silent, so a preset change is about 27 ms shorter |
| reverb state cleared once | `audio/effects/effect_processor.c` | `reset_reverb` cleared the reverb state that `gp100_reverb_fdn_reset` clears again right after: a preset change with a reverb prepares in 0.54 M fewer instructions (emulator count) |
| Psyche line cleared once | `audio/effects/delay/psyche_delay.c` | the Psyche reset cleared its 1.4 MB line again after the binding had cleared the state; it clears only its header now, like the other delays: a preset change to a chain with Psyche prepares in 5.6 M fewer instructions (emulator count) |
| 4x decimator ring | `audio/dsp/decimation_internal.h`, 8 drives in `audio/effects/drive/` | the shared 40-tap decimator keeps its history in a mirrored ring (each value stored twice, so the window is contiguous) instead of shifting 36 floats per call. The output is bit-identical (130 algorithms in the emulator); 7-20 % fewer instructions for the drives that use it (emulator count) |
| drives: private histories in a ring | 10 drives in `audio/effects/drive/`, `drive/red_haze.c` | the drives with their own copy of the decimator (newest-first sums, so their order stays) use the same ring; Red Haze's 3-tap average shifts by assignment. Bit-identical; 5-47 % fewer instructions |
| drives: unrolled 40-tap loops | `audio/dsp/decimation_internal.h`, 10 drives | `#pragma GCC unroll 40` on the decimator loops (constant offsets instead of a 5-instruction loop per tap). Bit-identical; up to 38 % fewer instructions (Darktale), drive code 52.8 KB -> 60.5 KB in SDRAM |
| drives: coefficients once per block | `drive/chief.c`, `blues_overdrive.c`, `green_overdrive.c`, `super_overdrive.c`, `taichi_overdrive.c`, `yellow_overdrive.c` | tone and gain coefficients that are fixed for the block leave the sample loop (Chief's tone stack only when a tone knob moved). Bit-identical; 5-11 % fewer instructions |
| drives: DC blocker | `audio/dsp/dc_blocker_internal.h`, `drive/taichi_overdrive.c`, `super_overdrive.c`, `lazaro.c`, `flex_overdrive.c` | the asymmetric clippers of TaiChi, Super, Lazaro and Flex left DC at -29 to -33 dB re the note; a one-pole high-pass at 10.8 Hz (Yellow OD's own output pole) puts it below -140 dB. Level above 20 Hz unchanged (0.01 dB). While the drive is off its state scales with VOL, so turning VOL down in bypass does not leave a step at the old level for switching on |
| Bass Dist reconstruction filter | `drive/bass_distortion.c` | the third-order filter after the rational stage had a pole exactly at z = -1, cancelled by a zero there; in float the cancellation is inexact and a Nyquist oscillation (7e-10) never died. With (1 + z^-1) divided out it is a stable second-order filter, within 3.4e-4 dB of the old response from 20 Hz to 22 kHz |
| drives: uniform 4x interpolation | 17 drives, `drive/booster.c` (also Pre FX Boost) | the factory interpolation before the 4x clippers puts points at 0, 1/3, 2/3 and 1 (every fourth value a repeat), which phase-modulates the harmonics into the passband; now 1/4 ... 4/4. Aliasing at 2.5 kHz drops 4-21 dB, gain and level move at most 0.1 dB. The sound changes |
| drives: knob smoothing | `audio/dsp/knob_follow_internal.h`, 11 drives | Gain, Tone, Sustain and VOL knobs that jumped once per block follow their target every 8 samples (64-sample time constant). Zipper (dsplab zip, fast sweep) drops 4-9 dB; with the knobs at rest the output is bit-identical |
| Tube Clipper knob smoothing | `drive/tube_clipper.c` | Gain follows its target, Bass and Treble move in eight steps per block instead of one. Zip of Gain and Treble drops 8-9 dB; at rest bit-identical |
| Penesas Tone and VOL glide | `drive/penesas.c` | Tone and VOL glide per sample (0.0008, a full turn in 28 ms); VOL is a gain after the output chain instead of the tone filter's numerator. Zip of VOL -27.4 -> -34.9 dB, a VOL jump settles in 17-19 ms (was 32-144); at rest the output differs by rounding only (-74 dB) |
| Bass Dist Bass glide | `drive/bass_distortion.c` | Bass glides 0.0008 a sample (a full turn in 28 ms) instead of jumping once per block: zip of a fast Bass sweep -22.5 -> -36.2 dB, a jump settles in 15 ms; at rest bit-identical |
| drive knobs while off | 14 drives in `audio/effects/drive/` | a knob turned while the drive is off is at its new value when the drive is switched on, instead of gliding over from the old one (Penesas VOL took 156 ms to come within 1 dB, Bass Dist Bass 154 ms). Bit-identical while the drive is on |
| USB audio: the pedal is the clock | `protocol/usb/usb_audio_rate.[ch]`, `usb_audio_capture.[ch]`, `usb_audio_playback.[ch]`, `usb_descriptors.[ch]`, `usb_device_adapter.c` | both audio streams are asynchronous (the factory's: adaptive playback, synchronous recording). The pedal sends as many frames as its converter records and tells the computer over a feedback endpoint (0x81) how many to send; playback moved from endpoint 0x02 to 0x01, its number. So nothing is resampled any more (what a computer sends arrives bit for bit; the factory's linear interpolation dulled the treble by a varying amount), and the buffers keep 72 and 76 frames instead of 128-256. If the computer falls behind, the playback buffer grows by 22 frames each time, up to 208, until the stream ends |
| USB audio: the dry guitar leaves first | `audio/engine/audio_binding.c`, `protocol/usb/usb_audio_capture.[ch]`, `usb_device_adapter.c` | with both recording sides on Dry the block goes to the computer right after the input stage instead of after the effects, so its buffer needs 16 frames in reserve instead of 72 (it grows back by 8 whenever it runs dry). Round trip on Linux: 3.6-4.0 ms instead of 5.7 with 128-frame periods, 2.4 ms with 32 |

Slot placement is his: the `gp100_stock_slot` target links into Valeton's bootloader slot and builds the Valeton update package
(see [docs/opengp100-port.md](../../docs/opengp100-port.md)).

## Build

`python -m gp100mods opengp100-build` builds the `gp100_stock_slot` target with the official V2.1 file as the template, with
silent placeholder audio, then `gp100mods.opengp100.finish` adds the app's reserved areas (feature flags, empty boot animation).

To work on the firmware alone, use the Makefile in `sources/` (needs NXP SDK 2.11.0, the NXP USB middleware and Arm GCC 10.3;
paths must not contain spaces). `make host-check REFERENCE_FLASH=<flash dump>` runs the host tests; the dump is in his archive, not here.

## The USB updater

`sources/tools/stock_usb_update.py` and its modules are his, unchanged. The app imports them (`src/gp100mods/pedal/`) and replaces
the Linux-specific parts on Windows and macOS (`pedal/portable.py`: finding the pedal, MIDI, safe file writes), and on every
system the data transfer to recovery, which is done like the official GP-100 app (`pedal/official_transfer.py`; his way is
refused by some pedals' recovery). After taking
a new version from him, run `pytest tests/test_pedal.py` and the packaged app's `--selftest`.

## Taking a new version from the author

1. Replace `sources/` with his new tree, minus what [UPSTREAM.md](UPSTREAM.md) lists as not included. Commit it on its own.
2. Re-apply our changes on top, set `sources/VERSION` to our release number, rebuild, run the tests.

`valeton_fills.json` is the recipe for restoring Valeton's drum samples and patterns (offsets, lengths, hashes) from the user's
official firmware.
