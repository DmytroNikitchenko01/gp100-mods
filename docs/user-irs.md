# Your own cabinet IRs

The pedal has 20 user cab slots, **User 01** to **User 20**, in every Cabinet effect's list. Load your own impulse responses
(`.wav`) into them from the app. A slot without an IR is called User NN.

## Load an IR

1. Connect the pedal (it must run OpenGP100), open the app's **Effects** page and press **Cab IRs...** at the bottom.
2. Pick a slot, press **Upload .wav file...**, choose the file and name it (up to 16 letters). Pick a slot first to choose where it
   goes; an occupied slot asks before it is replaced. **Rename** changes the name only, **Remove** empties the slot.
3. In a preset, add a **Cab** effect and choose your IR by its name, in the app and on the pedal. If the slot is the one playing, the sound changes at once.

Any sample rate and mono or stereo files work (16, 24 and 32-bit, integer or float). The pedal uses the first 23 ms of the IR and
makes it as loud as the built-in cabs; one with a very sharp peak can stay a little quieter. Cabinets that are on the pedal already keep their level.

Every cabinet, built in or your own, also has **Low Cut**, **Hi Cut**, **Mic** (from the speaker's edge to its middle), **Distance** and
**Room**, and can be one of a pair: **Cab 2** adds a second one, **Blend** mixes the two, **Spread** moves them apart in stereo. With all of
them at 0 you hear the cabinet alone.

An empty slot is silent. A factory reset erases your IRs. Backups (`.ogpbackup`) keep them.

## Command line

```sh
python -m gp100mods edit cabs                          # list the 20 slots
python -m gp100mods edit cab-add 1 my-cab.wav --name "My cab"
python -m gp100mods edit cab-rename 1 "Better name"
```
