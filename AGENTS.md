# TIBot Agent Conventions

This file is for coding agents working in this repository. Follow the existing code and
commit history before introducing a new pattern.

## Project shape

- TIBot is a Python 3.12 Telegram bot using `aiogram 3`, Pillow, SQLite, and `uv`.
- Keep the layers separate: domain logic must not depend on Telegram or mutable persistence;
  application services coordinate workflows; infrastructure owns SQLite and resources; Telegram
  handlers/views own callbacks, keyboards, and message publication.
- Keep source files focused. Put alliance-specific code under `src/tibot/application/alliance/`
  and apply the same principle to other domains when a module becomes large.
- Keep SQL statements in packaged `.sql` migration/resource files, separate from Python source.
- The old `TwilightImperiumGM` repository is a behavioral and selected-asset reference only. Do
  not import its Python package. Canonical TI4 content comes from the pinned `modules/ti4`
  submodule.

## Git flow

- `main` must remain releasable; `develop` is the integration branch.
- Create work from `develop` on `feature/<topic>`, `fix/<topic>`, or `release/<version>`.
- Keep commits small and logically independent. Use gitmoji-style messages, for example:
  `✨ Add roster controls`, `✅ Test snake draft`, `📝 Update release checklist`.
- Separate repository setup, assets, domain changes, persistence, UI increments, tests, and
  deployment changes into separate commits whenever practical.
- Merge completed branches into `develop` with `--no-ff` and use a descriptive subject in the
  established form `:twisted_rightwards_arrows: <action>`, for example
  `:twisted_rightwards_arrows: Complete pre-deployment verification`. Do not use the generic
  `Merge branch ...` subject.
- Merge release branches into `main`, tag semantic versions, and keep `main` deployable.
- Inspect `git status` and the diff before every commit. Never reset, checkout, or delete work
  that another contributor or agent may have made.

## Python and checks

Use `uv` for environment and command management. Prefer the bash commands documented in the
README:

```bash
uv sync
uv run pytest -q
uv run ruff check src tests
uv run mypy src
uv lock --check
```

Use a workspace-local cache when the environment cannot access the default cache:
`UV_CACHE_DIR="$PWD/.uv-cache"`.

Run focused tests while iterating, then run the full suite before finishing. For changes that
touch packaging or deployment, also build the Docker image, validate Compose, and run the
in-container smoke test. Update `docs/pre-deployment-test-checklist.md` when coverage or a
manual release check changes; do not mark a real Telegram walkthrough as complete merely because
its mocked test passes.

## Telegram and workflow rules

- SQLite is the authoritative workflow state. Telegram FSM state is transient navigation only.
- Protect callbacks with persisted status/revision checks; duplicate and stale presses must not
  record a second choice. Remove stale controls promptly and put the refreshed UI at the bottom
  after generated media and choice-log messages.
- Keep choice messages as a lightweight accountability log. Controls are group-owned: any joined
  player or Telegram chat administrator may press them, while the message wording identifies
  whether the actor is the selected player/team member or is acting for someone else.
- Hide complete seed lines, scores, and warnings with Telegram spoilers. Faction names must use
  the maintained wiki-link reference, including irregular links.
- Preserve deterministic seeds and persist reroll history. A failed generation must leave the
  previous workflow state intact and expose a retry path.
- Classic slices use the player-count-specific geometry and seat 1 as Speaker. Classic whole
  boards randomize Speaker after drafting. Alliance drafts support 4 and 6 players; 8-player
  pairing may be accepted, but generation must fail clearly until 8-player geometry exists.

## Secrets, assets, and data

- Never commit tokens, databases, private chat exports, or friends' names. `.token*` files are
  local-only and ignored. Use synthetic names in tests and documentation.
- Keep the TI4 submodule at the reviewed pinned revision unless a dedicated dependency update is
  requested. Do not duplicate its canonical JSON or tile images.
- Project-owned renderer assets copied from the old repository must retain an origin note in the
  README or asset notice.

## Documentation and handoff

- README run instructions are bash-oriented and should include practical local, Docker, database,
  restart, and cleanup commands.
- Prefer concrete examples for user-facing commands, especially `/undo`, `/generate`, and
  `/alliancename`.
- Before handing work back, report what was changed, which checks ran, any manual checks still
  outstanding, and the commit(s) created. Keep the worktree clean unless an unfinished change is
  explicitly being handed off.
