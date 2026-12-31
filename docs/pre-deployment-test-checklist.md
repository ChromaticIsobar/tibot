# Pre-Deployment Test Checklist

Use this checklist in the secondary Telegram test chat before deploying a release.
Keep production credentials and the production database out of test runs.

Status:

- `[x]` automated check already passing
- `[ ]` manual Telegram check still required
- `Notes:` record the seed, chat, or issue link when a check is completed

## Automated baseline

- [ ] `uv run pytest -q` (136 passed at the last audit; rerun after the latest preview regression test)
- [x] `uv run ruff check src tests`
- [ ] `uv run mypy src` (currently reports existing Telegram `Bot | None` typing errors)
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
- [x] Complete a 3-player slice draft from roster to **Start** (automated service workflow).
- [x] Complete a 4-player slice draft and verify all four home placeholders say `SEAT N` (automated renderer and workflow assertions).
- [x] Complete a 5-player slice draft and verify all six hyperlane tiles are present in the final board (automated workflow assertion).
- [x] Complete a 6-player slice draft and verify the standard six-home layout (automated geometry and workflow assertions).
- [x] Confirm the empty numbered board appears only for slice generation (automated view test).
- [x] Confirm every generated slice image is posted with its summary (automated publication test).
- [x] Pick faction, slice, and seat in different orders (automated service matrix).
- [x] Pick once as the matching Telegram user and once as another joined user; verify the two log phrasings (automated log test).
- [x] Confirm the current picker uses a Telegram handle when available and a name otherwise (automated view test).
- [x] Confirm a seat pick updates the board with the player name, then faction/slice picks refresh it again (automated renderer test).
- [x] Confirm faction names are links and seed, score, and warnings are spoiler-hidden (automated view tests).
- [x] Use **Undo last choice** repeatedly, then press **Start** (automated persistence test).
- [x] Confirm seat 1 is Speaker and no random Speaker seed is shown for classic slices (automated completion matrix).

Notes:

## 2. Classic whole board

- [x] Automated completion coverage exists for 3-, 4-, 5-, and 6-player whole-board drafts.
- [x] Run 3-, 4-, 5-, and 6-player whole-board setups (automated completion matrix).
- [x] Confirm no empty board is posted before whole-board generation (automated view test).
- [x] Confirm the anonymous board is posted before the draft recap (automated message-order test).
- [x] Confirm recap faction links do not create link previews during drafting (automated view test).
- [x] Complete faction/seat drafting and press **Start** (automated completion matrix).
- [x] Confirm Speaker is randomized and the Speaker seed is spoiler-hidden (automated completion/view tests).
- [x] Complete a reroll only after **Start**; verify the previous result is retained and assignments reset (automated persistence test).
- [x] Verify reroll is unavailable after a new draft has received a pick (automated service test).

Notes:

## 3. Whole-board-only mode

