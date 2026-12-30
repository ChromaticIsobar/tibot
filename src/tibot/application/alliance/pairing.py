"""Alliance roster pairing and team naming workflow."""

from __future__ import annotations

import asyncio
import secrets
from random import Random
from typing import TYPE_CHECKING

from tibot.domain.models import (
    AlliancePair,
    AllianceState,
    Game,
    GameMode,
    GameStatus,
    Player,
)
from tibot.domain.rules import MAX_PLAYERS, alliance_player_count_is_eligible

if TYPE_CHECKING:
    from tibot.domain.generation import SetupGenerator
    from tibot.infrastructure.database import GameRepository


class AlliancePairingMixin:
    if TYPE_CHECKING:
        generator: SetupGenerator
        repository: GameRepository

        @staticmethod
        def _require_controller(game: Game, user_id: int | None) -> None: ...

    async def begin_alliance(
        self,
        game: Game,
        seed: int | None = None,
        faction_count: int | None = None,
        slice_count: int | None = None,
    ) -> Game:
        self._require_controller(game, None)
        count = len(game.players)
        if count > MAX_PLAYERS:
            raise ValueError(f"A game can have at most {MAX_PLAYERS} players")
        if not alliance_player_count_is_eligible(count):
            raise ValueError("Alliance mode requires an even roster of at least 4 players")
        if game.mode is GameMode.MILTY:
            setup = await asyncio.to_thread(
                self.generator.milty,
                [int(player.id) for player in game.players if player.id is not None],
                seed,
                faction_count,
                slice_count,
            )
        else:
            setup = await asyncio.to_thread(
                self.generator.whole_board,
                [int(player.id) for player in game.players if player.id is not None],
                seed,
                faction_count,
            )
        alliance = game.alliance or AllianceState(stage="method", seed=secrets.randbits(63))
        alliance.stage = "method"
        alliance.method = None
        alliance.seating = None
        alliance.pairs = []
        alliance.pending_player_id = None
        alliance.turns = []
        alliance.turn_index = 0
        alliance.draft_values = {}
        generated = await self.repository.save_generation(
            game, setup, GameStatus.PAIRING
        )
        return await self.repository.save_alliance(
            generated, alliance, status=GameStatus.PAIRING
        )

    async def choose_alliance_method(self, game: Game, method: str) -> Game:
        if game.status is not GameStatus.PAIRING or game.alliance is None:
            raise ValueError("Alliance pairing is not active")
        if method not in {"random", "manual"}:
            raise ValueError("Unknown alliance pairing method")
        alliance = game.alliance
        alliance.method = method
        if method == "random":
            ids = [int(player.id) for player in game.players if player.id is not None]
            Random(alliance.seed).shuffle(ids)
            alliance.pairs = [
                AlliancePair(
                    index + 1,
                    (ids[index], ids[index + 1]),
                    alliance.pending_names.get(
                        self._pair_key(ids[index], ids[index + 1])
                    ),
                )
                for index in range(0, len(ids), 2)
            ]
            alliance.stage = "seating"
        else:
            alliance.stage = "pairing"
        return await self.repository.save_alliance(
            game,
            alliance,
            status=GameStatus.PAIRING,
            action=(None, 0, "pairing_method", method, None),
        )

    async def choose_alliance_member(self, game: Game, player_id: int) -> Game:
        if game.alliance is None or game.alliance.stage != "pairing":
            raise ValueError("Manual alliance pairing is not active")
        if any(player_id in pair.player_ids for pair in game.alliance.pairs):
            raise ValueError("That player is already in a team")
        alliance = game.alliance
        if alliance.pending_player_id is None:
            alliance.pending_player_id = player_id
        else:
            if alliance.pending_player_id == player_id:
                raise ValueError("Choose a different player for the team")
            pair_id = len(alliance.pairs) + 1
            alliance.pairs.append(
                AlliancePair(
                    pair_id,
                    (alliance.pending_player_id, player_id),
                    alliance.pending_names.get(
                        self._pair_key(alliance.pending_player_id, player_id)
                    ),
                )
            )
            alliance.pending_player_id = None
            if len(alliance.pairs) * 2 == len(game.players):
                alliance.stage = "seating"
        return await self.repository.save_alliance(
            game,
            alliance,
            status=GameStatus.PAIRING,
            action=(
                alliance.pairs[-1].id if alliance.pairs else None,
                len(alliance.pairs),
                "pair_member",
                str(player_id),
                None,
            ),
        )

    @staticmethod
    def _pair_key(first: int, second: int) -> str:
        return ":".join(str(item) for item in sorted((first, second)))

    async def name_alliance(
        self, game: Game, first: str, second: str, name: str
    ) -> Game:
        if game.status not in {GameStatus.ROSTER, GameStatus.PAIRING, GameStatus.DRAFTING}:
            raise ValueError("There is no active alliance setup")
        first_player = self._resolve_player(game, first)
        second_player = self._resolve_player(game, second)
        return await self._set_alliance_name(game, first_player, second_player, name)

    async def name_alliance_for_member(
        self, game: Game, member: str, name: str
    ) -> Game:
        """Name the already-assigned team containing one roster member."""
        member_player = self._resolve_player(game, member)
        if member_player.id is None or game.alliance is None:
            raise ValueError("That player is not assigned to a team yet")
        pair = next(
            (item for item in game.alliance.pairs if member_player.id in item.player_ids),
            None,
        )
        if pair is None:
            raise ValueError("That player is not assigned to a team yet")
        other_id = next(player_id for player_id in pair.player_ids if player_id != member_player.id)
        other_player = next(player for player in game.players if player.id == other_id)
        return await self._set_alliance_name(game, member_player, other_player, name)

    @staticmethod
    def _resolve_player(game: Game, reference: str) -> Player:
        wanted = reference.strip().removeprefix("@").casefold()
        matches = [
            player for player in game.players
            if wanted in {
                player.display_name.strip().removeprefix("@").casefold(),
                (player.telegram_username or "").strip().removeprefix("@").casefold(),
            }
        ]
        if len(matches) != 1:
            raise ValueError(f"User reference must match exactly one player: {reference}")
        return matches[0]

    async def _set_alliance_name(
        self, game: Game, first_player: Player, second_player: Player, name: str
    ) -> Game:
        if (
            first_player.id is None
            or second_player.id is None
            or first_player.id == second_player.id
        ):
            raise ValueError("A team needs two different players")
        normalized = name.strip()
        if not normalized or len(normalized) > 60:
            raise ValueError("Team names must contain 1 to 60 characters")
        alliance = game.alliance
        if alliance is None or not alliance.pairs:
            raise ValueError("Teams must be assigned before naming them")
        pair = next(
            (
                item
                for item in alliance.pairs
                if set(item.player_ids) == {first_player.id, second_player.id}
            ),
            None,
        )
        if pair is None:
            first_team = next(
                (item for item in alliance.pairs if first_player.id in item.player_ids),
                None,
            )
            second_team = next(
                (item for item in alliance.pairs if second_player.id in item.player_ids),
                None,
            )
            if first_team is not None and second_team is not None:
                raise ValueError(
                    "Those players are on different teams; name a team using one member"
                )
            if any(
                item.name
                and item.name.casefold() == normalized.casefold()
                for item in alliance.pairs
            ):
                raise ValueError("That team name is already in use")
            raise ValueError("Those players are not on the same team")
        else:
            if any(
                item.id != pair.id
                and item.name
                and item.name.casefold() == normalized.casefold()
                for item in alliance.pairs
            ):
                raise ValueError("That team name is already in use")
            pair.name = normalized
        if game.alliance is None:
            game.alliance = alliance
        return await self.repository.save_alliance(
            game,
            alliance,
            status=GameStatus(game.status),
            action=(
                pair.id if pair else None,
                alliance.turn_index,
                "team_name",
                normalized,
                None,
            ),
        )

