# Pre-Deployment Test Checklist

Use this checklist in the secondary Telegram test chat before deploying a release.
Keep production credentials and the production database out of test runs.

Status:

- `[x]` automated check already passing
- `[ ]` manual Telegram check still required
- `Notes:` record the seed, chat, or issue link when a check is completed

## Automated baseline

- [x] `uv run pytest -q` (114 tests passing at the last audit)
- [x] `uv run ruff check src tests`
- [x] `uv run mypy src`
- [x] `uv lock --check`
- [x] 3-, 4-, 5-, and 6-player geometry, composition, reproducibility, and rendering tests
- [x] Classic persistence, restart/resume, stale revisions, undo, reroll, and board-only tests
- [x] Classic slice and whole-board completion matrix for 3, 4, 5, and 6 players
- [x] Alliance random/manual pairing, opposite/adjacent draft, mapping, naming, and persistence tests
- [x] Alliance free-seating completion coverage for 4 and 6 players in slices and whole-board modes
- [x] Six-player manual pairing and post-pair team naming coverage
- [x] Alliance opposite/adjacent completion matrix for 4 and 6 players in slices and whole-board modes
- [x] Concurrent duplicate-press and active-draft restart/resume coverage
- [x] Telegram view tests for faction links, spoilers, recap text, keyboards, and choice logs
- [x] Command argument parsing and Advanced roster keyboard coverage
- [x] Docker image build, Compose validation, and in-container smoke test

## 1. Classic slices

- [x] Automated completion coverage exists for 3-, 4-, 5-, and 6-player slice drafts.
- [x] Complete a 3-player slice draft from roster to **Start** (automated service workflow; live Telegram walkthrough still pending).
- [x] Complete a 4-player slice draft and verify all four home placeholders say `SEAT N` (automated renderer and workflow assertions; live Telegram walkthrough still pending).
- [x] Complete a 5-player slice draft and verify all six hyperlane tiles are present in the final board (automated workflow assertion; live Telegram walkthrough still pending).
- [x] Complete a 6-player slice draft and verify the standard six-home layout (automated geometry and workflow assertions; live Telegram walkthrough still pending).
- [ ] Confirm the empty numbered board appears only for slice generation.
- [ ] Confirm every generated slice image is posted with its summary.
- [ ] Pick faction, slice, and seat in different orders.
- [ ] Pick once as the matching Telegram user and once as another joined user; verify the two log phrasings.
- [ ] Confirm the current picker uses a Telegram handle when available and a name otherwise.
- [ ] Confirm a seat pick updates the board with the player name, then faction/slice picks refresh it again.
- [ ] Confirm faction names are links and seed, score, and warnings are spoiler-hidden.
- [ ] Use **Undo last choice** repeatedly, then press **Start**.
- [ ] Confirm seat 1 is Speaker and no random Speaker seed is shown for classic slices.

Notes:

## 2. Classic whole board

- [x] Automated completion coverage exists for 3-, 4-, 5-, and 6-player whole-board drafts.
- [ ] Run 3-, 4-, 5-, and 6-player whole-board setups.
- [ ] Confirm no empty board is posted before whole-board generation.
- [ ] Confirm the anonymous board is posted before the draft recap.
- [ ] Confirm recap faction links do not create link previews during drafting.
- [ ] Complete faction/seat drafting and press **Start**.
- [ ] Confirm Speaker is randomized and the Speaker seed is spoiler-hidden.
- [ ] Complete a reroll only after **Start**; verify the previous result is retained and assignments reset.
- [ ] Verify reroll is unavailable after a new draft has received a pick.

Notes:

## 3. Whole-board-only mode

