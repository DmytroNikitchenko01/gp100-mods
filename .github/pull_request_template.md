<!-- Title: what changes for a player or for us, in one line, as in the release notes: "Tuner: all strings with one strum". Delete what does not apply. -->

## What changes and why

<!-- First what a player notices or what was wrong, then how it was solved. Numbers before and after, and what they were measured with. -->

**Firmware**
*

**App**
*

## Sound

<!-- Presets are somebody's work: say it here if one of them can sound different after this. -->

- [ ] The sound is the same bit by bit (emubench hashes), or no sound is touched
- [ ] It changes: <!-- which effects, how one hears it, by how much, who approved it -->

## Tested

<!-- On what, with which numbers. A test that was not run belongs under "Not tested". -->

- [ ] Python tests
- [ ] C host tests: only the known failures
- [ ] On the pedal: <!-- which build, no late blocks, `edit diag` clean -->
- [ ] App tried by hand on: <!-- Windows, Linux -->

**Not tested:** <!-- a real guitar, the other system, ... -->

## Before it is merged

- [ ] What a player notices is in `whats_new.json`, English and Russian
- [ ] Memory: nothing got tight, or `docs/memory.md` says what did
- [ ] No new dependency, SysEx command, update file format or flash layout, or the owner agreed
- [ ] No Valeton data and nobody's presets or backups

## On hold

- [ ] On hold: do not close this pull request after 30 days without commits
