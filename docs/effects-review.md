# Which effects have been gone through

Every effect against Valeton's firmware: what is rewritten, what is fixed, what is left. Made by `python3 .agent-kit/tools/effects_ledger.py --write` from [`effects-review.json`](effects-review.json): change that file, not this one. Numbers and measurements are in [compared-to-valeton.md](compared-to-valeton.md).

written anew: 51, fixed: 140, checked, fine: 11.

## Pre FX

| | Effect | State | What was done | Open |
| --- | --- | --- | --- | --- |
| 0:0 | Ross Compressor | **written anew** | 0.17.0: level detector, knee, make-up, Sustain over its whole range |  |
| 0:1 | Keeley C4 Compressor | **written anew** | 0.17.0: level detector, knee, make-up, Sustain over its whole range |  |
| 0:2 | Xotic EP Booster | fixed | 0.17.0: Gain glides; 0.21.0: knobs turn without clicks |  |
| 0:3 | Fortin Grind | fixed | 0.17.0: Gain works from 0 on (it was dead up to 20) |  |
| 0:4 | Acoustic Sim | fixed | 0.17.0: right input counts, as loud as bypass; 0.21.0: knobs turn without clicks |  |
| 0:5 | Touch Wah | fixed | 0.17.0: no rattle on low strings, knobs glide, right input counts |  |
| 0:6 | Auto Wah | fixed | 0.17.0: right input counts, as loud as bypass; 0.21.0: knobs turn without clicks |  |
| 0:7 | Vox V846 Wah | fixed | 0.17.0: right input counts; travel, level and fast moves checked |  |
| 0:8 | Dunlop Cry Baby | fixed | 0.17.0: right input counts; travel, level and fast moves checked |  |
| 0:9 | Poly Octaver | **written anew** | 0.17.0: a real octave, in tune, without the blur, faster |  |
| 0:10 | Pitch Shifter | **written anew** | 0.6.0, 0.12.0: pitch-synchronous splicing, chords in tune; 0.21.0: knobs turn without clicks |  |
| 0:11 | Pitch Bend | **written anew** | 0.6.0, 0.12.0: pitch-synchronous splicing, chords in tune; 0.21.0: knobs turn without clicks |  |
| 0:12 | DigiTech Whammy | **written anew** | 0.6.0, 0.12.0: pitch-synchronous splicing, chords in tune; 0.21.0: knobs turn without clicks |  |
| 0:13 | Tape Saturation | fixed | 0.17.0: dry sound in step with the wet one, even oversampling; 0.21.0: knobs turn without clicks |  |
| 0:14 | Step Filter | fixed | 0.17.0: steps without clicks, right input counts, as loud as bypass |  |
| 0:15 | Ring Mod | fixed | 0.17.0: right input counts; 0.21.0: knobs turn without clicks |  |
| 0:16 | Limiter | fixed | 0.17.0: checked with the output limiter's hold; 0.21.0: knobs turn without clicks |  |
| 0:17 | Analog Octaver | checked, fine | holds the note up to about B3 as the real one |  |
| 0:18 | EHX Bassballs | checked, fine | envelope, sweep, noise |  |
| 0:19 | MXR M82 Envelope | checked, fine | envelope, sweep, noise |  |
| 0:20 | Studio Comp | **written anew** | 0.17.0: detector and gain anew |  |
| 0:21 | NAM | fixed | 0.9.0: captures run at 48 kHz |  |
| 0:22 | Vocal Wah | checked, fine | travel 471 to 2172 Hz, level within 3 dB |  |
| 0:23 | Parametric EQ | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 0:24 | Tilt EQ | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 0:25 | Opto Comp | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 0:26 | Slow Swell | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 0:27 | Mu-Tron III | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 0:28 | Talk Box | **written anew** | 0.20.0: ours, checked by measurement | listen on a guitar |
| 0:29 | Key Harmony | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 0:30 | Mono Synth | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 0:31 | Input Level | checked, fine | 0.22.0: from the author; at 0 dB bit for bit nothing, glides, cuts off at full scale like the global one |  |

## Distortion

