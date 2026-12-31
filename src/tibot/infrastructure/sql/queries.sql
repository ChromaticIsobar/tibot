-- name: archive_active_games
UPDATE games SET status='archived', revision=revision+1
WHERE chat_id=? AND status IN ('roster','pairing','drafting');

-- name: create_game
INSERT INTO games(chat_id, mode, status, created_by) VALUES (?, ?, ?, ?);

-- name: get_active_game_id
SELECT id FROM games WHERE chat_id=? AND status IN ('roster','pairing','drafting')
ORDER BY id DESC LIMIT 1;

-- name: get_latest_game_id
SELECT id FROM games WHERE chat_id=? ORDER BY id DESC LIMIT 1;

-- name: get_latest_completed_game_id
SELECT id FROM games WHERE chat_id=? AND status='complete'
ORDER BY id DESC LIMIT 1;

-- name: list_roster_games
SELECT id, chat_id FROM games WHERE status='roster' ORDER BY id DESC;

-- name: get_game
SELECT * FROM games WHERE id=?;

-- name: get_players
SELECT * FROM players WHERE game_id=? ORDER BY id;

-- name: get_game_status
SELECT status FROM games WHERE id=?;

-- name: count_players
SELECT COUNT(*) AS count FROM players WHERE game_id=?;

-- name: add_player
INSERT INTO players(game_id, display_name, telegram_user_id, telegram_username)
VALUES (?, ?, ?, ?);

-- name: remove_user
DELETE FROM players WHERE game_id=? AND telegram_user_id=?
AND EXISTS(SELECT 1 FROM games WHERE id=? AND status='roster');

-- name: remove_player_by_name
DELETE FROM players WHERE game_id=? AND display_name=? COLLATE NOCASE
AND EXISTS(SELECT 1 FROM games WHERE id=? AND status='roster' AND revision=?);

-- name: claim_player
UPDATE players SET telegram_user_id=?, telegram_username=?
WHERE game_id=? AND display_name=? COLLATE NOCASE AND telegram_user_id IS NULL;

-- name: save_generation
UPDATE games
SET previous_setup_json=setup_json, setup_json=?, seed=?, status=?, draft_order_json=?,
    draft_pick_index=?, revision=revision+1, updated_at=CURRENT_TIMESTAMP
WHERE id=? AND revision=?;

-- name: retire_results
UPDATE results SET is_current=0 WHERE game_id=?;

-- name: add_result
INSERT INTO results(game_id, seed, payload_json) VALUES (?, ?, ?);

-- name: clear_options
DELETE FROM generated_options WHERE game_id=?;

-- name: add_faction_option
INSERT INTO generated_options VALUES (?, 'faction', ?, ?, 1);

-- name: add_slice_option
INSERT INTO generated_options VALUES (?, 'slice', ?, ?, 1);

-- name: add_seat_option
INSERT INTO generated_options VALUES (?, 'seat', ?, '{}', 1);

-- name: get_draft
SELECT draft_order_json, draft_pick_index, mode FROM games WHERE id=?;

-- name: save_alliance
UPDATE games SET alliance_json=?, status=?, draft_order_json=?, draft_pick_index=?,
revision=revision+1, updated_at=CURRENT_TIMESTAMP
WHERE id=? AND revision=?;

-- name: clear_alliance_pairs
DELETE FROM alliance_pairs WHERE game_id=?;

-- name: add_alliance_pair
INSERT INTO alliance_pairs(game_id, pair_index, team_name) VALUES (?, ?, ?);

-- name: add_alliance_member
INSERT INTO alliance_pair_members(pair_id, player_id) VALUES (?, ?);

-- name: add_alliance_action
INSERT INTO alliance_actions(game_id, pair_id, turn_index, step, value, actor_user_id)
VALUES (?, ?, ?, ?, ?, ?);

-- name: undo_alliance_action
UPDATE alliance_actions SET undone=1
WHERE id=(
    SELECT id FROM alliance_actions
    WHERE game_id=? AND undone=0
    ORDER BY id DESC LIMIT 1
);

-- name: set_alliance_name
UPDATE alliance_pairs SET team_name=? WHERE id=?;