- [x] Use the **Board only (Twilight's Fall)** button (automated keyboard test).
- [x] Run `/board SEED` with a fixed seed (automated board-only service test).
- [x] Confirm the setup completes without faction or seating choices (automated persistence test).
- [x] Confirm the anonymous board and seed are reproducible from the displayed seed (automated generation test).
- [x] Reroll the completed board and verify the previous result remains available (automated persistence test).

Notes:

## 4. Alliance pairing

- [x] Automated random/free pairing coverage exists for 4 and 6 players.
- [x] Automated six-player manual pairing and post-pair naming coverage exists.
- [x] Run 4-player random pairing (automated pairing matrix).
- [x] Run 4-player manual pairing (automated pairing test).
- [x] Run 6-player random pairing (automated pairing matrix).
- [x] Run 6-player manual pairing (automated pairing test).
- [x] Reject team naming before pairs exist; name a team during pairing or drafting only after
      its two members are assigned (automated naming tests).
- [x] Verify unnamed teams display `UserA & UserB` without repeating the member list (automated recap test).
- [x] Verify named teams display `Team Name: UserA & UserB` without quotation marks in the recap (automated recap test).
- [x] Have a team member and a non-member press a pair action; verify the four accountability-message variants (automated log test).
- [x] Confirm anyone may press pairing controls; membership changes only the wording (automated joined-player control test).
- [x] Confirm draft order is hidden until a seating mode is selected (automated recap test).
- [x] Verify the roster cap is six players and Alliance mode requires an even roster larger than
      two (automated validation tests).

Notes:

## 5. Alliance drafts

- [x] Automated free-seating completion coverage exists for 4 and 6 players in both modes.
- [x] Automated opposite/adjacent completion coverage exists for 4 and 6 players in both modes.
- [x] Run 4-player free seating in slices mode (automated acceptance matrix).
- [x] Run 4-player free seating in whole-board mode (automated acceptance matrix).
- [x] Run 4-player opposite seating in slices mode (automated acceptance matrix).
- [x] Run 4-player opposite seating in whole-board mode (automated acceptance matrix).
- [x] Run 4-player adjacent seating in slices mode (automated acceptance matrix).
- [x] Run 4-player adjacent seating in whole-board mode (automated acceptance matrix).
- [x] Repeat free, opposite, and adjacent whole-board drafts with 6 players (automated acceptance matrix).
- [x] Verify constrained pair order follows `1, 2, 3, 3, 2, 1, 1, 2, 3, ...` (automated snake test).
- [x] Verify faction and slice pools do not duplicate button sets (automated generation/acceptance tests).
- [x] Verify faction/slice-to-seat mapping buttons show concrete assignments (automated view test).
- [x] In adjacent mode, test invalid first seats, invalid second seats, and a choice that would leave no future matching (automated validation test).
- [x] Complete a constrained draft and verify faction/slice/seat assignments are nested under each team recap (automated recap/acceptance tests).
- [x] Undo a pair component and a mapping; verify options and the turn are restored (automated persistence test).
- [x] Restart during pairing and during drafting; verify the workflow resumes at the same turn (automated restart tests).
- [x] Confirm **Start** is required before finalization and Speaker is then randomized uniformly (automated completion matrix).

Notes:

## 6. Commands and resilience

- [x] `/help` lists the current commands and `/version` reports the package version (automated response test).
- [x] `/randomplayer` selects from the active roster and falls back to the last completed roster
      when no setup is current (automated persistence coverage).
- [x] `/choice` ignores empty lines and selects from the remaining non-empty lines (automated parser/domain tests).
- [x] `/die N` returns a value from 1 through N and rejects invalid N values (automated domain validation test).
- [x] `/roll N[dM] [TH]` rolls independent dice, defaults to d10, and reports the threshold count (automated parser/domain tests).
- [x] `/generate SEED factions=N slices=N` works during the roster phase (automated parser and service workflow tests).
- [x] Automated coverage parses `/generate` seed and pool overrides and exposes Advanced controls.
- [x] `/alliancename`, `/removeplayer`, and `/claim` reject malformed or ambiguous input clearly (automated service validation test).
- [x] `/undo` can be repeated to walk backward through the persisted choice history (automated persistence test).
- [x] `/undo PLAYER CHOICE` rewinds the requested faction, slice, or seat and later dependent choices (automated persistence test).
- [x] Press an old inline button after another action; verify it is rejected as stale and the current controls return (automated revision test).
- [x] Press the same inline button twice; verify only one choice is recorded (automated concurrency test).
- [x] Automated persistence coverage rejects duplicate concurrent presses and resumes active drafts after restart.
- [x] Start a second generation while the first is running; verify the stale result cannot overwrite the newer setup (automated concurrent-generation test).
- [x] Restart the bot during roster, pairing, draft, and completed states; verify `/setup` and `/result` recover the correct state (automated restart tests).
- [x] Delete a disposable test database and confirm the next startup creates a clean schema (automated persistence test).

Notes:

## 7. Remaining live release checks

These are intentionally manual: the mocked Telegram tests cannot verify the real Bot API,
client rendering, or the deployed service.

### 7.1 Prepare the test chat

- [x] **7.1.1** Use only the secondary bot token and secondary Telegram group. Do not use the
      production database or invite the production bot to this chat.
- [x] **7.1.2** Send `/version` and `/help`. Confirm the expected version and the commands
      currently exposed.
- [x] **7.1.3** Send `/setup new`, choose **Slices**, and use the roster controls to remove any
      leftover players. Add test users through **Join** or **Manual player**. Confirm that **Join**
      and **Leave** each leave a message trace, duplicate joins are rejected, and `/addplayer`
      remains visible as the command message. Record the seed shown by each run so failures can
      be reproduced.

Notes: 2026-12-30, secondary Telegram test chat: Join, duplicate Join rejection, Leave,
`/addplayer`, `/removeplayer`, and the refreshed roster were verified.

### 7.2 Classic slices

- [x] **7.2.1** Make a 3-player roster and start a slices setup. Confirm that the generated slice
      choices and the numbered placeholder board are posted without a redundant empty board.
      Automated coverage also verifies that each 4-player slice can be rendered in both original
      orientations.
- [x] **7.2.2** Pick faction, slice, and seat in different orders. Confirm the recap, current-picker
      handle, choice log, faction wiki links, and spoiler-hidden seed/score/warnings.
- [x] **7.2.3** Press **Undo last choice** twice, then make the choices again and press **Start**.
      Confirm that seat 1 is Speaker and that the final board is posted.
- [x] **7.2.4a** Repeat with 4 players. Confirm every unassigned home says `SEAT N`, and verify
      both matching-user and acting-for-another-user choice log phrasings.
- [x] **7.2.4b** Repeat with 5 players. Confirm all six hyperlanes are present, and verify both
      matching-user and acting-for-another-user choice log phrasings.
- [x] **7.2.4c** Repeat with 6 players. Confirm the six-home layout and verify both matching-user
      and acting-for-another-user choice log phrasings.

Notes: 2026-12-30, secondary Telegram test chat: 7.2.1–7.2.3 passed. Faction wiki links were
clickable, but recap messages showed unwanted previews; fixed in `🐛 Disable wiki previews in recaps`.

Note: The redundant empty slice board was removed and four-player even/odd slice previews were
added. The 4-, 5-, and 6-player walkthroughs are complete.

### 7.3 Classic whole board and board-only

- [x] **7.3.1** Run a 3-player whole-board setup from roster through **Start**. Confirm that no
      empty numbered board is posted first, the anonymous board and faction pool are visible,
      recap links do not preview, and the randomized Speaker is shown with a spoiler-hidden seed.
- [x] **7.3.2a** Repeat the whole-board draft with 4 players.
- [x] **7.3.2b** Repeat the whole-board draft with 6 players. Confirm the six-player geometry,
      faction/seat draft, randomized Speaker, and spoiler-hidden seed.
- [x] **7.3.3a** Run a 5-player **Board only (Twilight's Fall)** setup and confirm that it
      publishes the board without faction or seating controls. Repeating a fixed seed reproduces
      the same board.
- [x] **7.3.4** Complete a board-only reroll and use `/result` to confirm the latest result.

Note: The 3-player whole-board walkthrough passed in the secondary Telegram test chat.
The 5-player **Board only (Twilight's Fall)** button initially failed to publish its image; the
callback was fixed and the live retest passed. Its fixed-seed reproducibility and reroll were also
verified.

### 7.4 Alliance mode

- [x] **7.4.1a** After assigning pairs, verify `/alliancename "The Alliance"` and
      `/alliancename @alice "The Alliance"`; confirm unknown members and members of different
      teams are rejected, and the recap uses `The Alliance: Alice Example & Bob Example` without
      quotation marks. Passed in the secondary Telegram test chat.
- [x] **7.4.1b** Attempt team naming before pairs are assigned and confirm it is rejected without
      changing the setup. Passed in the secondary Telegram test chat.
- [x] **7.4.2a** Run both **Random pairs** and **Manual pairs** with a 4-player whole-board roster.
      Both pairing paths completed successfully in the secondary Telegram test chat.
- [x] **7.4.2b** Confirm duplicate team names are rejected. The four accountability forms are
      covered automatically by the Telegram view tests; no separate manual repetition is needed.
- [x] **7.4.2c** Confirm duplicate members are rejected, and that joined users and chat
      administrators can press pairing and pair-draft controls. Passed in the secondary Telegram
      test chat.
- [x] **7.4.3** Run a 4-player **free-seating slices** draft. Confirm player-by-player snake order,
      faction, slice, and seat choices, then press **Start** and verify seat 1 is Speaker.
      This covers the unconstrained individual draft path. Passed in the secondary Telegram test
      chat.
- [x] **7.4.4** Run a 4-player **opposite-seating slices** draft. Confirm pair turns, opposite-seat
      choices, two factions, slice choices, faction/slice mappings, pair-level undo, and **Start**.
      Confirm faction links remain clickable but the accountability log does not preview the wiki.
      Passed in the secondary Telegram test chat.
- [x] **7.4.5** Run a 4-player **adjacent-seating slices** draft. Try an invalid first seat, an
      invalid second seat, and a choice that makes the remaining matching impossible; each must be
      rejected. Complete the mapping, press **Start**, and verify the final team recap and
      seat-1 Speaker. Passed in the secondary Telegram test chat.
- [x] **7.4.6** Run a 6-player **free-seating whole-board** draft. Confirm whole-board faction/seat
      behavior, six-player alliance pairing, **Start**, and randomized Speaker at the larger
      supported roster size. Passed in the secondary Telegram test chat.
- [x] **7.4.7** Run a 6-player **adjacent-seating whole-board** draft. Confirm constrained pair
      matching, faction-to-seat mapping, restart/resume during pairing or drafting, and randomized
      Speaker. This covers the larger geometry and pair-level whole-board path. Passed in the
      secondary Telegram test chat.
- [x] **7.4.8** Run one targeted 6-player **opposite-seating whole-board** smoke test. Verify the
      available opposite pairs are `1 & 4`, `2 & 5`, and `3 & 6`, then complete the draft through
      **Start**. Do not repeat the full matrix. Passed in the secondary Telegram test chat.

The reduced matrix deliberately skips 4-player whole-board Alliance and 6-player slices: their
generator, component choices, or mapping rules are covered by the corresponding 4-player slice
and 6-player whole-board runs above. The targeted 6-player opposite smoke test remains because
its seat pairs differ from the 4-player geometry. Repeat skipped combinations only when an
exhaustive release rehearsal is desired.

### 7.5 Commands, stale controls, and recovery

- [x] **7.5.1** In a disposable roster, exercise `/generate 12345 factions=5 slices=4`, `/randomplayer`,
   `/choice` with blank lines, and `/die 6`. Check the returned values and spoiler-hidden seeds.
   Passed in the secondary Telegram test chat.
- [x] **7.5.2** Exercise `/removeplayer`, `/claim`, and `/alliancename` with an unknown name, an ambiguous name,
   missing arguments, a pre-pairing team name, and a member from a different team. Confirm each
   error is clear and the setup remains unchanged. Passed repeatedly during the secondary Telegram
   test workflows.
- [x] **7.5.3** Make draft choices, send `/undo` repeatedly, and use `/undo PLAYER` plus
   `/undo PLAYER CHOICE` for faction, slice, and seat. Confirm handle resolution and dependent choices
   are rewound in order. Confirmed during the secondary Telegram test workflows.
- [x] **7.5.4** As a Telegram chat administrator who is not in the roster, repeat `/addplayer`, `/generate`,
   one classic draft pick, one Alliance pair action, **Undo last choice**, and **Start**. Confirm
   each succeeds; repeat as a normal non-joined member and confirm each control is rejected. Confirmed
   in the secondary Telegram test chat.
- [x] **7.5.5** Press an old inline button after another action and press the same current button twice, once in
   a classic draft and once in an Alliance draft. Confirm stale and duplicate presses are rejected
   and only one choice is recorded. Passed in the secondary Telegram test chat.
- [x] **7.5.6** Start a second generation while the first is running. Confirm the older result cannot replace
   the newer setup. Restart during roster, draft, and completed states and verify `/setup` and
   `/result` recover the expected state. Passed in the secondary Telegram test chat.
- [x] **7.5.7** Try to add a seventh roster player and confirm the six-player cap is enforced. Also verify that
   3- and 5-player rosters do not offer Alliance mode, while 4- and 6-player rosters do. Confirmed in the
   secondary Telegram test chat.
- [x] **7.5.8** Complete an Alliance draft, reroll it, and verify that pairs, draft choices, Speaker, and board
   assignments reset while `/result` shows the new active draft. The previous setup remains retained in the
   reroll history, but `/result` intentionally reports the latest setup. Confirmed in the secondary Telegram
   test chat.

### 7.6 Deployment smoke test

- [ ] **7.6.1** On the deployment VM, pull the release, rebuild the image, and restart the service. Follow logs
   with `docker compose logs -f` and confirm startup, migrations, and health checks succeed.
- [ ] **7.6.2** Complete a small setup, restart the container, and confirm the `/data` database and active setup
   survive. Stop and start the container once more to verify the mounted volume is persistent.
- [ ] **7.6.3** Inspect logs for errors and confirm that neither `BOT_TOKEN` nor private message bodies appear.
   Keep the seed, chat, and any issue link in the `Notes` field below.

Notes:

## Open decisions

- The current cap is six players. Alliance eligibility is intentionally defined as any even roster
  larger than two, so future cap and geometry expansions should not require a new Alliance rule.
- Constrained Alliance drafting currently advances one component pick per snake turn, producing the endpoint-repeating sequence above.