| | Effect | State | What was done | Open |
| --- | --- | --- | --- | --- |
| 1:0 | Klon Centaur | **written anew** | 0.17.0: solved from the circuit, usable from Gain 0; 0.21.0: knobs turn without clicks |  |
| 1:1 | Tube Screamer | fixed | 0.17.0: antialiased clipper, Tone over the whole knob; 0.21.0: knobs turn without clicks |  |
| 1:2 | Butler Tube Driver | fixed | 0.17.0: smooth curve, antialiased; 0.21.0: knobs turn without clicks |  |
| 1:3 | Hermida Zendrive | fixed | 0.17.0: antialiased clipper, no corner at zero; 0.21.0: knobs turn without clicks |  |
| 1:4 | MXR Distortion+ | fixed | 0.17.0: antialiased clipper |  |
| 1:5 | Marshall Guv'nor | fixed | 0.17.0: smooth curve, antialiased |  |
| 1:6 | Ibanez TS-808 | fixed | 0.17.0: antialiased clipper, Tone over the whole knob; 0.21.0: knobs turn without clicks |  |
| 1:7 | Boss OD-1 | fixed | 0.17.0: antialiased clipper, no corner at zero; 0.21.0: knobs turn without clicks |  |
| 1:8 | Boss SD-1 | fixed | 0.17.0: antialiased clipper, no corner at zero; 0.21.0: knobs turn without clicks |  |
| 1:9 | Boss BD-2 | fixed | 0.17.0: first stage's curve, antialiased; 0.21.0: knobs turn without clicks |  |
| 1:10 | EHX Big Muff Pi | fixed | 0.17.0: Tone and Sustain over the whole knob, starts at its volume; 0.21.0: knobs turn without clicks |  |
| 1:11 | Arbiter Fuzz Face | fixed | 0.17.0: clipper antialiased, Fuzz 0 plays |  |
| 1:12 | ProCo RAT | fixed | 0.17.0: slew limiter, aliasing; 0.21.0: knobs turn without clicks |  |
| 1:13 | Flex OD | fixed | 0.17.0: smooth curve, antialiased, clean path in step; 0.21.0: knobs turn without clicks |  |
| 1:14 | Boss DS-1 | fixed | 0.17.0: antialiased clipper; 0.21.0: knobs turn without clicks |  |
| 1:15 | MI Audio Crunch Box | fixed | 0.17.0: smooth curve, antialiased; 0.21.0: knobs turn without clicks |  |
| 1:16 | Boss ODB-3 | fixed | 0.17.0: both stages antialiased, clean path in step with the distorted one; 0.21.0: knobs turn without clicks |  |
| 1:17 | Xotic EP Booster | fixed | 0.17.0: Gain glides; 0.21.0: knobs turn without clicks |  |
| 1:18 | Fortin Grind | fixed | 0.17.0: Gain works from 0 on (it was dead up to 20) |  |
| 1:19 | EHX Big Muff '74 | checked, fine | ours since the start: the circuit solved sample by sample |  |
| 1:20 | Foxx Tone Machine | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 1:21 | Marshall Bluesbreaker | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 1:22 | Fulltone OCD | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 1:23 | Dallas Rangemaster | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 1:24 | Boss HM-2 Heavy Metal | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |
| 1:25 | Boss MT-2 Metal Zone | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs turn without clicks | listen on a guitar |

## Amplifier

