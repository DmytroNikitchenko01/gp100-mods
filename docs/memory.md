# Where everything is stored, and how much room is left

One row for every release, and what fills each memory now. For whoever optimizes, or wants to know whether something new still fits.
The tables marked "by the tool" come from the finished build:

```
python .agent-kit/tools/memreport.py 0.12.0 --write            # after opengp100-build --workdir $GP100_DEPS/release-0.12.0
python .agent-kit/tools/memreport.py wip --build DIR --vs 0.12.0   # what a build of your own changes
```

`tests/test_memory_record.py` fails when the firmware in the app has no row here.

## Room left, by release

Free KB, by the tool; in brackets the size of the memory. The rows up to 0.12.0 were measured from the builds the releases were made of
(their code is byte for byte what the app carried).

<!-- history -->
| Release | Flash for code (719) | ITCM (128) | DTCM (128) | OCRAM cached (192) | OCRAM for DMA (64) | SDRAM (32,768) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 0.22.1 | 239 | 14.0 | 22.8 | 44.4 | 59.4 | 647 |
| 0.22.0 | 239 | 14.0 | 22.8 | 44.4 | 59.4 | 647 |
| 0.21.0 | 251 | 14.1 | 23.7 | 44.4 | 59.4 | 669 |
| 0.20.0 | 270 | 20.3 | 6.6 | 44.4 | 59.4 | 557 |
| 0.19.0 | 322 | 27.1 | 6.9 | 77.2 | 59.4 | 644 |
| 0.18.0 | 323 | 27.5 | 6.9 | 77.2 | 59.4 | 645 |
| 0.17.0 | 35.6 | 26.5 | 8.9 | 77.2 | 59.4 | 636 |
| 0.16.0 | 71.9 | 29.1 | 8.9 | 77.2 | 59.4 | 670 |
| 0.15.0 | 71.9 | 29.1 | 9.9 | 77.2 | 59.4 | 670 |
| 0.14.0 | 72.1 | 29.1 | 9.9 | 77.2 | 59.4 | 870 |
| 0.13.0 | 72.9 | 29.9 | 9.9 | 77.2 | 59.4 | 870 |
| 0.12.0 | 73.3 | 29.9 | 9.9 | 77.2 | 59.4 | 871 |
| 0.11.0 | 76.8 | 30.9 | 10.0 | 82.8 | 59.4 | 872 |
| 0.10.0 | 81.4 | 30.2 | 12.0 | 82.8 | 59.4 | 12,443 |
| 0.9.0 | 82.3 | 30.2 | 12.0 | 82.8 | 59.4 | 12,444 |
| 0.8.0 | 83.4 | 30.2 | 12.0 | 82.8 | 59.4 | 12,445 |
| 0.7.0 | 84.7 | 31.2 | 12.0 | 82.8 | 59.4 | 12,504 |
| 0.6.0 | 86.1 | 32.1 | 32.3 | 82.8 | 60.3 | 12,504 |
<!-- /history -->

What the big steps were:

* 0.7.0, DTCM: the first cabinet of a chain lives there now (19 KB), which makes it faster.
* 0.11.0, SDRAM: the pool for the effects went from 3 to 14 MB, for ten delays in a preset instead of two. The stack went from 16 to 24 KB; a MIDI
  buffer moved out of the DTCM for it.
* 0.12.0, cached OCRAM and ITCM: the 48 kHz converter for NAM.
* 0.15.0, SDRAM: a backup on its way holds 200 KB more, the 99 new presets.
* 0.16.0, DTCM: 1 KB for the USB controller's list of 8 endpoints instead of 4.
* 0.17.0, flash for code: 36 KB for the new amps, drives, reverbs and gates: interpolated clipping stages, inlined where they are played. ITCM: 2.6 KB
  for the reverb, which works on four samples at once. Half of the room in the flash is gone; the next large change must save some first.
* 0.18.0, flash for code: the code for the SDRAM and the ITCM lies compressed, 594 KB in 336. That gives back more than the Effect builder took
  (its engine, 16 slots, his menus: about 35 KB). SDRAM: drives and amps share their stages and tables,
  which pays for the builder's code. ITCM: the 11 KB that this gave back hold those shared stages now.
* 0.20.0, flash for code: 31 new effects take 43 KB, about 1.4 KB each; SDRAM: 80 KB for the same code unpacked. Since then effects can be left out when the
  update file is made: without all amps but one and six other effects the code is 84 KB smaller. What that frees lies in the flash only; the SDRAM
  stays as it is, the places of the missing effects are just empty.
