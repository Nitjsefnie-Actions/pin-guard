# Security

Report vulnerabilities privately through a
[security advisory on this repository](https://github.com/Nitjsefnie-Actions/pin-guard/security/advisories/new),
not the public issue tracker. Include the action commit SHA, the calling
workflow, the pull request's changed files and the observed behavior needed to
reproduce the problem. Reproduce only in a repository you control.

In scope are the action and this repository's workflows. The action is meant
to run on `pull_request_target` with a token that can write to pull requests,
so the pull request's paths, diff and file contents are untrusted data. The
highest-value reports show pull-request content being executed, the token
leaking, or that content making the action write anything but its own review
and status comments or render live markup in them.

Executable code comes only from the pinned action's `github.action_path`; the
action never checks out or executes pull-request code.

A pin the screen misses, or a line it lists that pins nothing, is not a
vulnerability: the screen is a listing, never a verdict. Report it as a public
issue, as [CONTRIBUTING.md](CONTRIBUTING.md) describes.

## What happens after you report

A report is acknowledged within three working days and assessed within ten:
whether it reproduces, what it affects and, if it is accepted, roughly when a
fix will land. If the assessment takes longer, or the report is declined, you
are told why. The project has one maintainer, so these times depend on that
person being available.

Disclosure is coordinated with you. A fix is released before any public
description, and the advisory credits you unless you ask otherwise. You are
never asked to hold a report for more than ninety days.