| | Effect | State | What was done | Open |
| --- | --- | --- | --- | --- |
| 2:0 | Fender Tweed Deluxe | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain |  |
| 2:1 | Fender '59 Bassman N | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain |  |
| 2:2 | Fender '65 Twin Reverb | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain, no tones between the notes of a chord; 0.21.0: knobs turn without clicks |  |
| 2:3 | Mesa Lone Star CL | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain |  |
| 2:4 | Vox AC30 Normal | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain, no tones between the notes of a chord; 0.21.0: knobs turn without clicks |  |
| 2:5 | Bogner Shiva CL | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain; 0.21.0: knobs turn without clicks |  |
| 2:6 | Roland JC-120 | fixed | linear, as the real one; 0.21.0: knobs turn without clicks |  |
| 2:7 | Matchless Chieftain CL | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain, knobs glide |  |
| 2:8 | Dr. Z Maz 38 CL | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain |  |
| 2:9 | Grindrod Pendragon CL | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain |  |
| 2:10 | Bad Cat Hot Cat CL | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain |  |
| 2:11 | Marshall JTM45 | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain, PRES at 8.7 kHz (brighter), knobs glide |  |
| 2:12 | Marshall JMP50 Jumped | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide; 0.21.0: knobs turn without clicks |  |
| 2:13 | Marshall JCM800 | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide; 0.21.0: knobs turn without clicks |  |
| 2:14 | Friedman BE-100 | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide; 0.21.0: knobs turn without clicks |  |
| 2:15 | Dr. Z Maz 38 OD | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:16 | Bogner Shiva OD | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain; 0.21.0: knobs turn without clicks |  |
| 2:17 | Fender '59 Bassman B | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain, PRES at 8.7 kHz |  |
| 2:18 | Vox AC30 Top Boost | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain; 0.21.0: knobs turn without clicks |  |
| 2:19 | Supro Dual-Tone | fixed | 0.17.0: smooth curve, no aliasing, no rumble |  |
| 2:20 | Matchless Chieftain OD | fixed | 0.17.0: smooth curve, no aliasing at high Gain, knobs glide |  |
| 2:21 | Soldano SLO-100 Crunch | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:22 | Mesa Lone Star OD | fixed | 0.17.0: new power stage: soft notes clean, no aliasing at high Gain |  |
| 2:23 | Bad Cat Hot Cat OD | fixed | 2026-12: aliasing, tone stack, levels; 0.21.0: knobs turn without clicks |  |
| 2:24 | Mesa Mark IIC+ 1 | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:25 | Mesa Mark IIC+ 2 | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:26 | Grindrod Pendragon OD | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:27 | Diezel VH4 | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:28 | ENGL Savage 120 | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:29 | Peavey 5150 | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:30 | Soldano SLO-100 Lead | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:31 | Mesa Mark IV Lead | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:32 | Mesa Dual Rectifier V | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:33 | ENGL Powerball II | fixed | 0.17.0: smooth curve, less aliasing, tone stack in double, knobs glide |  |
| 2:34 | Friedman BE-100+ | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:35 | Orange Rockerverb 100 | fixed | 0.17.0: smooth curve, less aliasing, tone stack in double, knobs glide |  |
| 2:36 | Mesa Dual Rectifier M | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:37 | Bogner Ecstasy Blue | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:38 | Bogner Ecstasy Red | fixed | 0.17.0: shared clipping stage (aliasing, corner at zero), knobs glide |  |
| 2:39 | Marshall JCM900 | fixed | 0.17.0: smooth curve, less aliasing, tone stack in double, knobs glide |  |
| 2:40 | Ampeg SVT | fixed | 0.17.0: filters in double, tone knobs glide |  |
| 2:41 | Alembic F-2B | fixed | 0.17.0: tone stack in double |  |
| 2:42 | Ampeg B-15 | fixed | 0.17.0: rounding loss on quiet notes, tone stack in double |  |
| 2:43 | Vox AC-100 Bass | checked, fine | linear |  |
| 2:44 | Mesa Bass 400 | fixed | 0.17.0: rumble of the tone stack |  |
| 2:45 | AER Colourizer 2 | checked, fine | linear |  |

## Noise reduction

| | Effect | State | What was done | Open |
| --- | --- | --- | --- | --- |
| 3:0 | ISP Decimator | **written anew** | 0.17.0: band-limited detector, hysteresis, release that follows the string |  |
| 3:1 | Noise Gate | **written anew** | 0.17.0: band-limited detector, hysteresis, release that follows the string |  |

## Cabinet

