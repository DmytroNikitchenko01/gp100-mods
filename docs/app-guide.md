# App guide

## Editing presets

Connect the pedal by USB and open the **Effects** page. The pedal must run the OpenGP100 that comes with this app (install it on
**Firmware > Update pedal**; the app and its firmware share one version number). Valeton's update file is not needed.

* Pick a preset from the list, then change its name, level and tempo.
* **Find a preset** above the list filters it by name or number; a right click on the list hides the empty slots.
* **Delete a preset** with a right click on it: its effects, settings and name go, and the slot is empty. It asks first; there is no undo.
* Click an effect to turn its knobs and switches or swap it for another one (**Browse all...** opens the big list). The switch on its tile bypasses it.
* Add effects until the pedal's power is used up (at most 32), remove them, and drag them to reorder the chain.
  A preset with more than 8 needs version 0.5.5 or newer: older firmware cannot read it.
* The effect list searches every name an effect has: the device, its maker, Valeton's old name, and who played the original ("gilmour"). The buttons above it
  leave the amps, cabinets and drives of one genre, and the panel at the right says what the chosen one sounds like. It sorts by group, name or power, can hide
  what no longer fits, and keeps your favorites together.
* Link the expression pedal to a knob.
* Choose which footswitch switches an effect on and off in STOMP mode.
* **Captures...** loads your `.nam` files onto the pedal (ten slots); the NAM effect's Capture knob lists them by name.
* **Cab IRs...** loads your own cabinet impulse responses (`.wav`) into the 20 user cab slots, or takes some of the 16 that come with the app. See [cab IRs](user-irs.md).
* **Output...** changes the settings of the output jacks and of the headphones, and which of the two plays. These belong to the pedal,
  not to a preset, and are stored without **Save**.
* The **Pedal power** bar under the chain shows how full the pedal is, and the Add screen shows "uses X%" for every effect.

Changes play at once but are only stored when you press **Save**; **Discard** throws them away.
Changes made on the pedal show up by themselves (F5 reads everything again).

## Practising

The app is also a practice room; the pedal is its sound card. Everything follows your own instrument: 4 to 9 strings, any tuning.

* **Tabs:** drop a Guitar Pro, MusicXML or MIDI file on the window. (MIDI has no tab: the app chooses the places on the neck.) It shows notes and tab, plays every instrument at any speed, repeats a part, and
  **Play along and mark me** listens and colors every note: right, early, late, wrong, missed, or not sure.
* **Songsterr:** paste a link or a name; the browser opens it, and the Guitar Pro file you download there (Songsterr Plus) opens in the app by itself.
* **In the tab player:** space bar plays, ← → go bar by bar, ↑ ↓ change the speed, R repeats, U speeds up every round, P mutes your part, M is the
  metronome, I shows the instruments, + and − zoom. On the map of the song: click to go there, drag to choose bars, double click to repeat a section.
* **The bar below every page** has the metronome and the pedal's drums, the tuner, **Remember my playing** and, at its right end, the sound
  button. Click that to choose where you listen: on the pedal, on this computer, or through another interface the pedal is plugged into. The output and
  all volumes are there too, for the whole app.
* **Practice:** exercises for the neck, technique, scales, chords and arpeggios, with a metronome and the same marks. *Play over chords* gives you a chord loop to improvise over, without marks.
* **Fretboard** and **Scales & chords:** notes, intervals, positions, CAGED, grips, and what you are playing right now.
* **My progress:** how often, how well, and what goes wrong most.

Listening works on Linux and Windows. Tabs need one more part, about 130 MB: click **Download tab support** on the Tabs page, then start the app again. The app hears
best with **Pedal settings > Dry on the left, effects on the right**.
