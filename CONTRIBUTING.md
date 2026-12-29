# Contributing to pin-guard

Issues and pull requests are welcome, especially a test file the screen
misreads: a line it lists that pins nothing, or a pinned version, tag, SHA or
digest it misses. Include the file, the line and what the action reported.

## LLM and agent contributions are welcome

You may use an LLM or coding agent. There is no separate review queue or
expectation that you rewrite its output by hand. Two conditions apply:

1. Disclose the serving model in each commit it authored:

   ```
   Co-Authored-By: <Model Name> <noreply@example.com>
   ```

   Use the plain model name, without a context-window suffix. Inspect all
   outgoing commits, not only the tip:

   ```bash
   git log --format='%h %(trailers:key=Co-Authored-By,valueonly)' origin/main..HEAD
   ```

2. Verify every behavioral claim. Paste the command, actual output and exit
   status.

## A new file is invisible until you name it

`.gitignore` denies by default and names back the files this repository
ships. Reopen a directory before allowing files inside it:

```
*
!tests/
tests/*
!tests/test_check_pin_tests.py
```

After changing ignore rules, seed a junk file in each kept directory, prove
`git check-ignore -v` ignores it, and verify every intended file is tracked.

## Getting it running

Use Python 3.15. The screen and its driver use only the standard library;
the suite needs pytest, installed from the hash-pinned manifest:

```bash
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install --require-hashes --only-binary=:all: -r requirements-test.txt
python3 -m pytest tests/ -q --tb=short -ra
```

The [tests workflow](.github/workflows/tests.yml) also runs Ruff,
pycodestyle, pylint and pyright, and runs the suite through
[test-ratchet](https://github.com/Nitjsefnie-Actions/test-ratchet), whose
`report` job gates coverage against the floor recorded in
`.github/ci-thresholds.json` and, on a push to main, commits the raised
records with the test times in `.github/test-times.json`. The size records
(`.github/size-baseline.json`) and the comment-share records
(`.github/comment-share.json`) are tightened on each push to main by the
[size baseline](.github/workflows/size-baseline.yml) and
[comment share](.github/workflows/comment-share.yml) workflows, each of which
commits any changed entry itself, or leaves it to the next push's run when
main has moved past the push it measured; a pull request need not carry them.
The [pr gate workflow](.github/workflows/pr-gate.yml) carries pr-gate's README
consumer block with two of its comments shortened, because that file's
comment-share record caps it below the block's own share.

The type gate runs through `Nitjsefnie-Actions/type-ratchet`
([types workflow](.github/workflows/types.yml)): pyright's error count is
compared against `pyright-baseline.json` and fails only when it rises. Fix the
error instead of editing the baseline, and never raise the recorded number to
admit a new one. To check a working tree as CI does, run the commands in that
action's README
[Local use](https://github.com/Nitjsefnie-Actions/type-ratchet#local-use)
section, fetching `type_ratchet.py` at the commit `.github/workflows/types.yml`
pins.

## CI conventions

The manifests under `.github/workflows/` and `requirements-lint.txt` supply
CI tools. `requirements-test.txt` supplies pytest for local runs, and in
CI only the audit reads it. None of them is a dependency of the action
itself, so both pip entries in `.github/dependabot.yml` use `ci(deps)`.

The shellcheck job in `tests.yml` already runs the secret scan on pull
requests and pushes to main. The separate `secrets.yml` runs on a
schedule to cover skipped commits without duplicating the merge check.

The freshness check runs in that `shellcheck` job rather than in a `lint.yml`:
this repository has no `lint.yml`, and `shellcheck` is already a required status
check, so a stale head is refused there without changing the ruleset.

The audit covers the requirements files at the root and under
`.github/workflows/`, including `requirements-pip-audit.txt`. It retries
the whole install so a transient failure outside pip's own retry list,
such as an HTTP 504, gets another attempt.

The actionlint job calls `download.sh` to keep curl's timeouts, retry
limits and empty-file check in one place. It checks the tarball's SHA-256
before extraction. Using `retry.sh` for pip gives the actionlint and test
jobs the same backoff on a failed install.

`.github/workflows/requirements.txt` groups zizmor, PyYAML and Ruff so
Dependabot can update their pins and hashes in one file. If a hash needs
a manual update, the header gives one command to download all three
tools for the current platform.
`actionlint.yml` installs the whole file and uses PyYAML to wrap the
composite steps for actionlint. The test matrix needs only Ruff from
that file, so `tests.yml` extracts its pin and hashes.

Zizmor runs once, without a retry loop, because it already
retries a GitHub REST API request up to three times on a 5xx, 408 or 429
response. Any other audit error, such as a failed connection, fails the
job, which is then re-run by hand.

The coverage report keeps the `ubuntu-latest` cell because that key
selects the recorded timings in `.github/test-times.json`.

## Commit messages

Every commit message follows Conventional Commits:

```
type(scope)!: subject
```

The type is one of `build`, `chore`, `ci`, `docs`, `feat`, `fix`, `perf`,
`refactor`, `revert`, `style`, `test`; the scope and `!` are optional. A
breaking change carries `!`. Review checks that each type and `!` match the
change, and a wrong message is reworded before the merge.

Messages automation writes follow it too: Dependabot's are
`ci(deps): bump …`, and test-ratchet's is
`chore(ratchet): update the test-ratchet records`.

## Issues

Use the [issue form](.github/ISSUE_TEMPLATE/issue.md). Comment `/claim` on an
open unassigned issue before you start, then confirm your login appears in
its assignees.

## Pull requests

Keep changes small and single-purpose. Claim the issue first, name it in the
pull request's Related Issues and Pull Requests section, and follow the
[pull request template](.github/PULL_REQUEST_TEMPLATE.md). Author and commit
with an email linked to your GitHub account: the pull request gate checks that
every commit's author and committer resolve to you, or that the commit carries
a `Co-Authored-By:` trailer whose email does. File a second defect separately
rather than expanding the patch.

Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md).
