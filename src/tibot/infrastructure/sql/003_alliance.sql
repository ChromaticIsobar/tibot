UPDATE games
SET status = 'archived', revision = revision + 1, updated_at = CURRENT_TIMESTAMP
WHERE status = 'drafting';

ALTER TABLE games ADD COLUMN alliance_json TEXT;

CREATE TABLE IF NOT EXISTS alliance_pairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    game_id INTEGER NOT NULL REFERENCES games(id) ON DELETE CASCADE,
    pair_index INTEGER NOT NULL,
    team_name TEXT,
    UNIQUE(game_id, pair_index)
);

CREATE TABLE IF NOT EXISTS alliance_pair_members (
    pair_id INTEGER NOT NULL REFERENCES alliance_pairs(id) ON DELETE CASCADE,
    player_id INTEGER NOT NULL REFERENCES players(id) ON DELETE CASCADE,
    PRIMARY KEY(pair_id, player_id),
    UNIQUE(player_id)
);

INSERT INTO schema_versions(version) VALUES (3);