* 0.20.0, cached OCRAM: 33 KB for the second cabinet, the filters and the room of the first cabinet of a chain. ITCM: 6.5 KB for the code that plays them.
* 0.20.0, DTCM: 96 new bytes took 2 KB, because the USB's queue heads lie on a 2 KB boundary and left a hole before them. They are the first thing in `.bss` now
  (`linker/gp100_flexspi.ld`).
* 0.21.0, DTCM: 17 KB came back (the USB MIDI stream, the flash workspace and the fonts are in the SDRAM). SDRAM: 112 KB more are
  free although the tuner for all strings takes 193. ITCM: 6 KB, sound that fades instead of clicking.
* Every other release: 1 to 5 KB of the flash for code.

## Where something new can go

* **Code of an effect** needs the flash and the SDRAM, both once for all effects. The audio function of an amplifier is 3 to 4 KB. After
  0.17.0 the code for the SDRAM and the ITCM is compressed in the flash (`tools/pack_code.py`) and takes 54 % of its size there.
* **The state of an effect** (filters, delay lines) costs nothing until it is played: it comes out of the 14 MB pool, which belongs to the preset that
  plays. A delay takes 1.4 MB, half of all effects less than 50 KB. The pool holds nine delays and whatever else the power limit lets in.
* **Code that runs in every block** and is slow from the SDRAM can move to the ITCM (`.ram_function`, `linker/gp100_flexspi.ld`).
* **Data that every block reads** belongs into the DTCM (nearly full) or into the cached OCRAM.
* **Large buffers** go to the SDRAM. The two that could give some back are the looper's recording (15.3 MB) and the pool (14 MB).

<!-- newest -->
## What fills them (0.22.1)

**Flash for code**: the firmware itself, up to Valeton's drum samples. 480 of 719 KB used, **239 KB free**.

| KB | What | File |
| ---: | --- | --- |
| 416 | code for the SDRAM (623 KB) and the ITCM (114 KB), compressed |  |
| 49.1 | code that runs from the flash |  |
| 14.8 | everything smaller | |

**ITCM**: code that runs in every audio block. 114 of 128 KB used, **14.0 KB free**.

| KB | What | File |
| ---: | --- | --- |
| 19.4 | `effect_processor.c` |  |
| 9.7 | `nam_a2lite.c` |  |
| 8.9 | `audio_binding.c` |  |
| 8.5 | `room_reverb.c` |  |
| 5.8 | `oversample_block.c` |  |
| 5.4 | `cabinet_shape.c` |  |
| 3.8 | `usb_device_adapter.c` |  |
| 3.6 | `audio_output.c` |  |
| 3.3 | `usb_device_ehci.c` |  |
| 45.5 | everything smaller | |

**DTCM**: data of the audio engine, stack. 105 of 128 KB used, **22.8 KB free**.

| KB | What | File |
| ---: | --- | --- |
| 24.0 | stack |  |
| 19.1 | `s_firstCabinet`: the first cabinet of a chain | `audio_binding.c` |
| 7.3 | `s_weights`: NAM: the weights of the loaded capture | `nam.c` |
| 4.9 | `s_info` | `fx_slots.c` |
| 4.5 | `s_runtime` | `application.c` |
| 4.0 | heap |  |
| 3.9 | `s_eventQueue` | `control_input.c` |
| 2.7 | `s_rhythmPlayer` | `audio_binding.c` |
| 2.2 | `s_pendingPatch` | `audio_binding.c` |
| 32.6 | everything smaller | |

**OCRAM cached**: NAM's network. 148 of 192 KB used, **44.4 KB free**.

| KB | What | File |
| ---: | --- | --- |
| 115 | `s_core`: NAM: ring buffers and the 48 kHz converter | `nam.c` |
| 32.7 | `s_firstCabinetExtras` | `audio_binding.c` |

**OCRAM for DMA**: audio and USB buffers, no cache. 4.6 of 64.0 KB used, **59.4 KB free**.

| KB | What | File |
| ---: | --- | --- |
| 1.5 | `s_audioPlaybackPackets` | `usb_device_adapter.c` |
| 1.0 | `s_txSaiWords` | `audio_transport.c` |
| 1.0 | `s_rxSaiWords` | `audio_transport.c` |
| 1.1 | everything smaller | |

**SDRAM**: everything else. 32,121 of 32,768 KB used, **647 KB free**.

