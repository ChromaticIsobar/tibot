CREATE TABLE IF NOT EXISTS alliance_actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    pair_id INTEGER,
    turn_index INTEGER NOT NULL,
    step TEXT NOT NULL,
    value TEXT NOT NULL,
    actor_user_id INTEGER,
    undone INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS alliance_actions_game_id
ON alliance_actions(game_id, id);

INSERT INTO schema_versions(version) VALUES (4);
