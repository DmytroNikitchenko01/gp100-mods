# New effects in OpenGP100

Forty-two effects were added to the stock list. They are in the effect list on the pedal under the group shown in the table.
The first ten came with OpenGP100 up to 0.5; the others came with 0.20.0 and later. You choose which effects your firmware has:
[Choose the effects](#choose-the-effects).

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
| [Opto Comp](#opto-comp) | Dynamics | A soft light-cell compressor, after the LA-2A |
| [Slow Swell](#slow-swell) | Dynamics | Takes the attack off every note, like a hand on the volume knob |
| [Mu-Tron III](#mu-tron-iii) | Wah | An envelope filter whose sweep follows your picking |
| [Talk Box](#talk-box) | Wah | The guitar speaks: it glides from one vowel to another |
| [Key Harmony](#key-harmony) | Pitch | A second voice that stays in the key you set |
| [Input Level](#input-level) | Dynamics | The global input gain, for one preset |
| [Mono Synth](#mono-synth) | Pitch | A synthesizer that plays your notes |
| [Foxx Tone Machine](#foxx-tone-machine) | Drive | A fuzz with an octave above |
| [Marshall Bluesbreaker](#marshall-bluesbreaker) | Drive | A soft, open overdrive; many boutique drives grew from it |
| [Fulltone OCD](#fulltone-ocd) | Drive | A loud, amp-like overdrive with a hard edge |
| [Dallas Rangemaster](#dallas-rangemaster) | Drive | The treble booster in front of a cooking amp |
| [Boss HM-2 Heavy Metal](#boss-hm-2-heavy-metal) | Drive | The Swedish chainsaw |
| [Boss MT-2 Metal Zone](#boss-mt-2-metal-zone) | Drive | High gain with a movable middle |
| [Parametric EQ](#parametric-eq) | Tone | One movable band, a low cut and a high cut |
| [Tilt EQ](#tilt-eq) | Tone | One knob from dark to bright |
| [Harmonic Trem](#harmonic-trem) | Modulation | The brown Fender tremolo: lows and highs swell in turn |
| [Pattern Slicer](#pattern-slicer) | Modulation | Chops the sound into rhythms |
| [EHX Small Stone](#ehx-small-stone) | Modulation | A lush four-stage phaser |
| [Electric Mistress](#electric-mistress) | Modulation | The flanger of the late seventies |
| [Roland Dimension D](#roland-dimension-d) | Modulation | A chorus that widens without wobbling |
| [String Ensemble](#string-ensemble) | Modulation | The shimmering chorus of the old string machines |
| [Lo-Fi Player](#lo-fi-player) | Modulation | An old cassette, a record or a small radio |
| [Lo-Fi Delay](#lo-fi-delay) | Delay | Every repeat is rougher than the last |
| [Ducking Delay](#ducking-delay) | Delay | A clean delay that steps back while you play |
| [EHX Memory Man](#ehx-memory-man) | Delay | Warm analog echo with chorus or vibrato |
| [Roland RE-201](#roland-re-201) | Delay | A tape echo with three heads and a reverb |
| [Grain Delay](#grain-delay) | Delay | Plays the echo back in small, shifted pieces |
| [Gated Reverb](#gated-reverb) | Reverb | The reverb of the eighties: big, then gone |
| [Ambience](#ambience) | Reverb | The air of a small room, without a tail |
| [Swell Reverb](#swell-reverb) | Reverb | The reverb swells up behind every note |
| [Bloom Reverb](#bloom-reverb) | Reverb | A reverb that opens slowly behind the note |
| [EHX Freeze](#ehx-freeze) | Reverb | Holds a chord while you play over it |

Until 0.5.5 some of them had other names: [effect names](effect-names.md).

All of them are together in their own group: **OG100** on the pedal, **OpenGP100** in the app's Add screen. The other effects stay in
the groups above as well.

In the app, each effect in the Add screen shows how much of the pedal's processing power it uses, and the Effects page has a
**Pedal power** strip under the signal chain: the chain's expected use, and a graph of the load the pedal measures while you play (the busiest moment of each second, last minute). At 100% the pedal is full.
While your computer plays audio through the pedal (USB audio) the pedal has less room: the strip shows that lower limit as a tick (in Auto mode), and the part of the chain past it is hatched. A preset above
it still works on its own; if it is played over USB audio, the pedal switches off some effects ("USB -1" on its screen) so the sound stays clean, and
switches them back on when USB audio stops. The preset itself is never changed. The app dims those effects, and the pedal's screen
shows "USB -1" (and says so for a moment when it happens).

The **Pedal settings** page (and a card the first time you connect) lets you choose what the pedal does while your computer plays sound through it:
**Full power** (default: nothing is switched off and the pedal works as your computer's sound card; a heavy preset can crackle, and then Auto is the fix) or **Auto** (effects that no longer fit switch off while USB audio plays, then come back).
Use **Advanced** to set the normal limit and the USB audio limit. Full power uses the normal limit for both and keeps the USB limit for Auto.
Starting with OpenGP100 0.5.1, the pedal remembers the mode and both limits across power cycles, even without the app.

Also new, but not an effect in the chain: **Global > Output Limiter**, a brickwall limiter on the final stereo output
(PARA switches it on and off; Q1 Threshold, Q2 Ceiling, Q3 Release; off by default).

## Choose the effects

On **Firmware → Build** the card **Effects** opens a list of every effect in the firmware, Valeton's too. Untick what you do not need and the pedal's
memory for effects gets free; the bar shows at once how much. The choice is part of the update file: to bring an effect back, tick it, build the file
again and install it.

A preset that uses an effect you left out still loads. Its block lets the sound through and keeps its settings, and the app says so. The card also
warns when a preset you put into the update file needs an effect you left out.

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

## Opto Comp

After the Teletronix LA-2A. A levelling amplifier with a light cell. It takes about 10 ms to act and gives the volume back in two steps: half at once, the rest slowly, the slower the longer you played hard. **Peak** is how much it presses, **Gain** brings the level back, **Mode** Limit holds the peaks tighter, **Emph** makes it listen to the highs, **Mix** blends in the dry sound.

## Slow Swell

After the Boss SG-1 Slow Gear. Every note fades in. **Sens** is how soft a note still starts a swell, **Rise** how long it takes (20 ms to 2 s), **Curve** its shape. With **Retrig** on, a new pick starts a new swell even while the last note rings; off, it needs a gap between the notes, as the original does.

## Mu-Tron III

After the Musitronics Mu-Tron III. The harder you pick, the further the filter opens. **Sens** sets how easily, **Peak** how sharp, **Mode** low-pass, band-pass or high-pass, **Range** where it sweeps, **Drive** Down turns the sweep around.

## Talk Box

**Vowel1** and **Vowel2** are where the sound starts and where it goes. **Mode** says what moves it: your picking (Env), a slow wave (LFO, with **Rate** or **Sync**) or the **Pos** knob, which you can give to the expression pedal (Pedal). **Drive** adds the harmonics a vowel needs, so turn it up for a clean guitar.

## Key Harmony

For single notes. Set **Key** and **Scale**, and **Voice** plays a third, fourth, fifth, sixth or octave above or below that fits the scale. The voice comes in 10 to 30 ms after the pick, the latest on the low E string. A bend takes it along; for a chord it goes silent.

## Input Level

The same as the input gain in **Global > I/O** (-20 to +20 dB), but saved with the preset. Put it first in the chain. It is added to the global one.

## Mono Synth

For single notes. An oscillator (**Wave**: saw or square, with or without an octave below) plays what you play, through a filter that opens on every pick: **Cutoff**, **Reso**, **Env** (how far), **Decay** and **Sustain**. Until the pedal knows the pitch, and for chords, the guitar itself goes through the filter.

## Foxx Tone Machine

After the Foxx Tone Machine. **Octave** On doubles the pitch: clearest with one note above the 12th fret, chords growl. Off leaves a thick fuzz. **Mid** Fat fills the hole in the middle.

## Marshall Bluesbreaker

After the Marshall Bluesbreaker pedal (the first one, black). The King of Tone and the Morning Glory come from this circuit. **Mode** Dist clips harder, **Ver** II has less gain and a flatter middle.

## Fulltone OCD

After the Fulltone OCD (versions 1.7 and 1.4). **Peak** HP is brighter and louder than LP. **Ver** 1.4 clips the two halves of the wave differently, which adds even harmonics.

## Dallas Rangemaster

After the Dallas Rangemaster. Put it in front of an amp that already breaks up. **Range** takes more lows along (Mid, Full). **Pickup** Real counts the guitar's pickup as part of the circuit, as in the original; Buffer is the sound behind another pedal.

## Boss HM-2 Heavy Metal

After the Boss HM-2 Heavy Metal. Everything on full, as it is set when you add it, is the famous sound. **Low** and **High** are the pedal's two colour knobs.

## Boss MT-2 Metal Zone

After the Boss MT-2 Metal Zone. **Low** and **High** shape the ends, **Mid** raises or cuts the middle at **MidFreq** (200 Hz to 5 kHz).

## Parametric EQ

**Freq**, **Gain** and **Q** put one bell exactly where you need it, **Low Cut** and **Hi Cut** clean up the ends. With everything off the sound passes unchanged, bit for bit.

## Tilt EQ

**Tilt** turns the lows down as it turns the highs up (and the other way), around **Pivot**. The loudness hardly moves.

## Harmonic Trem

After the tremolo of the brown Fender amplifiers (1960-63). **X-Over** is where the lows end and the highs begin. **Mode** Both is a plain tremolo. **Sync** makes Rate a note value that follows the BPM.

## Pattern Slicer

Ten patterns of 16 steps, in the manner of the Boss SL-2. **Rate** is the speed of one step; with **Sync** choose 1/16 and a pattern is one bar. **Duty** is how much of a step sounds, **Attack** sharpens its start, **Pan** throws the steps left and right. After a second of silence the pattern starts again with your next note.

## EHX Small Stone

After the Electro-Harmonix Small Stone. **Color** is the pedal's switch: deeper, with more feedback. **Stereo** moves the two sides apart.

## Electric Mistress

After the Electro-Harmonix Electric Mistress. **Range** and **Color** are the pedal's knobs. **Mode** Matrix stops the sweep where **Manual** puts it: a metallic, fixed colour. Thru is tape flanging, where both sounds meet and cancel.

## Roland Dimension D

After the Roland SDD-320 Dimension D. Four fixed **Mode**s, from subtle to thick, as on the original's buttons. **Width** opens the stereo picture further.

## String Ensemble

Three moving delays together. **Depth** is the slow movement, **Shimmer** the fast one.

## Lo-Fi Player

**Type** chooses the machine. **Wobble** lets the pitch drift, **Rate** and **Bits** make the sound coarse, **Noise** adds hiss or crackle, only while something plays.

## Lo-Fi Delay

**Rate** and **Bits** set how rough, **Wobble** lets the tape drift. The echoes end in true silence.

## Ducking Delay

The echoes go down by up to **Depth** while you play louder than **Thresh**, and come up in the gaps within **Release**.

## EHX Memory Man

After the Electro-Harmonix Deluxe Memory Man. Up to 550 ms. **Mode** and **Mod** give the repeats a slow chorus or a fast vibrato, **Gain** drives the input. A **FdBk** above 100 runs away into itself and stays bounded.

## Roland RE-201

After the Roland RE-201 Space Echo. **Heads** chooses one of seven ways to combine the three playback heads, **Time** is the first head's. A new Time glides like a tape motor. **Wow** is the drift of the tape, **Reverb** the reverb beside it (a plate, not the original's spring).

## Grain Delay

**Size** is how long a piece is, **Scatter** how far they are thrown about, **Pitch** moves them by up to two octaves, **Reverse** plays some backwards.

## Gated Reverb

**Shape** Gate holds and stops at once, Reverse builds up and stops, Swoosh is in between. **Length** is 80 to 500 ms, or follows the BPM with **Sync**.

## Ambience

Makes a dry sound natural without washing it out. **Size** and **Decay** set the room, **Width** the stereo picture.

## Swell Reverb

**Mode** Wet fades every note into the reverb, Dry fades in the note itself too, Duck holds the reverb back while you play. **Rise** is how long the swell takes.

## Bloom Reverb

**Length** is when it is fullest, **FdBk** makes it open again and again.

## EHX Freeze

After the Electro-Harmonix Freeze. Strum, then switch the block on: what sounds then is held until you switch it off. In **Mode** Auto every new chord takes over by itself. Give it about a third of a second of the chord before you switch it on. The dry sound is never touched.