| | Effect | State | What was done | Open |
| --- | --- | --- | --- | --- |
| 4:0 | Fender Custom 2x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:1 | Fender '65 Twin 2x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:2 | Mesa Lone Star 2x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:3 | Two-Rock 2x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:4 | Roland JC-120 2x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:5 | Marshall 2550 2x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:6 | Fryette Deliver. 2x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:7 | Marshall G12T-75 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:8 | Marshall Greenback 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:9 | Marshall 1960AV 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:10 | Marshall '68 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:11 | Marshall Custom 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:12 | Bogner Uber Open 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:13 | Diezel 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:14 | ENGL 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:15 | Peavey 6505 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:16 | Soldano 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:17 | Mesa Road King 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:18 | Mesa Rectifier 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:19 | Bogner Uber Closed 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:20 | Orange PPC412 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:21 | Hiwatt SE4123 4x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:22 | Bogner Shiva 1x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:23 | Fender Vibrolux 1x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:24 | Morgan AC-20 1x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:25 | Bad Cat Hot Cat 1x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:26 | Vox AC15 1x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:27 | Mesa '80s 1x12 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:28 | Supro 1x6 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:29 | Fender Champ 1x8 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:30 | Fender Princeton 1x10 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:31 | Fender '59 Bassman 4x10 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:32 | Mesa Bass 2x10 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:33 | SWR Workingman's 4x10 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:34 | Ampeg SVT-410HE 4x10 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:35 | Ampeg SVT-810E 8x10 | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:36 | Acoustic Dreadnought | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:37 | Acoustic OM | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:38 | Acoustic Jumbo | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |
| 4:39 | Acoustic GA | fixed | 0.17.0: equally loud, level there at once; 0.20.0: cuts, microphone, second cabinet, room; 0.21.0: trims from seven amps | listen on a guitar |

## Equalizer

| | Effect | State | What was done | Open |
| --- | --- | --- | --- | --- |
| 5:0 | Guitar EQ 1 | checked, fine | response against the labels |  |
| 5:1 | Guitar EQ 2 | checked, fine | response against the labels |  |
| 5:2 | Mesa 5-Band EQ | fixed | 0.17.0: bass slider at 88 Hz |  |

## Modulation

| | Effect | State | What was done | Open |
| --- | --- | --- | --- | --- |
| 6:0 | Arion SCH-1 Chorus | fixed | 0.17.0: stereo passes, Tone glides, rate checked |  |
| 6:1 | Boss CE-1 Chorus | fixed | 0.17.0: stereo passes, Depth glides, rate checked, as loud as bypass |  |
| 6:2 | Bass Chorus | fixed | 0.17.0: stereo passes |  |
| 6:3 | Detune | fixed | 0.17.0: Wet and Dry glide |  |
| 6:4 | Flanger | fixed | 0.17.0: stereo passes, no howl at FdBk 99 |  |
| 6:5 | Boss VB-2 Vibrato | fixed | 0.17.0: stereo passes, rate checked |  |
| 6:6 | MXR Phase 90 | fixed | 0.17.0: stereo passes |  |
| 6:7 | Voodoo Lab Micro Vibe | fixed | 0.17.0: stereo passes |  |
| 6:8 | Demeter Tremulator | fixed | 0.17.0: pulses instead of panning |  |
| 6:9 | Sine Trem | fixed | 0.17.0: stereo passes |  |
| 6:10 | Triangle Trem | fixed | 0.17.0: stereo passes |  |
| 6:11 | Bias Trem | fixed | 0.17.0: no ticks, Bias sets the edge |  |
| 6:12 | Rotary Speaker | fixed | ours; 0.17.0: 6 dB less, level with the rest |  |
| 6:29 | Harmonic Trem | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs and Mode glide | listen on a guitar |
| 6:30 | Pattern Slicer | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: Attack glides | listen on a guitar |
| 6:31 | EHX Small Stone | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs glide in 7 ms | listen on a guitar |
| 6:32 | Electric Mistress | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: knobs glide in 7 ms | listen on a guitar |
| 6:33 | Roland Dimension D | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: levels glide in 7 ms | listen on a guitar |
| 6:34 | String Ensemble | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: levels glide in 7 ms | listen on a guitar |
| 6:35 | Lo-Fi Player | **written anew** | 0.20.0: ours, checked by measurement | listen on a guitar |

## Delay