- [ ] Use the **Board only (Twilight's Fall)** button.
- [ ] Run `/board SEED` with a fixed seed.
- [ ] Confirm the setup completes without faction or seating choices.
- [ ] Confirm the anonymous board and seed are reproducible from the displayed seed.
- [ ] Reroll the completed board and verify the previous result remains available.

Notes:

## 4. Alliance pairing

- [x] Automated random/free pairing coverage exists for 4 and 6 players.
- [x] Automated six-player manual pairing and post-pair naming coverage exists.
- [ ] Run 4-player random pairing.
- [ ] Run 4-player manual pairing.
- [ ] Run 6-player random pairing.
- [ ] Run 6-player manual pairing.
- [ ] Name a team before pairing, during pairing, and after pairing.
- [ ] Verify unnamed teams display `UserA & UserB` without repeating the member list.
- [ ] Verify named teams display `Team Name: UserA & UserB` without quotation marks in the recap.
- [ ] Have a team member and a non-member press a pair action; verify the four accountability-message variants.
- [ ] Confirm anyone may press pairing controls; membership changes only the wording.
- [ ] Confirm draft order is hidden until a seating mode is selected.
- [ ] Verify an 8-player roster is rejected early with the clear unsupported-generation message.

Notes:

## 5. Alliance drafts

- [x] Automated free-seating completion coverage exists for 4 and 6 players in both modes.
- [x] Automated opposite/adjacent completion coverage exists for 4 and 6 players in both modes.
- [ ] Run 4-player free seating in slices mode.
- [ ] Run 4-player free seating in whole-board mode.
- [ ] Run 4-player opposite seating in slices mode.
- [ ] Run 4-player opposite seating in whole-board mode.
- [ ] Run 4-player adjacent seating in slices mode.
- [ ] Run 4-player adjacent seating in whole-board mode.
- [ ] Repeat free, opposite, and adjacent whole-board drafts with 6 players.
- [ ] Verify constrained pair order follows `1, 2, 3, 3, 2, 1, 1, 2, 3, ...`.
- [ ] Verify faction and slice pools do not duplicate button sets.
- [ ] Verify faction/slice-to-seat mapping buttons show concrete assignments.
- [ ] In adjacent mode, test invalid first seats, invalid second seats, and a choice that would leave no future matching.
- [ ] Complete a constrained draft and verify faction/slice/seat assignments are nested under each team recap.
- [ ] Undo a pair component and a mapping; verify options and the turn are restored.
- [ ] Restart during pairing and during drafting; verify the workflow resumes at the same turn.
- [ ] Confirm **Start** is required before finalization and Speaker is then randomized uniformly.

Notes:

## 6. Commands and resilience

- [x] `/help` lists the current commands and `/version` reports the package version (automated response test).
- [x] `/randomplayer` selects only from the active roster (automated roster test).
- [x] `/choice` ignores empty lines and selects from the remaining non-empty lines (automated parser/domain tests).
- [x] `/die N` returns a value from 1 through N and rejects invalid N values (automated domain validation test).
- [x] `/generate SEED factions=N slices=N` works during the roster phase (automated parser and service workflow tests).
- [x] Automated coverage parses `/generate` seed and pool overrides and exposes Advanced controls.
- [ ] `/alliancename`, `/removeplayer`, and `/claim` reject malformed or ambiguous input clearly.
- [ ] `/undo` can be repeated to walk backward through the persisted choice history.
- [ ] `/undo PLAYER CHOICE` rewinds the requested faction, slice, or seat and later dependent choices.
- [ ] Press an old inline button after another action; verify it is rejected as stale and the current controls return.
- [ ] Press the same inline button twice; verify only one choice is recorded.
- [x] Automated persistence coverage rejects duplicate concurrent presses and resumes active drafts after restart.
- [ ] Start a second generation while the first is running; verify the stale result cannot overwrite the newer setup.
- [ ] Restart the bot during roster, pairing, draft, and completed states; verify `/setup` and `/result` recover the correct state.
- [ ] Delete a disposable test database and confirm the next startup creates a clean schema.

Notes:

## Open decisions

- 8-player Alliance mode intentionally remains an early rejection until 8-player geometry exists.
- Constrained Alliance drafting currently advances one component pick per snake turn, producing the endpoint-repeating sequence above.
