# Using OpenGP100 on the pedal

The pedal also has a built-in guide: hold **GLOBAL** on any screen to see help for that screen.

<p>
  <img src="img/screen-edit.png" height="170" alt="Edit">
  <img src="img/screen-effect-picker.png" height="170" alt="Effect list">
  <img src="img/screen-signal-chain.png" height="170" alt="Signal chain">
  <img src="img/screen-add-effect.png" height="170" alt="Adding an effect">
  <img src="img/screen-guide.png" height="170" alt="On-pedal guide">
</p>

## Basics

* Every screen shows its mode as a colored tag in the top right (PLAY green, EDIT blue, SIGNAL CHAIN orange, effect list purple).
* The three knobs under the screen are **Q1, Q2, Q3**. The boxes above them on screen say what each does. The bottom line lists the buttons.
* **EXIT** goes back one step and never keeps a change. **PARA** turn moves, **PARA** press confirms.
* **Hold a footswitch** to switch between PATCH and STOMP. In MOMENTARY (**GLOBAL > Footswitch Mode**) a hold switches the effects while your foot is down, and the mode stays.
* **Hold PARA** switches between Edit and Signal Chain. In Play it locks the knobs and buttons (footswitches and the expression pedal keep working). Hold PARA again to unlock.
* A **\*** next to the preset number means unsaved edits. Turning PARA in Play then shows **UNSAVED CHANGES**: turn again to continue (edits are lost) or press SAVE.
  The footswitches never ask. You can switch the warning off in **GLOBAL > Editing**.

## Change an effect

1. Turn PARA to the effect and press **EDIT**. The effect list opens.
2. Turn PARA to browse. The highlighted effect plays while you scroll (live preview, Q3 turns it off). Q1 jumps between groups.
3. **PARA** keeps the effect, **EXIT** puts the old one back.

Press PARA on the Edit screen for the next parameter page.

## Save

Press **SAVE**, turn PARA to pick a slot, edit the name with Q1 (letter) and Q2 (cursor), press **SAVE** again.
If the slot is taken you are asked to confirm. Saving to another slot keeps the original active.

## Signal Chain

Hold PARA in Edit. Turn PARA to a slot.

* **PARA on [+]** adds an effect. **EXIT** asks before discarding it.
* **Q1** sets the footswitch, **Q3** moves the effect.
* **EDIT** opens a menu: Insert before, Remove, Assign EXP, Clear preset. The expression pedal can move up to three knobs, also of different effects.
* After Remove or Clear preset, turn **Q2** to undo.
* Holding **EDIT** opens the same menu from Edit and the effect list too.

## Looper and drums

Press **EDIT** in the Looper or Drum screen for the **LOOP + DRUMS** menu: tempo (patch or drums), count-in, what happens after recording, sync (1/4, 1/8, 1/16) and edit tone. The app's **Pedal settings** page also has the count-in, after recording and sync, plus the count-in's sounds and volume.

* **REC** starts the drums with the take, **STOP** and **PLAY** stop and start both, **CLEAR** leaves both stopped.
* **DRUM** in the Looper takes the drums out of the loop and back in. Hold it for the Drum screen.
* Settings save by themselves.

## Tuner

The tuner shows the note, the direction to turn and a needle. Choose from 12 tunings (including Drop D, DADGAD, 7-string and bass); the footswitches pick the string. It listens to the guitar before the input level, so no setting changes what it shows.
Press **EDIT** for the menu. What you set there is remembered:

* **Capo:** the fret it is on. Every string is then tuned that much higher.
* **View:** the needle, or a **Peterson Strobe**: two rows of bars that run to the right when the string is too high, to the left when it is too low, and stand still
  when it is in tune. The lower row is four times as sensitive.
  Or **All strings**: strum once, and six bars (one per string) say which string is off. Tune that one, then strum again. A string more than half a tone off is
  better tuned with the needle first.
* **Own 1** and **Own 2** at the end of the tunings are yours: choose a string and turn **Q2** for its note. 4, 5 or 7 strings: in the app's tuner window.
* String, output and reference pitch.

The **Tuner** button at the bottom of the app opens the pedal's tuner and shows it on the computer, with the same settings. Closing the window
ends the tuner; leaving the tuner on the pedal closes the window.

## From the computer

* **Looper** at the bottom of the app: record, overdub, undo and redo of the last overdub (for loops up to about 22 s behind the effects, 45 s in front of them), stop, clear, the volumes, before or after the effects, drums. The footswitches go on working beside it. Count-in, what happens after recording and sync are in **Pedal settings**.
* **Pedal settings > Calibrate…:** heel down, toe down, press the toe switch. The same as GLOBAL > EXP Setting > Calibrate; nothing is changed before the last step.
* **Effects, list of presets:** drag a preset (several chosen with Ctrl or Shift go together), or Alt with the arrow keys, or right click > *Move to slot…*. The presets in between move by one; the sound does not change.
* **Pedal settings > Factory reset…:** as GLOBAL > Factory Reset, after a warning.

## Presets and outputs (GLOBAL)

* **Presets:** press PARA on a preset to pick it up, turn to move it, press again to drop it. EXIT cancels.
* **I/O:** input gain and cabinet bypass per side; on page 2, what each output plays (FX + drums, chain, or drums) and the **Balance**: the side that should be louder and by how much (up to 20 dB, in steps of 0.5). It turns the other side down, on the headphones and on both output jacks; USB recordings stay as they are.
* **Headphones and jacks:** hold **EXIT** in Play to switch between two sets of output settings, **JACKS** and **PHONES** (also in GLOBAL > I/O, page 3). Each has its own volume, Balance, Global EQ, cabinet bypass and choice of what each side plays.
  The first switch copies the jacks' settings, with the cabinets on; what you change after that belongs to the phones. While they are active, the volume in Play reads **Phones**. Both sets are saved, and so is the active one.
  The app's **Effects** page shows the active set on its **Output** button; its window switches between the two and changes everything in them.
  The pedal has one converter for all outputs: a set changes what you hear on the headphones *and* on the jacks. They cannot sound different at the same moment.
* **Output Limiter:** on/off, threshold and ceiling.
* **Global BPM:** one BPM for every patch (knob, tap tempo and the app change it). Play, Drums and the Looper show **G BPM** while it is on, and the drums follow it. Off gives each patch its own BPM back. On by default after a new install or factory reset (the app's Global BPM option can change that); an updated pedal keeps its setting.

## Live preview

Effects load when the PARA knob stops. If you hear clicks while scrolling, untick **live preview** in the app when you generate the firmware.
Effects then load when you press PARA or SAVE.