| KB | What | File |
| ---: | --- | --- |
| 15,676 | `s_looperStorage`: the looper's recording | `application.c` |
| 14,336 | effect state: pool for the effects of the current preset |  |
| 912 | `s_image`: a backup or restore of the user data on its way | `user_data_transfer.c` |
| 623 | code of the effects and the core: unpacked from the flash at the start; all effects, played or not |  |
| 193 | `s_strumPitch` | `application.c` |
| 85.0 | `s_monoOverdubBackup`: the looper's undo while overdubbing | `application.c` |
| 40.0 | `s_transferPixels`: a picture on its way to the panel | `display_transport.c` |
| 40.0 | `s_renderPixels`: the picture being drawn | `display_transport.c` |
| 40.0 | `s_packedPixels`: the picture the panel shows | `display_transport.c` |
| 175 | everything smaller | |
<!-- /newest -->

## The flash chip (8 MB)

From the sources; it changes only with `storage/flash_layout.h` and the stores. "Free" means that neither our firmware nor the update file uses it.

| From | KB | What | Written by |
| --- | ---: | --- | --- |
| `0x000000` | 512 | Valeton's bootloader and the updater that recovery starts. Never touched | nobody |
| `0x080000` | 719 | the firmware; the end is free (first column above) | update |
| `0x133DDC` | 589 | drum samples | update |
| `0x1C7414` | 19 | drum patterns (17 KB) | update |
| `0x1CBF00` | 0.1 | options and screen theme | update |
| `0x1CC000` | 1,024 | boot animation and presets that come with the update | update |
| `0x2CC000` | 335 | **free**, inside the update file | |
| `0x31FAEC` | 3,457 | **free**, outside the update file | |
| `0x680000` | 161 | Valeton's 40 cabinets | update |
| `0x6A8500` | 3 | **free** | |
| `0x6A9000` | 64 | user effects (effect builder), 16 of 4 KB | user data |
| `0x6B9000` | 28 | **free** | |
| `0x6C0000` | 44 | user amps (Snap Tone) | user data |
| `0x6CB000` | 80 | NAM captures, 10 of 8 KB | user data |
| `0x6DF000` | 4 | **free** | |
| `0x6E0000` | 84 | user cabinets, 20 of 4 KB | user data |
| `0x6F5000` | 44 | **free**, but a Factory Reset erases it | |
| `0x700000` | 200 | presets P101 to P198, like the others. Valeton's own presets are here before the first one is saved | user data |
| `0x732000` | 280 | **free**, but Valeton's app and the way back to Valeton's firmware write here | |
| `0x778000` | 76 | Valeton's old preset places, only read | |
| `0x78B000` | 200 | presets P1 to P100, every group twice so that a power cut loses nothing | user data |
| `0x7BD000` | 160 | **free**, but a Factory Reset erases it | |
| `0x7E5000` | 8 | order of the presets | user data |
| `0x7E7000` | 36 | settings | user data |
| `0x7F0000` | 36 | Valeton's old settings, only read | |
| `0x7F9000` | 20 | drum genre | user data |
| `0x7FE000` | 4 | calibration of the expression pedal | user data |
| `0x7FF000` | 4 | the pedal's own identity. Never erase | nobody |

The free areas need a yes before anything goes there: they are a change of the flash layout, and backups, Factory Reset and older versions have to
know about them.

## The processor

600 MHz, 870,748 cycles for a block of 64 samples (1.45 ms). A preset may be charged 76 units of 10,000 cycles (70 with USB audio in Auto mode); the rest
is for the engine. The charges are a table in `storage/patch_chain.c`.
Empty preset: the peak that `edit diag` shows on the pedal.

| Release | Empty preset | The most expensive effects, in units | Full presets at the limit |
| --- | --- | --- | --- |
| 0.21.0 | not measured again | NAM 37, HM-2 18, Foxx 16, Klon Centaur, JMP50 Jumped and Psyche 14; RE-201 12 instead of 15, Gated Reverb 8 instead of 13 | drums on, knobs moving: 76 without USB audio, 36 presets, no late block, load up to 86 %; 80, 30 presets, 1 in 1,641 moves; with USB audio 70, 35 presets, none, 76, 25 presets, 1 in 1,132 moves |
| 0.20.0 | 4.3 % | a cabinet 4, with all four filters +1, a second cabinet +1, the room +3 (measured alone and in chains of 4 and 6) | not measured again |
| 0.17.0 | not measured again | NAM 37, Psyche 16, Marshall JMP50 Jumped 16, EHX Big Muff '74 15; a reverb 4, a typical clean amp 8 instead of 10 | not measured again |
| 0.12.0 | 4.2 %, with USB audio 6.5 % | NAM 37, Klon Centaur 19, Psyche 16, Marshall JMP50 Jumped 16 | with USB audio: 12 random ones, peak 89.9 %, no late block |
