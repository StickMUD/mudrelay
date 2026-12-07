# mudrelay: rules for contributors and coding agents

`mudrelay` is a small WebSocket relay that a MUD runs for itself. It accepts
WebSocket connections behind the game's own TLS proxy and copies the unchanged
telnet byte stream to and from one configured game port over loopback.

## Public repository, private game

This repo is public and StickMUD's game repo is private. Never put StickMUD file
paths, identifiers or internals in code, docs, commits, issues or pull requests
here.

## Where things are

- Requirements: [issue #1](https://github.com/StickMUD/mudrelay/issues/1).
- Design: `docs/superpowers/specs/2026-12-06-first-release-design.md`.
- Implementation plan: `docs/superpowers/plans/2026-12-06-first-release.md`.
- Model for layout and conventions: the sibling project
  [`mudauth`](https://github.com/StickMUD/mudauth). Read it; do not change it
  from here.

## Commands

    python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"   # once
    .venv/bin/pytest -q                                           # tests
    .venv/bin/ruff check src tests                                # lint
    .venv/bin/python -m build && .venv/bin/twine check dist/*     # package

Both the tests and ruff must pass before a pull request is opened. CI runs them
on Python 3.11 to 3.14.

## How work is done

- Tests first. Write the test, run it and watch it fail for the reason you
  expect, then write the code that makes it pass.
- Make the change that was asked for. Do not refactor, reformat or document
  code you are not otherwise changing.
- The relay copies bytes. It never parses or takes part in telnet negotiation.
- Nothing in a request may influence where the relay connects.
- Never log a payload byte, a request path or a query string: the stream
  carries passwords and sign-in tokens. Values taken from a request are logged
  through `repr` and truncated.

## Commits and pull requests

- Sign off every commit (`git commit -s`). CI rejects a pull request containing
  a commit without a `Signed-off-by` trailer, merge commits included. To bring
  a branch up to date, run `git merge --signoff main` locally. GitHub's "Update
  branch" button makes an unsigned merge commit. Dependabot's pull requests are
  exempt, since a bot cannot certify the DCO.
- Conventional Commit subjects: `feat:`, `fix:`, `docs:`, `test:`, `chore:`.
- No AI-tool attribution lines (`Co-Authored-By`, "Generated with") in commits
  or pull requests.
- Push branches to a fork and open pull requests against `StickMUD/mudrelay`
  `main`. One pull request per change. The maintainer squash-merges.
- Never force-push, skip hooks or rewrite shared history.
