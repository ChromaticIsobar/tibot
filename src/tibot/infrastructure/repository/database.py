"""SQLite connection and game-loading repository core."""

from __future__ import annotations

import asyncio
from importlib import resources
from pathlib import Path

import aiosqlite

from tibot.domain.models import Game, GameMode, GameStatus, Player, alliance_from_json

from .common import SQL, ConflictError, _setup_from_json
from .workflows import RepositoryWorkflowMixin

__all__ = ["ConflictError", "GameRepository"]


class GameRepository(RepositoryWorkflowMixin):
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

    async def get_latest_completed(self, chat_id: int) -> Game | None:
        cursor = await self.connection.execute(
            SQL["get_latest_completed_game_id"], (chat_id,)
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

    async def _bump(self, game_id: int) -> None:
        await self.connection.execute(
            SQL["bump_game"],
            (game_id,),
        )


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
