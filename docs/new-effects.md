# New effects in OpenGP100

Ten effects were added to the stock list. They are in the effect list on the pedal
under the group shown in the table. Descriptions follow the OpenGP100 author's documentation.

| Effect | Group | What it is |
| --- | --- | --- |
| [Studio Comp](#studio-comp) | Dynamics | Parallel compressor with separate Wet and Dry levels |
| [Limiter](#limiter) | Dynamics | A limiter you can place anywhere in the chain |
| [EHX Big Muff '74](#ehx-big-muff-74) | Drive | 1974 "White Can" Big Muff fuzz |
| [Analog Octaver](#analog-octaver) | Pitch | Analog-style single-note octaver |
| [EHX Bassballs](#ehx-bassballs) | Wah | Clean twin envelope filter |
| [MXR M82 Envelope](#mxr-m82-envelope) | Wah | M82-inspired envelope filter |
| [Vocal Wah](#vocal-wah) | Wah | Vocal wah |
| [Rotary Speaker](#rotary-speaker) | Modulation | Rotating speaker (horn and drum) |
| [Psyche](#psyche) | Delay | Stereo delay whose feedback shifts pitch, with Sync and tap tempo |
| [NAM](nam.md) | OG100 | Plays your own Neural Amp Modeler amp captures |

Until 0.10.0 some of them had other names: [effect names](effect-names.md).

All of them are together in their own group: **OG100** on the pedal, **OpenGP100** in the app's Add screen. The other effects stay in
the groups above as well.

In the app, each effect in the Add screen shows how much of the pedal's processing power it uses ("light · 8%"), and the Editor has a
**Pedal power** strip under the signal chain: the chain's expected use, and a graph of the load the pedal measures while you play (the busiest moment of each second, last minute). At 100% the pedal is full.
While your computer plays audio through the pedal (USB audio) the pedal has less room: the strip shows that lower limit as a tick (in Auto mode), and the part of the chain past it is hatched. A preset above
it still works on its own; if it is played over USB audio, the pedal switches off some effects ("USB -1" on its screen) so the sound stays clean, and
switches them back on when USB audio stops. The preset itself is never changed. The Editor dims those effects, and the pedal's screen
shows "USB -1" (and says so for a moment when it happens).

The gear button in the Editor (and a card the first time you connect) lets you choose what the pedal does while your computer plays sound through it:
**Full power** (default: nothing is switched off and the pedal works as your computer's sound card; a heavy preset can crackle, and then Auto is the fix) or **Auto** (effects that no longer fit switch off while USB audio plays, then come back).
Use **Advanced** to set the normal limit and the USB audio limit. Full power uses the normal limit for both and keeps the USB limit for Auto.
Starting with OpenGP100 0.5.1, the pedal remembers the mode and both limits across power cycles, even without the Editor.

Also new, but not an effect in the chain: **Global > Output Limiter**, a brickwall limiter on the final stereo output
(PARA switches it on and off; Q1 Threshold, Q2 Ceiling, Q3 Release; off by default).

## Studio Comp

Parallel compression. The compressor uses the louder channel's peak of the last 16 ms (less with a Release under 64 ms, the current sample with
Release 0) to drive a shared gain reduction, so a low note is not distorted. Dry and Wet have
independent levels, and the effect adds zero samples of audio delay. Press PARA to cycle the parameter pages.

| Control | Range | Default |
| --- | --- | --- |
| Wet | -inf to +12 dB | 0 dB |
| Dry | -inf to +12 dB | -inf (muted) |
| Threshold | -60 to +12 dBFS | 0 dBFS |
| Attack | 0 to 500 ms | 3 ms |
| Release | 0 to 5,000 ms | 100 ms |
| Ratio | 1:1 to 40:1, plus inf:1 | 4:1 |
| Knee | 0 to 24 dB | 0 dB |

## Limiter

Limits the signal at the point where you put it in the chain. Threshold, Ceiling and Release are saved in the preset. Each active
Limiter adds about 2 ms of lookahead.

## EHX Big Muff '74

The 1974 White Can (74 #3) Big Muff. **Sustain** drives two silicon-diode feedback stages, **Tone** blends the bass and treble
branches, **Volume** sets the output level. Circuit traced by Kit Rae.

## Analog Octaver

Analog-style octave division of a single note. **Direct**, **Oct 1** and **Oct 2** mix the input with voices one and two octaves below
it. Press PARA for **Range**: start with Low for bass. Range changes the detector and the tone of the first octave.

It was called Octaver2, later OCTB, and its levels go up to 150 instead of 99. Presets that used it load and sound the same.

## EHX Bassballs

A clean twin envelope filter (after the Electro-Harmonix Bassballs). **Response** sets how far the two resonances sweep with
your playing dynamics.

## MXR M82 Envelope

An envelope filter inspired by the M82.
**Dry** and **FX** set the direct and filtered levels, **Decay** sets where the sweep settles, **Q** shapes the resonance and **Sens**
adjusts how easily playing opens the filter. The model sweeps from 76 Hz to 3.2 kHz, with a decay stop frequency of 76 Hz to 1.3 kHz.
Its envelope timing and sensitivity are estimates, not measured values.

## Vocal Wah

A vocal wah. Compared with the Dunlop Cry Baby it has a narrower, more vocal peak, sweeps from about 460 Hz to
2.2 kHz, and mixes in less dry signal. **Range** is the pedal position: assign it to the EXP pedal. **VOL** sets the level.
The Cry Baby is still there.

## Rotary Speaker

A stereo rotating speaker. The horn (treble) and the drum (bass) spin separately.
**Speed** switches between Slow and Fast (you can assign it to the EXP pedal); **Accel** sets how quickly the rotors speed up and slow down.
**Balance** mixes horn and drum, **MicDist** moves the mics away (less throb), **Spread** sets the stereo width.
**H-Slow**, **H-Fast**, **D-Slow** and **D-Fast** set each rotor's two speeds; a Slow speed of 0 stops that rotor.

## Psyche

A stereo delay where every repeat is shifted in pitch, so the echoes climb, fall or play backwards.
**Time** is up to 2 s, or switch **Sync** on to set it as a note value that follows the BPM (tap tempo works too). **Cross** moves the repeats
between the two sides (ping-pong at the top). **Pitch** shifts each repeat by up to 12 semitones either way and **Detune** adds up to half a semitone.
**Reverse** plays the repeats backwards, **Spread** offsets the right delay from the left, and **Stereo** lets Reverse and Detune act oppositely on the two sides.
