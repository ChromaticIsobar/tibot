"""SQLite repository for durable setup workflows."""

from __future__ import annotations

import asyncio
import json
from importlib import resources
from pathlib import Path

import aiosqlite

from tibot.domain.models import (
    AllianceState,
    DraftState,
    Game,
    GameMode,
    GameStatus,
    GeneratedSetup,
    PickKind,
    Player,
    alliance_from_json,
)
from tibot.infrastructure.sql_loader import load_queries

SQL = load_queries()

class ConflictError(RuntimeError):
    """The requested state transition lost an optimistic concurrency race."""


class GameRepository:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._connection: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def open(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = await aiosqlite.connect(self.path)
        self._connection.row_factory = aiosqlite.Row
        sql_root = resources.files("tibot.infrastructure.sql")
        configure_sql = sql_root.joinpath("configure.sql").read_text(encoding="utf-8")
        await self._connection.executescript(configure_sql)
        initial_sql = sql_root.joinpath("001_initial.sql").read_text(encoding="utf-8")
        await self._connection.executescript(initial_sql)
        version_cursor = await self._connection.execute(SQL["healthcheck"])
        version_row = await version_cursor.fetchone()
        version = int(version_row["version"]) if version_row else 1
        versions_cursor = await self._connection.execute(
            "SELECT version FROM schema_versions"
        )
        applied_versions = {int(row["version"]) for row in await versions_cursor.fetchall()}
        if 2 not in applied_versions:
            archive_sql = sql_root.joinpath("002_archive_incompatible_drafts.sql")
            await self._connection.executescript(archive_sql.read_text(encoding="utf-8"))
            applied_versions.add(2)
            version = max(version, 2)
        migrations = sorted(
            (item for item in sql_root.iterdir() if item.name[:3].isdigit()),
            key=lambda item: item.name,
        )
        for migration in migrations:
            migration_version = int(migration.name[:3])
            if migration_version > version:
                await self._connection.executescript(migration.read_text(encoding="utf-8"))
        await self._connection.commit()

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    @property
    def connection(self) -> aiosqlite.Connection:
        if self._connection is None:
            raise RuntimeError("Repository is not open")
        return self._connection

    async def create_game(self, chat_id: int, creator_id: int, mode: GameMode) -> Game:
        async with self._lock:
            await self.connection.execute(
                SQL["archive_active_games"],
                (chat_id,),
            )
            cursor = await self.connection.execute(
                SQL["create_game"],
                (chat_id, mode.value, GameStatus.ROSTER.value, creator_id),
            )
            await self.connection.commit()
            game_id = cursor.lastrowid
            assert game_id is not None
        game = await self.get_game(game_id)
        assert game is not None
        return game

    async def get_active(self, chat_id: int) -> Game | None:
        cursor = await self.connection.execute(
            SQL["get_active_game_id"],
            (chat_id,),
        )
        row = await cursor.fetchone()
        return await self.get_game(int(row["id"])) if row else None

    async def get_latest(self, chat_id: int) -> Game | None:
        cursor = await self.connection.execute(
            SQL["get_latest_game_id"], (chat_id,)
        )
        row = await cursor.fetchone()
        return await self.get_game(int(row["id"])) if row else None

    async def list_roster_games(self) -> list[tuple[int, int]]:
        cursor = await self.connection.execute(SQL["list_roster_games"])
        return [
            (int(row["id"]), int(row["chat_id"]))
            for row in await cursor.fetchall()
        ]

    async def get_game(self, game_id: int) -> Game | None:
        cursor = await self.connection.execute(SQL["get_game"], (game_id,))
        row = await cursor.fetchone()
        if row is None:
            return None
        players_cursor = await self.connection.execute(
            SQL["get_players"], (game_id,)
        )
        players = [_player_from_row(item) for item in await players_cursor.fetchall()]
        return Game(
            id=int(row["id"]),
            chat_id=int(row["chat_id"]),
            mode=GameMode(row["mode"]),
            status=GameStatus(row["status"]),
            revision=int(row["revision"]),
            created_by=int(row["created_by"]),
            players=players,
            setup=_setup_from_json(row["setup_json"]),
            previous_setup=_setup_from_json(row["previous_setup_json"]),
            alliance=alliance_from_json(row["alliance_json"]),
        )

    async def add_player(
        self,
        game_id: int,
        display_name: str,
        telegram_user_id: int | None = None,
        telegram_username: str | None = None,
    ) -> Player:
        async with self._lock:
            cursor = await self.connection.execute(
                SQL["get_game_status"], (game_id,)
            )
            row = await cursor.fetchone()
            if row is None or row["status"] != GameStatus.ROSTER.value:
                raise ValueError("Players can only be added while building the roster")
            count_cursor = await self.connection.execute(
                SQL["count_players"], (game_id,)
            )
            count_row = await count_cursor.fetchone()
            assert count_row is not None
            if int(count_row["count"]) >= 8:
                raise ValueError("A game can have at most 8 players")
            try:
                inserted = await self.connection.execute(
                    SQL["add_player"],
                    (game_id, display_name.strip(), telegram_user_id, telegram_username),
                )
            except aiosqlite.IntegrityError as exc:
                raise ValueError("That player is already in the roster") from exc
            await self._bump(game_id)
            await self.connection.commit()
            player_id = inserted.lastrowid
            assert player_id is not None
        return Player(player_id, display_name.strip(), telegram_user_id, telegram_username)

    async def remove_user(self, game_id: int, telegram_user_id: int) -> bool:
        async with self._lock:
            cursor = await self.connection.execute(
                SQL["remove_user"],
                (game_id, telegram_user_id, game_id),
            )
            if cursor.rowcount:
                await self._bump(game_id)
                await self.connection.commit()
            return bool(cursor.rowcount)

    async def remove_player_by_name(self, game: Game, name: str) -> bool:
        async with self._lock:
            cursor = await self.connection.execute(
                SQL["remove_player_by_name"],
                (game.id, name.strip(), game.id, game.revision),
            )
            if cursor.rowcount:
                await self._bump(game.id)
                await self.connection.commit()
            return bool(cursor.rowcount)

    async def claim(self, game_id: int, name: str, user_id: int, username: str | None) -> None:
        async with self._lock:
            try:
                cursor = await self.connection.execute(
                    SQL["claim_player"],
                    (user_id, username, game_id, name.strip()),
                )
            except aiosqlite.IntegrityError as exc:
                raise ValueError("You already occupy a seat") from exc
            if cursor.rowcount != 1:
                raise ValueError("No unclaimed placeholder has that name")
            await self._bump(game_id)
            await self.connection.commit()

    async def save_generation(
        self,
        game: Game,
        setup: GeneratedSetup,
        status: GameStatus,
        draft: DraftState | None = None,
    ) -> Game:
        async with self._lock:
            encoded = json.dumps(setup.to_dict(), separators=(",", ":"))
            stored_seed: int | str = (
                setup.seed if -(2**63) <= setup.seed < 2**63 else str(setup.seed)
            )
            order = json.dumps(draft.player_order) if draft else None
            cursor = await self.connection.execute(
                SQL["save_generation"],
                (
                    encoded,
                    stored_seed,
                    status.value,
                    order,
                    draft.pick_index if draft else 0,
                    game.id,
                    game.revision,
                ),
            )
            if cursor.rowcount != 1:
                await self.connection.rollback()
                raise ConflictError("This setup changed; refresh and try again")
            await self.connection.execute(
                SQL["retire_results"], (game.id,)
            )
            await self.connection.execute(
                SQL["add_result"],
                (game.id, stored_seed, encoded),
            )
            await self.connection.execute(
                SQL["clear_options"], (game.id,)
            )
            if status in {GameStatus.DRAFTING, GameStatus.PAIRING}:
                for faction in setup.factions:
                    await self.connection.execute(
                        SQL["add_faction_option"],
                        (game.id, faction.name, json.dumps({"home_system": faction.home_system})),
                    )
                for item in setup.slices:
                    await self.connection.execute(
                        SQL["add_slice_option"],
                        (game.id, str(item.id), json.dumps({"tiles": item.tiles})),
                    )
                for seat in range(1, len(game.players) + 1):
                    await self.connection.execute(
                        SQL["add_seat_option"],
                        (game.id, str(seat)),
                    )
            await self.connection.commit()
        updated = await self.get_game(game.id)
        assert updated is not None
        return updated

    async def save_alliance(
        self,
        game: Game,
        alliance: AllianceState,
        *,
        status: GameStatus,
        draft_order: list[int] | None = None,
        pick_index: int | None = None,
        consume: list[tuple[PickKind, str]] | None = None,
        action: tuple[int | None, int, str, str, int | None] | None = None,
    ) -> Game:
        async with self._lock:
            current_cursor = await self.connection.execute(
                "SELECT draft_order_json, draft_pick_index FROM games WHERE id=?",
                (game.id,),
            )
            current_row = await current_cursor.fetchone()
            if current_row is None:
                raise ValueError("Game no longer exists")
            stored_order = (
                json.dumps(draft_order) if draft_order is not None
                else current_row["draft_order_json"]
            )
            stored_index = (
                pick_index if pick_index is not None
                else int(current_row["draft_pick_index"])
            )
            cursor = await self.connection.execute(
                SQL["save_alliance"],
                (
                    json.dumps(alliance.to_dict(), separators=(",", ":")),
                    status.value,
                    stored_order,
                    stored_index,
                    game.id,
                    game.revision,
                ),
            )
            if cursor.rowcount != 1:
                await self.connection.rollback()
                raise ConflictError("This setup changed; refresh and try again")
            for kind, option_key in consume or []:
                option_cursor = await self.connection.execute(
                    SQL["consume_option"], (game.id, kind.value, option_key)
                )
                if option_cursor.rowcount != 1:
                    await self.connection.rollback()
                    raise ConflictError("That option is no longer available")
            for player in game.players:
                await self.connection.execute(
                    """UPDATE players SET faction=?, slice_id=?, seat=? WHERE id=?""",
                    (player.faction, player.slice_id, player.seat, player.id),
                )
            if action is not None:
                pair_id, turn_index, step, value, actor_user_id = action
                await self.connection.execute(
                    SQL["add_alliance_action"],
                    (game.id, pair_id, turn_index, step, value, actor_user_id),
                )
            await self.connection.execute(SQL["clear_alliance_pairs"], (game.id,))
            for pair_index, pair in enumerate(alliance.pairs):
                inserted = await self.connection.execute(
                    SQL["add_alliance_pair"], (game.id, pair_index, pair.name)
                )
                pair_id = inserted.lastrowid
                assert pair_id is not None
                for player_id in pair.player_ids:
                    await self.connection.execute(
                        SQL["add_alliance_member"], (pair_id, player_id)
                    )
            await self.connection.commit()
        updated = await self.get_game(game.id)
        assert updated is not None
        return updated

    async def undo_alliance_action(self, game_id: int) -> None:
        async with self._lock:
            await self.connection.execute(SQL["undo_alliance_action"], (game_id,))
            await self.connection.commit()

    async def set_alliance_name(self, game: Game, pair_id: int, name: str) -> Game:
        if game.alliance is None:
            raise ValueError("Alliance mode is not active")
        normalized = name.strip()
        if not normalized or len(normalized) > 60:
            raise ValueError("Team names must contain 1 to 60 characters")
        if any(
            pair.name.casefold() == normalized.casefold()
            for pair in game.alliance.pairs
            if pair.name
        ):
            raise ValueError("That team name is already in use")
        pair = next((item for item in game.alliance.pairs if item.id == pair_id), None)
        if pair is None:
            raise ValueError("That alliance pair does not exist")
        pair.name = normalized
        async with self._lock:
            cursor = await self.connection.execute(
                """UPDATE games SET alliance_json=?, revision=revision+1,
                updated_at=CURRENT_TIMESTAMP WHERE id=? AND revision=?""",
                (
                    json.dumps(game.alliance.to_dict(), separators=(",", ":")),
                    game.id,
                    game.revision,
                ),
            )
            if cursor.rowcount != 1:
                await self.connection.rollback()
                raise ConflictError("This setup changed; refresh and try again")
            await self.connection.execute(
                SQL["set_alliance_name"], (normalized, pair.id)
            )
            await self.connection.commit()
        updated = await self.get_game(game.id)
        assert updated is not None
        return updated

    async def get_draft(self, game_id: int) -> DraftState:
        cursor = await self.connection.execute(
            SQL["get_draft"], (game_id,)
        )
        row = await cursor.fetchone()
        if row is None or row["draft_order_json"] is None:
            raise ValueError("Game does not have an active draft")
        required = (
            (PickKind.FACTION, PickKind.SLICE, PickKind.SEAT)
            if GameMode(row["mode"]) is GameMode.MILTY
            else (PickKind.FACTION, PickKind.SEAT)
        )
        return DraftState(
            tuple(json.loads(row["draft_order_json"])),
            required,
            int(row["draft_pick_index"]),
        )

    async def undo_pick(self, game: Game, player_name: str, kind: PickKind) -> int:
        async with self._lock:
            cursor = await self.connection.execute(
                SQL["find_draft_pick"],
                (game.id, player_name.strip(), kind.value, game.revision),
            )
            target = await cursor.fetchone()
            if target is None:
                raise ValueError("That player has no matching active-draft choice")
            pick_id = int(target["id"])
            picks_cursor = await self.connection.execute(
                SQL["get_rewound_picks"], (game.id, pick_id)
            )
            picks = list(await picks_cursor.fetchall())
            count_cursor = await self.connection.execute(
                SQL["count_picks_before"], (game.id, pick_id)
            )
            count_row = await count_cursor.fetchone()
            assert count_row is not None
            pick_index = int(count_row["count"])
            clear_queries = {
                PickKind.FACTION: "clear_player_faction",
                PickKind.SLICE: "clear_player_slice",
                PickKind.SEAT: "clear_player_seat",
            }
            for pick in picks:
                await self.connection.execute(
                    SQL["restore_option"],
                    (game.id, str(pick["kind"]), str(pick["option_key"])),
                )
                await self.connection.execute(
                    SQL[clear_queries[PickKind(pick["kind"])]],
                    (int(pick["player_id"]),),
                )
            await self.connection.execute(SQL["delete_rewound_picks"], (game.id, pick_id))
            updated = await self.connection.execute(
                SQL["rewind_draft"],
                (pick_index, game.id, game.revision),
            )
            if updated.rowcount != 1:
                await self.connection.rollback()
                raise ConflictError("This setup changed; refresh and try again")
            await self.connection.commit()
            return len(picks)

    async def last_pick(self, game: Game) -> tuple[str, PickKind]:
        cursor = await self.connection.execute(
            SQL["get_last_draft_pick"], (game.id, game.revision)
        )
        row = await cursor.fetchone()
        if row is None:
            raise ValueError("This draft has no choice to undo")
        return str(row["display_name"]), PickKind(row["kind"])

    async def reset_completed_draft(self, game: Game) -> Game:
        async with self._lock:
            cursor = await self.connection.execute(
                SQL["reset_completed_game"], (game.id, game.revision)
            )
            if cursor.rowcount != 1:
                await self.connection.rollback()
                raise ConflictError("This setup changed; refresh and try again")
            await self.connection.execute(SQL["reset_player_picks"], (game.id,))
            await self.connection.execute(SQL["clear_draft_picks"], (game.id,))
            await self.connection.execute(SQL["clear_options"], (game.id,))
            await self.connection.execute(SQL["clear_alliance_pairs"], (game.id,))
            await self.connection.execute(SQL["clear_alliance_actions"], (game.id,))
            await self.connection.commit()
        updated = await self.get_game(game.id)
        assert updated is not None
        return updated

    async def finalize_setup(self, game: Game) -> Game:
        if game.setup is None:
            raise ValueError("Game has no generated setup")
        encoded = json.dumps(game.setup.to_dict(), separators=(",", ":"))
        async with self._lock:
            cursor = await self.connection.execute(
                SQL["finalize_setup"],
                (encoded, game.id, game.revision),
            )
            if cursor.rowcount != 1:
                await self.connection.rollback()
                raise ConflictError("This setup changed; refresh and try again")
            await self.connection.execute(
                SQL["update_current_result"],
                (encoded, game.id),
            )
            await self.connection.commit()
        updated = await self.get_game(game.id)
        assert updated is not None
        return updated

    async def available_options(self, game_id: int, kind: PickKind) -> list[str]:
        cursor = await self.connection.execute(
            SQL["get_available_options"],
            (game_id, kind.value),
        )
        return [str(row["option_key"]) for row in await cursor.fetchall()]

    async def restore_alliance_option(
        self, game_id: int, kind: PickKind, option_key: str
    ) -> None:
        async with self._lock:
            await self.connection.execute(
                SQL["restore_option"], (game_id, kind.value, option_key)
            )
            await self.connection.commit()

    async def pick(
        self,
        game: Game,
        player_id: int,
        kind: PickKind,
        option_key: str,
        picked_by: int,
    ) -> Game:
        async with self._lock:
            draft = await self.get_draft(game.id)
            if draft.current_player_id != player_id:
                raise ConflictError("It is no longer that player's turn")
            player = next((item for item in game.players if item.id == player_id), None)
            if player is None:
                raise ValueError("Player is not in this game")
            if player.telegram_user_id is not None and player.telegram_user_id != picked_by:
                raise ValueError("Only that player can make this pick")
            current_value = {
                PickKind.FACTION: player.faction,
                PickKind.SLICE: player.slice_id,
                PickKind.SEAT: player.seat,
            }[kind]
            if current_value is not None:
                raise ValueError(f"Player already has a {kind.value}")
            option_cursor = await self.connection.execute(
                SQL["consume_option"],
                (game.id, kind.value, option_key),
            )
            if option_cursor.rowcount != 1:
                raise ConflictError("That option is no longer available")
            value: str | int = option_key if kind is PickKind.FACTION else int(option_key)
            update_query = {
                PickKind.FACTION: SQL["set_player_faction"],
                PickKind.SLICE: SQL["set_player_slice"],
                PickKind.SEAT: SQL["set_player_seat"],
            }[kind]
            await self.connection.execute(
                update_query, (value, player_id)
            )
            await self.connection.execute(
                SQL["add_draft_pick"],
                (game.id, player_id, kind.value, option_key, picked_by),
            )
            draft.advance()
            cursor = await self.connection.execute(
                SQL["advance_draft"],
                (draft.pick_index, GameStatus.DRAFTING.value, game.id, game.revision),
            )
            if cursor.rowcount != 1:
                await self.connection.rollback()
                raise ConflictError("This setup changed; refresh and try again")
            await self.connection.commit()
        updated = await self.get_game(game.id)
        assert updated is not None
        return updated

    async def cancel(self, game: Game) -> None:
        async with self._lock:
            cursor = await self.connection.execute(
                SQL["cancel_game"],
                (game.id, game.revision),
            )
            if cursor.rowcount != 1:
                raise ConflictError("This setup changed; refresh and try again")
            await self.connection.commit()

    async def _bump(self, game_id: int) -> None:
        await self.connection.execute(
            SQL["bump_game"],
            (game_id,),
        )


def _setup_from_json(value: str | None) -> GeneratedSetup | None:
    return GeneratedSetup.from_dict(json.loads(value)) if value else None


def _player_from_row(row: aiosqlite.Row) -> Player:
    return Player(
        id=int(row["id"]),
        display_name=str(row["display_name"]),
        telegram_user_id=row["telegram_user_id"],
        telegram_username=row["telegram_username"],
        faction=row["faction"],
        slice_id=row["slice_id"],
        seat=row["seat"],
    )
