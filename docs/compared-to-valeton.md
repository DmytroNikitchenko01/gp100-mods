# What is better than in Valeton's firmware

A running list of everything OpenGP100 and this app do better than Valeton's own firmware and app: features, sound, speed, reliability.
It also says [what is worse](#what-valetons-firmware-does-better). Add a line here with every change a player would notice. What is still
to come is in [TODO.md](../TODO.md).

## How to read it

**Since** says who did it and when:

| Since | Meaning |
| --- | --- |
| OpenGP100 | in the firmware of its author, Aleksey Khristolyubov |
| 0.3 to 0.5.4 | added by [JonSnow1337/gp100-mods](https://github.com/JonSnow1337/gp100-mods) |
| 0.6.0 and later | added by [DmytroNikitchenko01/gp100-mods](https://github.com/DmytroNikitchenko01/gp100-mods), where the line names nobody else |

**What the numbers compare.** Valeton's firmware cannot be measured from inside: it has no load display and no access to its audio
blocks. So:

* *Features* are compared with Valeton's
  [manual for firmware V2.0](https://www.valeton.net/wpfd_file/gp-100_online-manual_en_firmware-v2-0-pdf/).
* *Sound and speed* are compared with **OpenGP100 0.5.4**, whose effects follow Valeton's algorithms ("the factory algorithm" in our
  commits). A flaw of 0.5.4 is therefore not always one of Valeton's firmware.
* "Measured" means on one pedal, or, where it says so, in an emulator that gives the pedal's output bit for bit, or in a render on the
  computer. What nobody measured is not given a number.

## At a glance

| | Valeton | Now |
| --- | --- | --- |
| Effects in a preset | 9 modules, one of each kind | up to 32, any kind, any order; the pedal's power is the limit |
| Presets of your own | 99 | 198 |
| Effect names | made up ("Penesas", "UK 50JP") | the gear they are modelled on ("Klon Centaur") |
| Your own amps | none | 10 NAM captures |
| Your own effects | none | 16, wired from blocks in the app |
| Cabinets | one, with a volume knob | two at once, in phase, with cuts, microphone, distance, stereo width and a room: [cabinets](cabinets.md) |
| Choice of effects | fixed | untick what you do not need, the memory it frees is shown at once |
| Output settings | one set | two: jacks and headphones, with left/right balance |
| Tuner | chromatic | needle or Peterson Strobe, capo, 12 tunings and two of your own; on the computer too |
| Looper and drums | separate | start, stop and keep time together |
| Load of the pedal | hidden | shown for every effect, and live |
| USB audio | the pedal resamples to the computer's clock | the pedal is the clock, nothing is resampled |
| App | Windows, macOS | Windows, Linux (macOS from source) |

## Sound

| What | How it got better | Measured | Since |
| --- | --- | --- | --- |
| Drives: less harshness on high notes | the points between two samples were spaced unevenly before the clipper, which folded overtones back into the audible range; now they are even | false tones at 2.5 kHz: Klon Centaur -38 → -60 dB, Tube Screamer -41 → -63 dB; 17 drives and the EP Booster improved (render) | 0.6.0 |
| Amps: the same | the same fix in 34 amps | worst false tone: Marshall JMP50 Jumped -21 → -30 dB, Soldano SLO-100 Crunch -30 → -44 dB (render) | 0.6.0 |
| Pitch in tune and steady | jumps by whole periods of the note instead of crossing two taps every 93 ms | 220 Hz up an octave: 18.5 cents flat → 0.0; false tones -30 → -75 dB; level wobble 0.8 → 0.02 dB (render) | 0.6.0 |
| Power chords and chords through Pitch | the jump fits the common period of all strings; a struck string is heard at once | 7 semitones down: energy beside the notes of power chords -7 → -26 dB, of chords -2 → -18; delay of an attack 13.5 → 1.6 ms on average, 17.7 → 3.2 at most (render, against 0.11.0) | 0.12.0 |
| Pitch Bend and Whammy | the same method; the ends of the pedal's travel are reached exactly | Pitch Bend up an octave: 25 cents flat → 0; power chord far cleaner (render) | 0.6.0 |
| Noise gates that do not flutter | they listen between 90 Hz and 5 kHz, close at half the level that opens them, and close as fast as the string dies: at once when it is muted, slowly when it fades. Same knobs, but presets with a gate sound a little different | made-up strings, no pedal yet: Gate 2 with Release at 0 opened and closed up to 370 times in a dying note → once; a muted chord is cut off after 213 to 273 → 35 to 44 ms (Gate 2 with Release at 0: 26 to 37 → 35 to 47); hum 3 dB above the threshold no longer comes through; Gate 1 loses 1.0 → 0.3 dB of the attack | 0.17.0 |
| Compressors that hold a note | Ross and C4: Sustain works from its first step and holds quiet notes up without making the usual ones quieter; low notes stay clean; the pick stands out by a few dB instead of up to 25; hiss between notes is not pulled up; stereo passes. Studio Comp: clean low notes too. Same knobs, but presets with a compressor sound different | on the computer: distortion of a 41 Hz note at Sustain 80: 2.2 % (C4 with a fast Attack 4.7 %) → under 0.01 %; a real riff with Sustain from 20 to 99: 5.5 dB quieter → the same within 0.2 dB | 0.17.0 |
| Poly Octaver plays an octave | two voices with a searched splice instead of sweeping taps, which gave a bundle of tones beside the note | A3: 49 and 19 cents flat → 0; false tones of held notes E2 to E5 -29…+58 → -55…-96 dB; attack 20 → 3 ms down, 11 → 8 up (render) | 0.17.0 |
| Touch Wah on low strings | its envelope no longer shakes with every half wave | false tones of the wet sound, low E: -30 → -57 dB (render) | 0.17.0 |
| Step Filter without clicks | each step glides over 3 ms | click above 5 kHz -52 → -75 dB (render) | 0.17.0 |
| High-gain amps without hash | 15 amps share one new clipping stage: the mean of the curve over each step instead of single points, one curve with a bias instead of two halves that meet in a corner | E6+B6 at default gain behind a Mesa 4x12, sound beside the notes: Peavey 5150 -34 → -57 dB, SLO-100 Lead -32 → -56, JCM800 -32 → -51; the 2nd harmonic of a dying note on the Dual Rectifier V: stuck at -17 → -53 dB; loudness of a riff within 0.15 dB (render) | 0.17.0 |
| Clean amps are clean | the clipping curve had a corner at zero, so soft notes stayed dirty; quiet signals were lost to rounding | distortion at -30 dBFS: Twin -54 → -79 dB, Tweed -55 → -81, Bassman -49 → -70; a riff 0.2 to 1.2 dB louder (render) | 0.17.0 |
| Clean and crunch amps at high Gain | the signal between two samples is interpolated instead of joined by lines, and each point is the mean of the curve: 14 amps | false tones of an E6 at Gain 85: AC30 Top Boost -28 → -58 dB, Twin -36 → -63, Tweed -38 → -77, Bassman -38 → -73, JTM45 -50 → -74; a riff within 0.1 dB (render); up to 4 units of processor less (pedal) | 0.17.0 |
| Supro Dual-Tone without hash and rumble | a smooth curve, interpolation, the tone stack in double | false tones of an E6 -41 → -92 dB; rumble under a 330 Hz sine -33 → -140 (render) | 0.17.0 |
| Ten more amps, second pass | the same for Powerball, JCM900, Rockerverb, Rectifier (modern), Savage, JCM800, JMP50, Mark IV, Maz 38 OD; the tone stack in double for F-2B and B-15 | false tones of an E6: Powerball -43 → -58 dB, JCM800 -53 → -61, JMP50 -53 → -64, F-2B -69 → -113, B-15 -58 → -89; a riff within 0.12 dB (render) | 0.17.0 |
| Demeter Tremulator pulses | it moved the sound from side to side, so in mono nothing was heard; the real one changes the volume | pulse of the mono sum at Depth 99: 0 → 40 dB (render) | 0.17.0 |
| Effects that switch on without a jump in level | a fixed factor at the output; the balance inside is as before | a riff at the defaults against bypass: Acoustic Sim -4.4 → -1.5 dB (chords +1), Auto Wah -6.1 → 0.0, Step Filter +4.9 → 0.0, CE-1 +3.1 → +0.6 (render) | 0.17.0 |
| Arion Tone, CE-1 Depth and Detune without steps | the knob glides instead of jumping once per block | beside a 500 Hz sine while the knob turns: -18 → -61 dB, -43 → -68, -48 → -68 (render) | 0.17.0 |
| Chords without extra tones | the power stage of the Twin and the AC30 followed the beat between the notes | tones nobody played: Twin -40 → -51 dB, AC30 -38 → -51 (render) | 0.17.0 |
| PRES on the JTM45 and the Bassman | it sat at 18.7 kHz, where a guitar has nothing; now 8.7 kHz. The JTM45 gets brighter at its default knobs too: +3 dB at 2 to 4 kHz | Bassman, PRES 0 to 99, 5 kHz: 1.2 → 12 dB (render) | 0.17.0 |
| Klon Centaur after its circuit | the clean path blends out as Gain goes up, as in the pedal; Valeton switched between a thin clean path (Gain 0 to 16) and the clipper (from 50) | riff at Gain 0 / 10 / 25 / 50: -15.7 / -15.7 / -1.1 / 11.6 dB → 3.0 / 7.7 / 8.9 / 11.6; within 1.2 dB of the circuit from 441 to 4410 Hz (render) | 0.17.0 |
| Blues Driver on soft notes | the first stage had half its gain near silence | distortion at -40 dBFS: -40 → -95 dB; soft notes 5.6 dB louder, a riff 1.3 (render) | 0.17.0 |
| Drives cleaner on high notes | better interpolation and the mean of the clipped line instead of points: Tube Screamer, TS-808, SD-1, OD-1, Zendrive, DS-1, Distortion+; the RAT's slew limiter no longer starts anew in every sample | 1310 Hz at Gain 99: DS-1 -33 → -62 dB, TS-808 -58 → -77; RAT, high E, Gain 50: -35 → -54 (render) | 0.17.0 |
| Distortions cleaner on high notes | a smooth curve instead of one with corners, its mean along the line between two samples, four times the points: Tube Driver, Guv'nor, Crunch Box, ODB-3, Fuzz Face, Flex OD; the clean path of the ODB-3 and the Flex OD arrives together with the distorted one | false tones of an E6 at Gain 50: Tube Driver -38 → -64 dB, Crunch Box -49 → -71, ODB-3 -34 → -63, Fuzz Face -44 → -79, Flex OD -49 → -77; Guv'nor at Gain 99 -34 → -60; a riff within 0.3 dB (render) | 0.17.0 |
| Fortin Grind from Gain 0 on | the first fifth of the knob did nothing | a riff at Gain 0 / 10 / 20 / 30 / 50: -2.2 / -0.4 / 1.4 / 3.2 / 6.8 dB (render) | 0.17.0 |
| Big Muff, Tube Screamers: Tone over the whole knob | the Muff read only 25 of 64 steps of its table; the Screamers' Tone hardly moved in the middle. Big Muff presets with Tone above 50 change | Muff at Tone 99, 3 kHz against 200 Hz: -24 → -5 dB (render) | 0.17.0 |
| Reverbs with a smooth tail | all-passes in front of and inside the network, lines that move a little, one decay for all lines | echo density after 100 ms (1 = smooth): Hall 0.17 → 0.71, Spring 0.13 → 0.95, Room 0.22 → 0.77; ringing (noise = 8.8 dB): Hall 27 → 16, Mod Verb 33 → 12, Room at Decay 50 14 → 15.5, at 90 20 → 16 (render) | 0.17.0 |
| Pre Delay that is one | Room, Hall, Church, Mod Verb, Shimmer: the whole reverb begins later, so the note stays clear. Valeton's knob only adds a second copy | the reverb begins after 2 / 53 / 103 ms in Room at 0 / 50 / 100, before always at once; Hall 52 / 102 / 152, before always 53 (computed) | 0.21.0 |
| Delays: repeats that stay clear | Time is a whole number of samples; at 505 or 333 ms every repeat went through a low pass | above 6 kHz each repeat lost 1.7 to 2.4 dB → 0 (render) | 0.17.0 |
| Tape echoes like tape | Tube Tape Echo and Slapback: darker with every repeat, soft saturation. Solid-State Tape Echo no longer blows up at FdBk 99, and FdBk no longer sets the level of the first echo | peak at FdBk 99, 20 ms: 9e17 → 0.4 (render) | 0.17.0 |
| Stereo through delays and modulations | most took the left input only; Ping Pong swapped the sides | the same for mono (render) | 0.17.0 |
| Rotary Speaker, AD900 as loud as the rest | the Rotary added both inputs; the AD900 was louder with Mix at 0 | on a riff +5.3 → -0.7 dB; +2.5 → 0 (render) | 0.17.0 |
| Bias Trem without ticks | the edges take 3 to 12 ms, set by Bias, instead of a jump | above 2 kHz on a 110 Hz note: -54 → -101 dB (render) | 0.17.0 |
| Cabinets equally loud | each of the 40 has a trim. Presets change by up to 5 dB | a riff and chords through six amps: 8.8 dB apart on average → 0 (one amp alone: 0.8 dB rms, 4.5 at worst) (computed) | 0.17.0 |
| Famous cabinets the 40 lack | | 13 come with the app, 10 for guitar and 3 for bass: Vox AC30, Fender Tweed Deluxe, Deluxe Reverb and Vibroverb, Marshall with G12H-30 and G12-65, Mesa Rectifier, Ampeg B-15 and others. Computed from the speaker makers' curves, not recorded: about 3 dB (rms over thirds) from a recording, as far as two recordings of such a cabinet are from each other. The author of this fork played through them and found them good | 0.21.0.1 |
| Cabinets equally loud for every amp | the trims come from seven amps now, among them those with little middle. Presets change by at most 1.5 dB | the same riff through 40 cabinets behind seven amps: 1.31 → 0.95 dB rms apart, worst 7.3 → 5.8, pairs more than 2 dB apart 11 → 5 % (computed) | 0.21.0 |
| The first note after a preset change | the cabinet took its level at once instead of climbing for 0.36 s | first 150 ms through TS-808, JCM800 and a cabinet: 12 dB too quiet → 0 (render) | 0.17.0 |
| Volume swells without buzz | volume pedal, preset level and MASTER move in a line instead of steps of 1.5 ms | noise in the quiet part of a 2 s swell: pedal -54 → -71 dB, MASTER -42 → -55 (render) | 0.17.0 |
| A limiter that keeps low notes clean | the gain waits for the next half wave before it rises | 41 Hz, 14 dB over the threshold, Release 120: 2.9 % distortion → 0 (render) | 0.17.0 |
| Tape Saturation without a hole | the dry sound waits for the wet one instead of cancelling it | 4 kHz at Mix 50: -6.7 → +2.2 dB (render) | 0.17.0 |
| The Mesa EQ's bass slider | peaks at 88 Hz as in the schematic of the real Mark IV (its label says 80); Valeton had 31 Hz, below the lowest string. The other bands stay: they are where the real amp has them, not where its labels say | | 0.17.0 |
| Knobs that go one step per click | the speed of turning no longer matters; delay times and frequencies go in round steps of a few per cent, so 20 to 4000 ms takes under 300 clicks | | 0.17.0 |
| No clicks when an effect is switched | effects fade over 2.9 ms instead of jumping | before: clicks up to +61 dB over the steady signal | 0.6.0 |
| Knobs without steps | gain, tone and volume glide in drives, amps, wahs, EQs, cabinets, limiters | step noise: Klon Centaur volume -7 dB, Boss ODB-3 bass -14 dB (render) | 0.6.0 |
| Modulation keeps its phase | changing Rate or tempo no longer makes the pitch jump | Boss VB-2 Vibrato, 0.5 → 5 Hz: a jump of 145 cents → 42, its normal swing (render) | 0.6.0 |
| Stereo stays stereo | gates, EQs and Detune no longer turn a stereo signal into mono | bit-identical for mono input | 0.6.0 |
| Four drives without DC | the asymmetric clippers shifted the zero line | -29…-33 dB → below -140 dB (render) | 0.6.0 |
| Echoes that do not run away | Maxon AD900 Delay and Ping Pong stay stable at every feedback setting | before: up to +8.5 dBFS | 0.6.0 |
| Knobs do what they say | Auto Wah Rate, the Sync switches of Sweep Echo, the speed of the choruses and the Demeter Tremulator, Whammy range, reverb Decay 0, 1 and 100 | | 0.6.0 |
| NAM captures sound as they were made | the network runs at 48.1 kHz, where captures are trained, instead of 44.1, where everything sat 8 % too low; 0.58 ms more delay | seven real captures against a true 48 kHz run, largest difference in a third of an octave (those within 40 dB of the loudest): 7.4 → 0.4 dB (render); 37 of 76 units instead of 35 (pedal) | 0.12.0 |
| Hard picks do not crack | samples above full scale became noise after the volume pedal | | 0.5.4 |
| Finer master volume (option) | steps that suit the ear, 20 is about as loud as the old 2 | | 0.3 |
| Output limiter | on the final mix, with threshold and ceiling | | OpenGP100 |

## Speed

The pedal has 1.45 ms for each block of 64 samples. A chain that needs longer crackles.

| What | Before (0.5.4) | Now | Since |
| --- | --- | --- | --- |
| All 130 effect algorithms together (emulator) | 116.8 million instructions | 60.4 million: 48 % less | 0.6.0, 0.7.0 |
| Empty chain | 9.3 % of a block | 4.1 % | 0.6.0 |
| Heaviest chain the limits allow, knobs turning | peak 104.8 %, 5,891 late blocks in 75 s | peak 80 %, none late | 0.6.0 |
| A typical amp | 16 of 76 units | 10 | 0.6.0 |
| A typical drive | 13 units | 8 | 0.6.0 |
| A typical reverb | 6 units | 4 | 0.6.0 |
| First cabinet | 17 units | 4 (each further one 14) | 0.7.0 |
| The pedal goes on answering while the computer plays to it | on Windows it stopped within a second, until the cable was unplugged (0.15.0) | 201 streams and 30,876 MIDI questions in 3 minutes, none lost | 0.16.0 |
| The same beside a USB device with the pedal's own endpoint numbers | MIDI gone after 8 questions, until the cable was unplugged | 11,748 questions in 82 streams, none lost (provoked on purpose, 70 s) | 0.19.0 |
| Recording with effects over USB: what the pedal keeps in reserve | | as much as the preset needs: 31 frames for one at 34 %, was 72 for all (0.9 ms) | 0.14.0 |
| Effects with USB audio running (Auto) | 45 units | 70 | 0.21.0 |
| Preset change | the screen was drawn first | the sound comes first: about 27 ms less silence | 0.6.0 |
| Screen | 33 ms for every change | only what changed: 6 to 15 ms for the tuner | 0.8.0 |
| The longest a press waits for the screen | 33 ms, a whole picture | 2.4 ms while a knob turns (measured): the picture goes out in eight strips, and the controls are looked at in between | 0.20.0 |
| Preset changes that make the sound skip | 7 to 9 in 198 (0.19.0) | 0 in 396, 0.12 and 0.25 s apart | 0.20.0 |
| The hole in the sound at a preset change | not measured | 19 ms → 4 (0.20.0 → now; time below half of the level, a tone through two presets of 7 blocks, USB recording); with NAM 66 to 75 → 5 to 8 | 0.21.0 |
| Looper and drums at a preset change | not measured | they play on: not one sample differs (host; a loop played before the effects goes through the change with the guitar) | 0.21.0 |
| Knobs and switches without clicks | not measured | drives, amps, EQ, pitch: groups with a step over 30 dB above the steady sound 113 → 22 of all knobs; modulation, delay, reverb, user effects: 354 → 150 cases (host) | 0.21.0 |
| Drawing for a knob step | 1.16 million instructions | 0.19 million; steps that wait are heard first and drawn once (emulator, against 0.11.0) | 0.12.0 |

The second and third row compare with 0.5.4 plus the first two speed-ups (its own numbers are higher). The units are what the pedal charges an
effect; 76 make a full chain.

Most of it came from code that gives the same output, bit for bit: histories in rings instead of shifting them for every sample, math
of a resting knob done once, hot code and data in the processor's fast memory. The table in
[`firmware/opengp100/README.md`](../firmware/opengp100/README.md) has every change with its file.

## The pedal

| What | Valeton | Now | Since |
| --- | --- | --- | --- |
| Signal chain | nine modules, each once, order free | any effect anywhere, the same one twice, two amps, two cabinets | OpenGP100 |
| Length of a preset | 9 | as many as the power allows, at most 32 (8 until 0.10.0). On the pedal: 16 random presets of 10 to 18 effects at the limit, half of them with USB audio, not one late block while knobs and switches moved | 0.11.0 |
| Presets of your own | 99, and 99 of Valeton's | 198: P100 to P198 are stored where Valeton keeps its own. On the pedal: 99 new ones saved (84 ms each), read back, reordered, kept by an update and by a way to 0.14.0 and back | 0.15.0 |
| Real names | hints in the manual only | on the pedal and in the app; the old names still find them | 0.11.0 |
| New effects | | Studio Comp, Limiter, EHX Big Muff '74, Analog Octaver, EHX Bassballs, MXR M82 Envelope, Vocal Wah, Rotary Speaker, Psyche delay: [new effects](new-effects.md) | OpenGP100, 0.5.4 |
| 31 more effects | | Drives after the Bluesbreaker, OCD, Rangemaster, HM-2, MT-2 and Tone Machine, Mu-Tron III, Talk Box, harmonies in a key, a synth, RE-201, Memory Man, Small Stone, Electric Mistress, Dimension D, Freeze and more: [new effects](new-effects.md). Load of each measured on the pedal: 2 to 19 of its 76 units. Not yet played by a person | 0.20.0 |
| Which effects are on the pedal | all | your choice when the update file is made. On the pedal: with 51 of 201 left out it starts, the presets stay, and a block without its effect passes the sound on | 0.20.0 |
| NAM captures | | ten slots for real amps recorded by others or you: [NAM](nam.md) | 0.5.0 |
| Two cabinets in one | | the second one is put in phase and made as loud as the first; Blend, Spread. 1,600 pairs through six amps: bands more than 6 dB down from cancelling 10.9 % (just added) → 0.4 %; loudness 0.8 dB rms from the first alone (render) | 0.20.0 |
| A cabinet that can be shaped | VOL | also Low Cut, Hi Cut, Mic, Distance, Room. How near one cabinet gets to each of the 39 others, thirds from 80 Hz to 8 kHz, median: 2.1 dB by choosing → 1.4 dB with the knobs and a second one (computed) | 0.20.0 |
| Your own cabinets | through Valeton's app | 20 slots, any sample rate, with names: [cab IRs](user-irs.md) | 0.5.0 |
| Effect list | | plays the effect while you scroll; Remove has an undo | 0.3 |
| Help | | on the pedal: hold GLOBAL | 0.3 |
| Tuner | chromatic, 435 to 445 Hz | also 12 tunings; the note shows 33 to 56 ms after the pick (89 ms for a low B) and is exact to 0.25 cents | 0.5.2, 0.8.0 |
| Peterson Strobe, capo, own tunings | | bars that stand still when the string is in tune, a capo up to fret 12, two tunings of your own with 4 to 7 strings. Tested with computed tones and on a guitar | 0.20.0 |
| Expression pedal | three knobs | three knobs too, one until 0.19.0. On the pedal: three level knobs moved alone −4.3, −3.0 and −1.9 dB, together −9.3 | 0.20.0 |
| Looper with drums | separate | count-in, loop starts the drums, stays in time with them | 0.5.2, 0.5.3 |
| Undo in the looper | | takes the last overdub away and brings it back, from the computer. For loops up to about 22 s behind the effects and 45 s in front of them | 0.21.0 |
| Tuner for all strings at once | | strum, and six bars say which string is off. On the pedal, with strums mixed by the computer: the same answer as the computer's own to 0.1 to 0.3 cents. Not yet tried on a guitar | 0.21.0 |
| A count-in that is heard | | build option: the bell on every beat, about 10 dB more audible than the hi-hat with the kit of the app (computed) | 0.21.0 |
| Drums that are not Valeton's | one kit | 11 free kits to choose from in the builder, or a kit mixed from them or from your own WAV files (from the author's 0.6) | 0.22.0 |
| Count-in sounds | one | several sounds and a volume of its own (from the author's 0.6) | 0.22.0 |
| Momentary footswitches | | the effects switch while the foot is down (from the author's 0.6) | 0.22.0 |
| No looper, no drum machine | | build options for those who never use them. They free no memory for effects | 0.21.0 |
| Memory of short delays | 4 s for each | Slapback takes 106 KB instead of 1.4 MB, Sweet Echo and 999 Echo half | 0.21.0 |
| Drum sounds | Valeton's | a sampled acoustic kit, or Valeton's: [drums](drums.md) | 0.3 |
| Tempo | per preset | also one BPM for everything | 0.5.4 |
| Headphones | same settings as the jacks | own volume, balance, cabinet, sources and Global EQ; hold EXIT to switch | 0.8.0 |
| Left/right balance | | up to 20 dB in steps of 0.5 | 0.7.0 |
| Outputs | FX | left and right each: effects with drums, effects, or drums | OpenGP100 |
| Presets | | can be reordered; knobs can be locked; a warning before edits are lost | OpenGP100, 0.3 to 0.5 |
| Look | | eight color themes, your own boot animation | 0.8.0, 0.3 |

The headphones and the jacks share one converter, so only one set of output settings can play at a time.

## With a computer

| What | Before | Now | Since |
| --- | --- | --- | --- |
| Clock | the pedal follows the computer and resamples, which dulls the treble a little | the pedal is the clock; what the computer sends arrives bit for bit (100 % of the test bursts, before 23 %) | 0.7.0 |
| Round trip, effects included, 128 x 2 | 15.3 to 16.3 ms | 5.7 to 6.0 ms | 0.7.0 |
| Round trip, dry guitar for an amp program | the same | 3.6 to 4.0 ms; 2.4 ms with 32-frame periods | 0.8.0 |
| Knob turned while the computer plays | the sound broke up (33 late blocks in 6 s) | none | 0.9.0 |
| The pedal on the computer's headphones | | one switch in the app (Linux) | 0.10.0 |
| Short delay in the headphones while other music plays (Linux) | | the app offers it with one click: 8.6 ms instead of 19.9 | 0.21.0 |
| The same on Windows, with Discord and all other sound | | about 16 ms in the computer instead of 30 (2026-12-25; 14 without sharing the pedal's recording): **Fast** in the app | 0.19.0 |

Linux, without the program's own buffer, which adds 5.8 ms at 128 x 2. Windows and macOS were not measured.
[Playing through a computer](usb-audio.md) has the settings and the whole way.

## The app

| What | Why it is better | Since |
| --- | --- | --- |
| Everything in one program | builds the firmware, installs it, backs up, edits presets | 0.3 to 0.4 |
| Runs on Linux | Valeton's app is for Windows and macOS only | 0.4.0 |
| Live editor | knobs, order, bypass, footswitches, expression; heard at once, stored only on Save | 0.4.0 |
| Pedal power | what each effect uses, what the chain uses, and a live graph of the load | 0.5.0 |
| Find an effect | search by the real name, the brand or Valeton's old name; filter by group and by what still fits; sort by name or power | 0.11.0 |
| Long presets | the chain scrolls, and says why nothing more fits | 0.11.0 |
| Groups in the order of a chain | the effect list goes from Dynamics to Reverb as the signal usually does | 0.12.0 |
| Delete a preset | right click on it; the preset that plays goes on playing | 0.12.0 |
| Several presets at once | choose with Ctrl or Shift: delete, copy to empty slots, save to files, favorite, tags; a slot that only looks empty is never written over | 0.17.0 |
| Follows the pedal | a knob, name or preset changed on the pedal shows up within a second | 0.8.0 |
| Copy effects | one or several, with every setting, footswitch and the expression pedal, into another preset: Ctrl+C, Ctrl+V; what does not fit changes nothing | 0.15.0 |
| Presets as files | save one to keep or share; open one, also Valeton's .prst, and it plays at once without being stored | 0.15.0 |
| Undo and redo | every change of a preset, up to 200 steps: Ctrl+Z, Ctrl+Shift+Z; only what differs is sent, so the rest goes on sounding; Discard can be undone too | 0.15.0 |
| What is new | a list by version, for the app and the pedal; opens once after an update | 0.15.0 |
| Compare (A/B) | one button plays the preset as it is saved, then your changes again; nothing is lost. While the saved one plays, two buttons say what happens: keep the saved one, or back to your changes. The button stays under the mouse, and only the differences are sent, so the effects do not start anew | 0.15.0, the buttons 0.17.0, without a restart 0.20.0 |
| Metronome and drums on every page | one line in the bar below the page: Space or Ctrl+M plays; clicks with accents, or the pedal's 90 rhythms; the preset's tempo or your own, tap; goes on through other presets and A/B; heard where the guitar is heard, on the computer too | 0.17.0, on every page 0.19.0 |
| Sound controls below every page | metronome, tuner, the last minutes, all volumes and the sound on the computer in one bar; it gets shorter in a narrow window and hides nothing | 0.19.0 |
| Home page | what the app can do, the last preset, exercise and effect of your own, and the pedal's state; a pedal without OpenGP100 gets the button that installs it | 0.19.0 |
| Tooltips | stand beside the control, let clicks through, go when the mouse moves on, and do not come back for what you used already. They come 0.6 to 0.7 s after the mouse stopped, before 0.20.0 after 1.6 s | 0.17.0, sooner 0.20.0 |
| Favorites and tags | mark presets and show only those; kept in the app, they follow a preset that was moved on the pedal | 0.15.0 |
| Nothing lost by accident | asks before unsaved edits go; Undo brings a removed effect back with its settings | 0.8.0 |
| Output window | everything for jacks and headphones, Global EQ included | 0.9.0 |
| Effects by genre, and their stories | ten genres narrow amps, cabinets and drives; the window says what each sounds like, and for 175 effects who played it, up to five names with songs and albums, or where that kind of sound is heard; for 134 what it is known for. Each fact has its source in the data. The search finds players and albums too | 0.21.0, most of the names 0.21.0.1 |
| The most used effects first | in every group the effects guitarists use most stand at the top, the rare ones at the bottom; by name or by power if you like | 0.21.0.1 |
| Effects as a list or as tiles | with the picture of each; the app remembers which you like | 0.21.0.1 |
| One way to search everywhere | effects, presets, songs, blocks: the same field, Ctrl+F goes to it, Esc clears it. It understands slips, Russian words and the wrong keyboard layout, and shows the best match first | 0.21.0.1 |
| Each cabinet once | two pairs of Valeton's 40 are one recording under two names; the app offers one of each and says so. Presets keep what they have | 0.21.0.1 |
| The last minutes, cut to the good moment | the app remembers the last 2 to 30 minutes of playing without the pauses; a window shows the sound and which preset was played when, plays a piece and saves it as WAV, with the dry guitar beside it if the pedal sends it | 0.17.0, the window 0.21.0.1 |
| Panels as wide as you like | drag the line beside the presets, the blocks and knobs of the Effect builder, the scales, the instruments of a song, the story of an effect; remembered, a double-click puts it back | 0.21.0.1 |
| Several ready-made cabinets at once | Shift, Ctrl and Ctrl+A, as in any list of files | 0.21.0.1 |
| A new effect where you are | the "+" puts it behind the effect chosen in the chain, and the window opens in the group you were in last time | 0.22.0 |
| The app follows the pedal | a footswitch, a knob or an effect changed on the pedal shows in the Editor within about 0.2 s (simulated pedal), up to 1 s before, 1.5 s after an edit in the app | 0.22.0 |
| Turned back is not changed | a knob, an effect or the level put back to where it was: the pedal and the Editor both know that nothing is left to save, and neither asks | 0.22.0 |
| Your playing divided into takes | the window that cuts the last minutes shows a box for what was played between two pauses of 2 s or more; a click chooses it | 0.22.0 |
| Tuner window | big note, needle, strings of the tuning, and which way to turn the peg | 0.10.0 |
| Your presets come along | converts Valeton's `.prst` files; one bad preset no longer rejects the whole file | 0.3, 0.8.0 |
| Your own sounds | loads `.nam` captures and `.wav` cabinets, and refuses what the pedal could not play | 0.5.0, 0.6.0 |
| Your own look | screen theme, boot animation from a picture, GIF or video | 0.3, 0.8.0 |
| Backup | presets, settings, cabinets, amps and calibration in one file | 0.3.3 |
| The Global menu on the computer | recording dry or with effects, levels, footswitches, tempo, limiter: changed at once, kept by the pedal | 0.13.0 |
| The expression pedal on the screen | the knob it moves turns in the Editor while the foot moves, a dot shows the preset's own value, and the box says whether the pedal moves the knob or the volume now | 0.22.0 |
| Hard press on the expression pedal's toe | every press switches between volume and knob; before 0.22.0 the pedal had to go back below the calibrated toe between two presses | 0.22.0 |
| Footswitch and expression pedal modes on the screen | under the signal chain: what the footswitches do (presets, effects, momentary) and what the expression pedal moves, both follow the pedal and can be changed there | 0.22.0 |
| The pedal tells the app what you do on it | a footswitch or a knob shows on the screen as soon as the pedal says so, without the app asking all the time | 0.22.0 |
| Play along to tabs | Guitar Pro and MusicXML: notes and tab, all instruments, any speed, a part repeated | 0.13.0 |
| MIDI files as tabs | places on the neck by the least movement of the hand, tuning chosen by the lowest note. A made-up song with triplets, 7/8 and tempo changes: every note within 2 ms of the file | 0.21.0 |
| Volumes always at hand | guitar and music, on every page; and how long a note takes from the string to the computer's output | 0.13.0 |
| Tabs like a player of their own | map of the song with its sections, repeat a section with a double click, 5% faster every round, mute your own part, volumes per instrument, keys for everything; distorted songs are played by a recorded band: two guitars per track through amplifiers, a real bass and a metal drum kit | 0.13.0 |
| Play over chords | choose a key, a scale and a progression: the chords go round without a gap, the notes of the chord that sounds are bright on the neck, nothing is marked | 0.21.0 |
| A slapped bass sounds slapped | in songs with distorted guitars it went through the driven amplifier of the other basses and buzzed | 0.15.0 |
| See the sound | the frequencies behind all effects, live beside the knobs, with zones, a hint about what stands out, and a held curve to compare settings and presets; Linux | 0.13.0 |
| Marks your playing | tells right, wrong, missed, early and late notes and chords, and says so when it could not hear them. On 144 made-up performances: no right note called wrong, no wrong note called right | 0.13.0 |
| Marks high-gain playing too | the app takes the guitar from before the effects while it marks, and knows the preset's Pitch Shifter. A song of 576 strokes, played right by the computer through a high-gain preset: 576 right, before 96 right and 235 called missed; of 61 wrong strokes 61 found. Not yet tried by a player | 0.15.0 |
| Fretboard, scales, chords | for 4 to 9 strings and any tuning, also what you play now | 0.13.0 |
| All of this on Windows | listening to the pedal on the computer, practice, marking, tabs through the pedal and the frequency display, which were for Linux only. About 30 ms on the computer's side with a USB headset; practice and tabs were measured at the pedal's output, not yet played to by a guitarist | 0.16.0 |
| The pedal's sound on the computer (Linux) | about 12 ms on the computer's side (9 in 0.14.0, but browsers could break up), 6 to 10 with Shortest delay, was 15 (20, was 23, while other music plays); a busy moment no longer makes it longer for good | 0.14.0 |
| Buffers of the sound on the computer | drawn as they are, chosen by the app or by hand | 0.15.0 |
| Remember my playing | the last 5 minutes you played, pauses left out, can be saved as WAV files afterwards; with one USB side on Dry the dry guitar too. Linux and Windows | 0.17.0 |
| Effect builder | blocks wired into an effect of your own: 28 examples, a riff to hear it on, one click into a slot of the pedal; by JonSnow1337 | 0.18.0 |
| A riff that repeats while you turn knobs | play it once, the computer plays it through the pedal's effects again and again, as loud as you played it. Needs firmware 0.17.0: a switch that puts the computer in place of the guitar, for ten seconds at a time, so the guitar always comes back. Tested on a pretended pedal, not yet on a real one | 0.17.0 |
| Presets equally loud | choose presets with Ctrl or Shift, right click, *Equal loudness*: the same riff plays through each one as it is saved, its loudness is measured like in broadcasting (BS.1770) and the preset's level follows. You see the numbers before anything is saved. Where the level is at its end, volume knobs of the effects go on (0.19.0): 67 effects have one that changes nothing but the volume, measured for each, and one is used if nothing behind it hears the difference. All others (a compressor or a drive before the amp, the Master of an amp) are tried on the pedal and kept only if no third of an octave and no dynamics change by more than 1 dB | 0.17.0 |
| The expression pedal leaves the volume alone | one click for a preset, for swells and for a pedal that only turns a knob; it was VOL Range 99 to 99 in Global > EXP Setting, in every preset. Such a preset is at full volume at once, also with the heel down | 0.19.0 |
| The presets of an update file as a list | drag them into order, take single ones out, see how many of the 99 places are used; the bar of the memory counts them together with the boot animation and says what is too much before the file is made | 0.20.0 |
| Your own cabinets as loud as the built-in ones | matched by loudness instead of by their peak. 40 built-in ones, taken out and imported again: 26 within 1 dB, the worst that was too loud 5.2 dB → 0; 14 with a sharp peak stay 1.1 to 3.6 dB quieter | 0.20.0 |
| Which version the pedal has | beside the version in the file, before the install | 0.20.0 |
| Calibrate the expression pedal | on the computer in three steps, with the position as a bar; nothing is saved unless each step went further than the one before | 0.20.0 |
| The Looper on the computer | record, overdub, stop, clear, volumes, before or after the effects, sync, count-in, drums; the footswitches work beside it | 0.20.0 |
| Presets into another order | drag them, one or several chosen with Ctrl or Shift, or Alt with the arrow keys; stars, tags and the preset that plays go along, and nothing is written but the order | 0.20.0 |
| Several NAM captures or cabinets at once | choose many files, they go into the free slots one by one; the folder is remembered | 0.21.0 |
| The cabinet's cuts in the frequencies | a line at Low Cut and Hi Cut, with the hertz the knob shows. Measured with noise: knob and picture agree within 0.1 dB at the cut | 0.20.0 |
| Factory reset, volume before the effects, drums at the preset's tempo | also on the computer; the reset offers a backup first | 0.20.0 |
| The guitar's level below its volume | a bar with a lamp for cut-off tops, on every page. Korn with the pedal down, 5.4 s of a riff: the lamp in 86 of 105 parts, with the pedal at a third in none | 0.20.0 |
| Headphones that got stuck (Windows) | after a busy moment the fast output could go on slowly for good, a loud crackle until it was switched off and on; it is opened anew now, and takes the usual way if that does not help | 0.20.0 |
| Bends and vibrato | the pitch of the string as a line, how many cents a bend is off, how fast, wide and even a vibrato is. On made-up strings: bends within 0.3 cents, the width of a vibrato within 2 % in half of the cases, 19 % at worst. Not yet tried by a player | 0.17.0 |
| Exercises | computed for your tuning, with metronome, marks and a record of your progress | 0.13.0 |
| Six color themes, English and Russian | changed in the running app; the language with the next start | 0.13.0 |

## Reliability

| What went wrong in 0.5.4 or later | Now | Since |
| --- | --- | --- |
| One refused transfer to the screen at start left the pedal dark and silent | tried again; the sound starts anyway | 0.8.0 |
| After erasing the user data the pedal stayed dark until it was unplugged | it starts again by itself | 0.10.0 |
| The install stopped on the way into recovery mode | it carries on | 0.6.0 |
| The Editor could take the port away from a running install | the install has the pedal for itself | 0.8.0 |
| After a broken install only the same file was accepted | another one can follow | 0.8.0 |
| "Failed", although the pedal already ran the new firmware | it looks first | 0.9.0 |
| The app sometimes crashed in the background (3 of 24 test runs) | 0 of 24 | 0.8.0 |
| A video as boot animation never worked, a big GIF took 1.7 GB of memory | works, 38 MB | 0.8.0 |
| A user effect replaced while it plays could write over the memory of the next one | the old one plays on until the chain has its memory anew | 0.18.0 |
| Values with a decimal point were blank on the pedal's screen (Rate in Hz, Ratio of Studio Comp, knobs of a user effect) | the firmware has a number printer of its own | 0.18.0 |
| Damaged code in the flash ran | a check at every start; if it is wrong the pedal goes into the update mode | 0.18.0 |

Every release runs about 240 tests of the C code and 1,600 of the app. Ten of the C tests need Valeton's data and do not run here.

## What Valeton's firmware does better

* **Valeton's app works with it.** With OpenGP100 it only shows "Device Connected".
* **99 factory presets.** OpenGP100 comes without them, their place holds 99 more of your own; put your own `.prst` presets into the file you build.
* **It is the manufacturer's.** OpenGP100 is unofficial, and flashing always carries a risk: [recovery](recovery.md).
* **Tested by many.** This fork's firmware was tested on one pedal, on Linux.

## Adding a line

Name what a player notices, not the code. Give the number with what it was measured against, or leave the cell empty. Put the version it
ships in under **Since**. If something got worse, it belongs in the section above.
