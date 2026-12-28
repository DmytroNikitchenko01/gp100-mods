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

Your cabinets have the same knobs as the built-in ones and can be the second one of a pair: [cabinets](cabinets.md).

An empty slot is silent. A factory reset erases your IRs. Backups (`.ogpbackup`) keep them.

## Ready-made cabinets

**Cab IRs... → Ready-made...** has 16 cabinets that are unlike the 40 built-in ones: 10 for guitar, 6 for bass. Tick the ones you want; they go into empty slots,
and each takes one of the 20. They are computed, not recorded from a real cabinet, so they are named after their size. IR: Darwin's Cat, darwinscat.com (CC BY 4.0).

## Command line

```sh
python -m gp100mods edit cabs                          # list the 20 slots
python -m gp100mods edit cab-add 1 my-cab.wav --name "My cab"
python -m gp100mods edit cab-rename 1 "Better name"
```