| | Effect | State | What was done | Open |
| --- | --- | --- | --- | --- |
| 7:0 | Boss DM-2 Delay | fixed | 0.17.0: repeats stay clear at any Time, stereo, long repeats at high FdBk |  |
| 7:1 | Digital Delay | fixed | 0.17.0: repeats stay clear at any Time |  |
| 7:2 | Solid-State Tape Echo | fixed | 0.17.0: no runaway at FdBk 99, tape loop, first echo independent of FdBk; 0.21.0: no step in the tail when switched off with Trail |  |
| 7:3 | Tube Tape Echo | fixed | 0.17.0: darker with every repeat, soft saturation |  |
| 7:4 | Maxon AD900 Delay | fixed | 0.17.0: repeats stay clear at any Time, stereo, level |  |
| 7:5 | Reverse Echo | fixed | 0.17.0: repeats stay clear at any Time |  |
| 7:6 | Slapback Echo | fixed | 0.17.0: darker with every repeat, soft saturation |  |
| 7:7 | 80s Rack Delay | fixed | 0.17.0: repeats stay clear at any Time; 0.21.0: Mod glides, no step in the tail when switched off with Trail |  |
| 7:8 | Sweep Echo | fixed | 0.17.0: repeats stay clear at any Time |  |
| 7:9 | Ping Pong | fixed | 0.17.0: repeats stay clear at any Time, sides no longer swapped |  |
| 7:10 | Multi-Tap Echo | fixed | 0.17.0: dies away at FdBk 99, stereo; 0.21.0: Time and Tone glide without steps | first echo at a quarter of Time, as in Valeton's |
| 7:11 | Dual Echo | fixed | 0.17.0: repeats stay clear at any Time |  |
| 7:12 | Psyche | checked, fine | ours; time, feedback |  |
| 7:13 | Lo-Fi Delay | **written anew** | 0.20.0: ours, checked by measurement | listen on a guitar |
| 7:14 | Ducking Delay | **written anew** | 0.20.0: ours, checked by measurement | listen on a guitar |
| 7:15 | EHX Memory Man | **written anew** | 0.20.0: ours, checked by measurement | listen on a guitar |
| 7:16 | Roland RE-201 | **written anew** | 0.20.0: ours, checked by measurement | listen on a guitar |
| 7:17 | Grain Delay | **written anew** | 0.20.0: ours, checked by measurement | listen on a guitar |

## Reverb

| | Effect | State | What was done | Open |
| --- | --- | --- | --- | --- |
| 8:0 | Room | **written anew** | 0.17.0: denser network, less ringing; 0.21.0: Pre Delay moves the whole reverb; 0.21.0: Decay glides | listen on a guitar |
| 8:1 | Hall | **written anew** | 0.17.0: denser network, less ringing; 0.21.0: Pre Delay moves the whole reverb; 0.21.0: Decay glides | listen on a guitar |
| 8:2 | Church | **written anew** | 0.17.0: denser network, less ringing; 0.21.0: Pre Delay moves the whole reverb; 0.21.0: Decay glides | listen on a guitar |
| 8:3 | Plate | **written anew** | 0.17.0: denser network, less ringing; 0.21.0: Decay glides |  |
| 8:4 | Spring | **written anew** | 0.17.0: denser network, less ringing; 0.21.0: Decay glides |  |
| 8:5 | N-Star | **written anew** | 0.17.0: denser network, less ringing; 0.21.0: Decay glides |  |
| 8:6 | Deep Sea | **written anew** | 0.17.0: denser network, less ringing; 0.21.0: Decay glides |  |
| 8:7 | Mod Verb | **written anew** | 0.17.0: denser network, less ringing; 0.21.0: Pre Delay moves the whole reverb; 0.21.0: Decay glides | listen on a guitar |
| 8:8 | Clear Sky | **written anew** | 0.17.0: denser network, less ringing; 0.21.0: Decay glides |  |
| 8:9 | Shimmer | **written anew** | 0.17.0: denser network, less ringing; 0.21.0: Pre Delay moves the whole reverb; 0.21.0: Decay glides | listen on a guitar |
| 8:10 | Gated Reverb | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: no click when a knob or the tempo changes | listen on a guitar |
| 8:11 | Ambience | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: no click when a knob changes | listen on a guitar |
| 8:12 | Swell Reverb | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: Tone glides evenly | listen on a guitar |
| 8:13 | Bloom Reverb | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: Tone glides evenly | listen on a guitar |
| 8:14 | EHX Freeze | **written anew** | 0.20.0: ours, checked by measurement; 0.21.0: Tone glides evenly | listen on a guitar |
