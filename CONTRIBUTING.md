# Contributing

New features and fixes are welcome.

* **Send pull requests to `dev`.** `main` only has released versions.
* **Don't hide, move or turn off existing features.** For example, the Effect builder stays in the side menu.
* **Leave the version number alone.** It is set at a release. If you need one, raise only the last number: 0.6.1 → 0.6.1.1.
* **Raise the protocol number once per release at most.** The same goes for the numbers of saved formats. If `dev` is already one above the last release, use that number: 0.6.1 has protocol 15, so everything new until the next release is 16.
* **Russian is optional.** A missing text shows in English and the tests only warn. If you look after the Russian (or your coding agent does), run them with `GP100_STRICT_RU=1`: then they fail and list every gap.
* **Keep docs short:** what a user needs to know. No to-do lists or measurement tables.
* **Leave out files for AI coding agents** (`AGENTS.md`, `CLAUDE.md` and the like). Using such tools is fine.
* **Never add Valeton's data:** firmware files, flash dumps, cabinet or drum samples.
* **Say what you tested,** and on what: a real pedal, Windows or Linux.

How to run and test it: [docs/developers.md](docs/developers.md).
