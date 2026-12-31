#!/usr/bin/env python3
"""The action's runner: screen the pull request's head, deliver its findings, post the status.

Read entirely from the environment the action's run step passes (inputs are
data: none becomes shell program text), runs the repository's pin-test
screen at the PR head through `screen_run`, and delivers the outcome:

  - The sticky status comment is always upserted; it names the screened
    head, the candidate count and each candidate as `path:line`, and it
    states why the job failed whenever it does. The job log does when
    GitHub refuses it.
  - Candidates whose anchor line is on the PR diff become review line
    comments, the rest are listed in the review body; the review carries
    only candidates not already commented by the action at this head.
    The action never resolves or dismisses a thread itself.

The action's identity is the login its configured token posts as.

Exit code 0: a completed screen was delivered — clean, or candidates with
`PIN_GUARD_FAIL_ON_CANDIDATES` off. Exit code 1: candidates with it on, a
screen that could not run, a truncated status comment, or any
GitHub-surface failure — never the bare presence of candidates.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / 'scripts' / 'ci'))

from pr_diff import diff_rows, output
from review_submit import MARKER, current_bot_comments, plan_comments, submit_review
from screen_run import ScreenOutcome, run_screen
from status_comment import inert, upsert_status


def gh(*args, stdin=None):
    """The GitHub seam: `gh`, a write's payload on stdin."""
    return output(['gh', *args], stdin=None if stdin is None else stdin.encode())


def diffable_lines(repo, pr):
    """The `(path, added line)` pairs an inline comment can anchor on.

    Reads the PR's files, every page, and counts each patch's added lines;
    a file without a patch (binary, too large) yields none.
    """
    pages = json.loads(gh('api', f'repos/{repo}/pulls/{pr}/files?per_page=100', '--paginate', '--slurp'))
    diffable = set()
    for item in (file for page in pages for file in page):
        rows = diff_rows(f'+++ b/_\n{item.get("patch") or ""}')
        diffable.update((item['filename'], line) for _, line, kind, _ in rows if kind == '+')
    return diffable


def deliver(repo, pr, head_sha, candidates, bot_login):
    """Comment the head's candidates: inline on the diff, the rest in the review body.

    The review body carries MARKER on its own line: current_bot_comments
    recognises the action's own earlier comments only under a parent review
    whose body does, so a markerless body would re-comment every candidate
    on every later head.
    """
    existing = current_bot_comments(gh, repo, pr, head_sha, bot_login)
    inline, body_only = plan_comments(candidates, existing, diffable_lines(repo, pr))
    if not inline and not body_only:
        return
    body = '\n'.join([MARKER, *(f'- {inert(f"{path}:{line}")}' for path, line, _ in body_only)])
    submit_review(gh, repo, pr, head_sha, body, inline, bot_login)


def reason(error):
    """The error and its command's stderr."""
    stderr = getattr(error, 'stderr', None)
    return f'{error}: {stderr.strip()}' if stderr else str(error)


def main():
    repo = os.environ.get('PIN_GUARD_REPO', '')
    number = os.environ.get('PIN_GUARD_PR_NUMBER', '')
    if not repo or not number:
        print('pin-guard: PIN_GUARD_REPO and PIN_GUARD_PR_NUMBER are both required '
              '(run this action on a pull request event); nothing was screened, '
              'no GitHub call was made.', file=sys.stderr)
        return 1
    try:
        pr = int(number)
    except ValueError:
        print(f'pin-guard: PIN_GUARD_PR_NUMBER must be a number, got {number!r}.', file=sys.stderr)
        return 1
    token = os.environ.get('PIN_GUARD_GITHUB_TOKEN', '')
    head_sha = os.environ.get('PIN_GUARD_HEAD_SHA', '')
    fail_on = os.environ.get('PIN_GUARD_FAIL_ON_CANDIDATES', '') == 'true'

    # Known for the workflow's own token; read for a user token. GET /user
    # answers 403 for an installation token, so the default never calls it,
    # and a token that is neither fails closed here.
    if os.environ.get('PIN_GUARD_DEFAULT_TOKEN', '') == 'true':
        login = 'github-actions[bot]'
    else:
        try:
            login = json.loads(gh('api', 'user'))['login']
        except Exception as probe:
            print(f'pin-guard: the token could not be identified ({reason(probe)}); no screen ran '
                  'and no comment was read or posted.', file=sys.stderr)
            return 1

    # The screen reads the PR at its CURRENT head through the API, while the
    # event's SHA labels the review and the status: screen only when they are
    # still the same commit; a push landing mid-screen must never be labeled
    # with the event's SHA. The REST field is `head.sha` (`headRefOid` is the
    # `gh pr view --json` spelling).
    try:
        current = json.loads(gh('api', f'repos/{repo}/pulls/{pr}'))['head']['sha']
    except Exception as probe:
        outcome = ScreenOutcome('could-not-screen', (), f'the pull request head could not be read: {reason(probe)}')
    else:
        if current != head_sha:
            outcome = ScreenOutcome(
                'could-not-screen', (),
                f'the pull request head moved since the event: the event head was {head_sha}, '
                f'the pull request head is now {current}')
        else:
            outcome = run_screen(repo, pr, token=token)
            try:
                rescreened = json.loads(gh('api', f'repos/{repo}/pulls/{pr}'))['head']['sha']
            except Exception as probe:
                outcome = ScreenOutcome('could-not-screen', (),
                                        f'the pull request head could not be read after the screen: {reason(probe)}')
            else:
                if rescreened != current:
                    outcome = ScreenOutcome(
                        'could-not-screen', (),
                        f'the pull request head moved while the screen ran: it was screened at {current}, '
                        f'the pull request head is now {rescreened}')

    candidates, error = (), ''
    if outcome.status == 'clean':
        pass
    elif outcome.status in ('candidates', 'could-not-screen'):
        candidates = outcome.candidates
        if candidates:
            try:
                deliver(repo, pr, head_sha, candidates, login)
            except Exception as delivery:  # stated in the status comment, never silent
                error = f'the review could not be posted: {reason(delivery)}'
        if outcome.status == 'could-not-screen':
            screen_failure = (f'{len(outcome.unscreened)} file(s) could not be screened: '
                              + ', '.join(f'{name}: {why}' for name, why in outcome.unscreened)
                              ) if outcome.unscreened else outcome.detail
            error = f'{screen_failure}; {error}' if error else screen_failure
    else:
        # Fail closed: an unknown status must never read as a clean screen.
        error = f'the screen reported an unknown status {outcome.status!r}'

    try:
        _, _, truncated = upsert_status(gh, repo, pr, head_sha, candidates, bot_login=login,
                                        clean=outcome.status == 'clean', error=error or None,
                                        outcome=outcome.status)
    except Exception as refusal:
        stated = f'the status comment could not be delivered: {reason(refusal)}' + (f'; {error}' if error else '')
        print('pin-guard:', ' '.join(stated.split()), file=sys.stderr)
        return 1
    if error or outcome.status == 'could-not-screen' or truncated:
        return 1
    if candidates and fail_on:
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
