# Renovate, old pull requests and branches

Two workflows of the fork that look after the repository. Neither runs in the author's repository.

## Renovate: newer versions as pull requests

`.github/workflows/renovate.yml` runs every Monday, or by hand (Actions, *renovate*, *Run workflow*). Its rules are in `.github/renovate.json`.

* All small updates come in **one** pull request (*non-major*), each big one in its own. They start the tests like any other; nobody but you merges them.
* The issue *Dependency Dashboard* lists everything that is open or waits. Close a pull request, and that version is not offered again.
* **Qt (PySide6)** only comes when you tick it in the dashboard, both packages together: another Qt makes everybody download the tab support again (`web_engine.py`), and 6.12.0 crashes on older
  Pythons (`pyproject.toml`).
* The Python of the builds is never changed: `python-rtmidi` has ready-made packages up to 3.12.
* Actions are pinned to a commit with the version behind it (`@<commit> # v7.0.1`). Keep that comment: Renovate reads the version there.

It signs in as a GitHub App of the fork's owner, *gp100-mods-renovate*, installed in this repository only. The secrets `RENOVATE_APP_CLIENT_ID` and `RENOVATE_APP_PRIVATE_KEY` hold its key.
A pull request made with the usual `github.token` would start no tests. The issues of the repository must stay switched on, or there is no dashboard.

## Old pull requests are closed, old branches deleted

`.github/workflows/stale.yml` runs every Monday before Renovate.

* It closes pull requests without a new commit for 30 days, with a comment that says how to bring them back. Those of Renovate stay, and those with *On hold* ticked in the description.
* It deletes branches that are in `main` already or had no commit for 30 days. It keeps `main`, protected branches, every branch with an open pull request here or in the author's repository,
  and the names in `KEEP_BRANCHES`.

By hand it only lists them, until you switch *Only list* off. A branch comes back with the commit from the run's summary: `git push origin COMMIT:refs/heads/NAME`.