-- name: finalize_setup
UPDATE games SET setup_json=?, status='complete', revision=revision+1,
updated_at=CURRENT_TIMESTAMP WHERE id=? AND revision=? AND status='drafting';

-- name: update_current_result
UPDATE results SET payload_json=? WHERE game_id=? AND is_current=1;

-- name: get_available_options
SELECT option_key FROM generated_options WHERE game_id=? AND kind=? AND available=1
ORDER BY option_key COLLATE NOCASE;

-- name: consume_option
UPDATE generated_options SET available=0
WHERE game_id=? AND kind=? AND option_key=? AND available=1;

-- name: set_player_faction
UPDATE players SET faction=? WHERE id=?;

-- name: set_player_slice
UPDATE players SET slice_id=? WHERE id=?;

-- name: set_player_seat
UPDATE players SET seat=? WHERE id=?;

-- name: add_draft_pick
INSERT INTO draft_picks(game_id, player_id, kind, option_key, picked_by)
VALUES (?, ?, ?, ?, ?);

-- name: find_draft_pick
SELECT dp.id FROM draft_picks AS dp
JOIN players AS p ON p.id=dp.player_id
JOIN games AS g ON g.id=dp.game_id
WHERE dp.game_id=? AND p.display_name=? COLLATE NOCASE AND dp.kind=?
AND g.status='drafting' AND g.revision=?
ORDER BY dp.id DESC LIMIT 1;

-- name: get_last_draft_pick
SELECT p.display_name, dp.kind FROM draft_picks AS dp
JOIN players AS p ON p.id=dp.player_id
JOIN games AS g ON g.id=dp.game_id
WHERE dp.game_id=? AND g.status='drafting' AND g.revision=?
ORDER BY dp.id DESC LIMIT 1;

-- name: get_last_player_draft_pick
SELECT p.display_name, dp.kind FROM draft_picks AS dp
JOIN players AS p ON p.id=dp.player_id
JOIN games AS g ON g.id=dp.game_id
WHERE dp.game_id=? AND p.display_name=? COLLATE NOCASE
AND g.status='drafting' AND g.revision=?
ORDER BY dp.id DESC LIMIT 1;

-- name: get_rewound_picks
SELECT id, player_id, kind, option_key FROM draft_picks
WHERE game_id=? AND id>=? ORDER BY id;

-- name: count_picks_before
SELECT COUNT(*) AS count FROM draft_picks WHERE game_id=? AND id<?;

-- name: restore_option
UPDATE generated_options SET available=1
WHERE game_id=? AND kind=? AND option_key=?;

-- name: clear_player_faction
UPDATE players SET faction=NULL WHERE id=?;

-- name: clear_player_slice
UPDATE players SET slice_id=NULL WHERE id=?;

-- name: clear_player_seat
UPDATE players SET seat=NULL WHERE id=?;

-- name: delete_rewound_picks
DELETE FROM draft_picks WHERE game_id=? AND id>=?;

-- name: rewind_draft
UPDATE games SET draft_pick_index=?, revision=revision+1, updated_at=CURRENT_TIMESTAMP
WHERE id=? AND revision=? AND status='drafting';

-- name: advance_draft
UPDATE games SET draft_pick_index=?, status=?, revision=revision+1,
updated_at=CURRENT_TIMESTAMP WHERE id=? AND revision=?;

-- name: cancel_game
UPDATE games SET status='cancelled', revision=revision+1 WHERE id=? AND revision=?;

-- name: bump_game
UPDATE games SET revision=revision+1, updated_at=CURRENT_TIMESTAMP WHERE id=?;

-- name: reset_player_picks
UPDATE players SET faction=NULL, slice_id=NULL, seat=NULL WHERE game_id=?;

-- name: clear_draft_picks
DELETE FROM draft_picks WHERE game_id=?;

-- name: reset_completed_game
UPDATE games SET status='roster', revision=revision+1, draft_order_json=NULL,
draft_pick_index=0, alliance_json=NULL
WHERE id=? AND revision=? AND status='complete';

-- name: clear_alliance_actions
DELETE FROM alliance_actions WHERE game_id=?;

-- name: healthcheck
SELECT version FROM schema_versions ORDER BY version DESC LIMIT 1;
