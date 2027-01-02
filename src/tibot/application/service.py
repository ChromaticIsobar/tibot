"""Use cases shared by Telegram and tests."""

from __future__ import annotations

import asyncio
import copy

from tibot.application.alliance.draft import AllianceDraftMixin
from tibot.application.alliance.pairing import AlliancePairingMixin
from tibot.domain.generation import SetupGenerator
from tibot.domain.layouts import layout_for, slice_layout_for
from tibot.domain.models import (
    AllianceSeating,
    DraftState,
    Game,
    GameMode,
    GameStatus,
    PickKind,
)
from tibot.domain.rendering import BoardRenderer
from tibot.domain.rules import MAX_PLAYERS
from tibot.infrastructure.database import GameRepository


class GameService(AlliancePairingMixin, AllianceDraftMixin):
    def __init__(
        self,
        repository: GameRepository,
        generator: SetupGenerator,
        renderer: BoardRenderer,
    ) -> None:
        self.repository = repository
        self.generator = generator
        self.renderer = renderer

    async def begin(
        self,
        chat_id: int,
        creator_id: int,
        creator_name: str,
        username: str | None,
        mode: GameMode,
    ) -> Game:
        game = await self.repository.create_game(chat_id, creator_id, mode)
        await self.repository.add_player(game.id, creator_name, creator_id, username)
        refreshed = await self.repository.get_game(game.id)
        assert refreshed is not None
        return refreshed

    async def join(self, game: Game, user_id: int, name: str, username: str | None) -> Game:
        handle = f"@{username}".casefold() if username else None
        placeholder = next(
            (
                player
                for player in game.players
                if player.is_placeholder
                and handle
                and player.display_name.casefold() == handle
            ),
            None,
        )
        if placeholder is not None:
            await self.repository.claim(game.id, placeholder.display_name, user_id, username)
            return await self._required_game(game.id)
        await self.repository.add_player(game.id, name, user_id, username)
        return await self._required_game(game.id)

    async def add_placeholder(self, game: Game, name: str) -> Game:
        self._require_controller(game, None)
        if not name.strip() or len(name.strip()) > 40:
            raise ValueError("Player names must contain 1 to 40 characters")
        await self.repository.add_player(game.id, name.strip())
        return await self._required_game(game.id)

    async def leave(self, game: Game, user_id: int) -> Game:
        if not await self.repository.remove_user(game.id, user_id):
            raise ValueError("You are not a removable player in this roster")
        return await self._required_game(game.id)

    async def remove_player(
        self, game: Game, name: str, acting_user_id: int, *, allow_unjoined: bool = False
    ) -> Game:
        self._require_controller(game, acting_user_id, allow_unjoined)
        if not name.strip():
            raise ValueError("A player name is required")
        if not await self.repository.remove_player_by_name(game, name):
            raise ValueError("No roster player has that name")
        return await self._required_game(game.id)

    async def generate(
        self,
        game: Game,
        seed: int | None = None,
        faction_count: int | None = None,
        slice_count: int | None = None,
    ) -> Game:
        self._require_controller(game, None)
        if len(game.players) > MAX_PLAYERS:
            raise ValueError(f"A game can have at most {MAX_PLAYERS} players")
        if any(player.id is None for player in game.players):
            raise RuntimeError("Persisted players must have IDs")
        ids = [player.id for player in game.players if player.id is not None]
        required: tuple[PickKind, ...]
        if game.mode is GameMode.MILTY:
            setup = await asyncio.to_thread(
                self.generator.milty, ids, seed, faction_count, slice_count
            )
            required = (PickKind.FACTION, PickKind.SLICE, PickKind.SEAT)
        else:
            if slice_count is not None:
                raise ValueError("Slice count only applies to slice drafts")
            setup = await asyncio.to_thread(
                self.generator.whole_board, ids, seed, faction_count
            )
            required = (PickKind.FACTION, PickKind.SEAT)
        draft = DraftState(tuple(setup.order), required)
        return await self.repository.save_generation(game, setup, GameStatus.DRAFTING, draft)

    async def generate_board_only(self, game: Game, seed: int | None = None) -> Game:
        if game.mode is not GameMode.WHOLE_BOARD:
            raise ValueError("Board-only generation requires whole-board mode")
        if len(game.players) > MAX_PLAYERS:
            raise ValueError(f"A game can have at most {MAX_PLAYERS} players")
        ids = [player.id for player in game.players if player.id is not None]
        setup = await asyncio.to_thread(self.generator.whole_board, ids, seed)
        setup.factions = []
        setup.order = []
        setup.board_only = True
        return await self.repository.save_generation(game, setup, GameStatus.COMPLETE)

    async def reroll(self, game: Game) -> Game:
        if game.status is GameStatus.DRAFTING:
            raise ValueError("A draft cannot be rerolled after picking has started")
        if game.mode is not GameMode.WHOLE_BOARD:
            raise ValueError("Only whole boards can be rerolled")
        reset = await self.repository.reset_completed_draft(game)
        if game.setup is not None and game.setup.board_only:
            return await self.generate_board_only(reset)
        return await self.generate(reset)

    async def pick(
        self,
        game: Game,
        kind: PickKind,
        value: str,
        acting_user_id: int,
        acting_username: str | None = None,
        *,
        allow_unjoined: bool = False,
    ) -> Game:
        if game.status is not GameStatus.DRAFTING:
            raise ValueError("This game does not have an active draft")
        draft = await self.repository.get_draft(game.id)
        player_id = draft.current_player_id
        if player_id is None:
            raise ValueError("Draft is already complete")
        if not any(
            player.telegram_user_id == acting_user_id for player in game.players
        ):
            current_player = next(player for player in game.players if player.id == player_id)
            handle = f"@{acting_username}".casefold() if acting_username else None
            if (
                current_player.is_placeholder
                and handle
                and current_player.display_name.casefold() == handle
            ):
                await self.repository.claim(
                    game.id,
                    current_player.display_name,
                    acting_user_id,
                    acting_username,
                )
                game = await self._required_game(game.id)
        self._require_controller(game, acting_user_id, allow_unjoined)
        updated = await self.repository.pick(game, player_id, kind, value, acting_user_id)
        return updated

    async def confirm_start(
        self, game: Game, acting_user_id: int, *, allow_unjoined: bool = False
    ) -> Game:
        self._require_controller(game, acting_user_id, allow_unjoined)
        if game.alliance is not None and game.alliance.seating in {
            AllianceSeating.OPPOSITE,
            AllianceSeating.ADJACENT,
        }:
            if not game.alliance.complete:
                raise ValueError("The draft still has choices remaining")
        else:
            draft = await self.repository.get_draft(game.id)
            if not draft.complete:
                raise ValueError("The draft still has choices remaining")
        assert game.setup is not None
        constrained_speaker = (
            game.alliance is not None
            and game.alliance.seating
            in {AllianceSeating.OPPOSITE, AllianceSeating.ADJACENT}
        )
        await asyncio.to_thread(
            self.generator.finalize,
            game.setup,
            game.players,
            random_speaker=(
                game.mode is GameMode.WHOLE_BOARD
                or (
                    game.alliance is not None
                    and game.alliance.seating is not None
                )
            ),
            speaker_by_seat=constrained_speaker,
        )
        return await self.repository.finalize_setup(game)

    async def undo_last_choice(
        self, game: Game, acting_user_id: int, *, allow_unjoined: bool = False
    ) -> tuple[Game, str, PickKind]:
        self._require_controller(game, acting_user_id, allow_unjoined)
        if game.alliance is not None and game.alliance.seating in {
            AllianceSeating.OPPOSITE,
            AllianceSeating.ADJACENT,
        }:
            if not game.alliance.action_history:
                raise ValueError("This draft has no choice to undo")
            alliance = game.alliance
            previous = alliance.action_history.pop()
            pair = next(
                item for item in alliance.pairs
                if item.id == int(previous["pair_id"])
            )
            values = alliance.draft_values.setdefault(str(pair.id), {})
            step = str(previous["step"])
            value = values.pop(step, None)
            if step.startswith("faction") and value is not None:
                await self.repository.restore_alliance_option(
                    game.id, PickKind.FACTION, str(value)
                )
            if step.startswith("slice") and value is not None:
                await self.repository.restore_alliance_option(
                    game.id, PickKind.SLICE, str(value)
                )
            if step in {"faction_map", "slice_map"}:
                for player_id in pair.player_ids:
                    player = next(item for item in game.players if item.id == player_id)
                    if step == "faction_map":
                        player.faction = None
                    player.seat = None
                    if step == "slice_map":
                        player.slice_id = None
            alliance.turn_index = int(previous.get("turn_index", alliance.turn_index))
            updated = await self.repository.save_alliance(
                game, alliance, status=GameStatus.DRAFTING
            )
            await self.repository.undo_alliance_action(game.id)
            return updated, pair.name or "their team", PickKind.SEAT
        player_name, kind = await self.repository.last_pick(game)
        rewound = await self.repository.undo_pick(game, player_name, kind)
        assert rewound == 1
        return await self._required_game(game.id), player_name, kind

    async def undo_choice(
        self,
        game: Game,
        player_name: str,
        kind: PickKind,
        acting_user_id: int,
        *,
        allow_unjoined: bool = False,
    ) -> tuple[Game, int]:
        self._require_controller(game, acting_user_id, allow_unjoined)
        player_name = self._resolve_player_name(game, player_name)
        rewound = await self.repository.undo_pick(game, player_name, kind)
        return await self._required_game(game.id), rewound

    async def undo_player_choice(
        self,
        game: Game,
        player_name: str,
        acting_user_id: int,
        *,
        allow_unjoined: bool = False,
    ) -> tuple[Game, int, PickKind]:
        self._require_controller(game, acting_user_id, allow_unjoined)
        player_name = self._resolve_player_name(game, player_name)
        resolved_name, kind = await self.repository.last_player_pick(game, player_name)
        rewound = await self.repository.undo_pick(game, resolved_name, kind)
        return await self._required_game(game.id), rewound, kind

    @staticmethod
    def _resolve_player_name(game: Game, player_name: str) -> str:
        normalized_handle = player_name.strip().removeprefix("@").casefold()
        matched_player = next(
            (
                player
                for player in game.players
                if player.telegram_username
                and player.telegram_username.strip().removeprefix("@").casefold()
                == normalized_handle
            ),
            None,
        )
        return matched_player.display_name if matched_player is not None else player_name

    async def render_result(self, game: Game) -> bytes | None:
        if game.setup is None:
            return None
        board = self.generator.preview_board(game.setup, game.players)
        if board is None:
            return None
        spec = (
            slice_layout_for(len(game.players))
            if game.setup.slices
            else layout_for(len(game.players))
        )
        home_labels = {
            spec.homes[player.seat - 1]: player.display_name
            for player in game.players
            if player.seat is not None and player.faction is None
        }
        return await asyncio.to_thread(
            self.renderer.render_board, board, home_labels
        )

    async def render_slices(self, game: Game) -> list[tuple[int, str | None, bytes]]:
        if game.setup is None:
            return []
        shapes: tuple[str | None, ...] = (
            ("even", "odd") if len(game.players) == 4 else (None,)
        )
        rendered: list[tuple[int, str | None, bytes]] = []
        for item in game.setup.slices:
            for shape in shapes:
                rendered.append(
                    (
                        item.id,
                        shape,
                        await asyncio.to_thread(
                            self.renderer.render_slice,
                            item.tiles,
                            len(game.players),
                            shape,
                        ),
                    )
                )
        return rendered

    async def render_alliance_slice_mapping_options(
        self, game: Game
    ) -> list[tuple[str, bytes]]:
        """Render both slice-to-seat assignments before the mapping is chosen."""
        alliance = game.alliance
        if (
            game.setup is None
            or alliance is None
            or alliance.complete
            or alliance.seating is AllianceSeating.FREE
            or alliance.turn_index >= len(alliance.turns)
            or alliance.turns[alliance.turn_index].get("step") != "slice_map"
        ):
            return []
        turn = alliance.turns[alliance.turn_index]
        pair = next(item for item in alliance.pairs if item.id == int(turn["pair_id"]))
        values = alliance.draft_values.get(str(pair.id), {})
        if "slice1" not in values or "slice2" not in values:
            return []
        if "seat_pair" in values:
            seats = tuple(int(item) for item in str(values["seat_pair"]).split("-"))
        else:
            seats = (int(str(values["seat1"])), int(str(values["seat2"])))
        slices = [int(str(values["slice1"])), int(str(values["slice2"]))]
        rendered: list[tuple[str, bytes]] = []
        for choice in ("same", "swap"):
            preview = copy.deepcopy(game)
            preview_players = {
                player.id: player for player in preview.players
            }
            assigned_slices = slices if choice == "same" else list(reversed(slices))
            for player_id, slice_id, seat in zip(
                pair.player_ids, assigned_slices, seats, strict=True
            ):
                player = preview_players[player_id]
                player.slice_id = slice_id
                player.seat = seat
            image = await self.render_result(preview)
            if image is not None:
                rendered.append((choice, image))
        return rendered

    async def render_empty_board(self, game: Game) -> bytes:
        board = self.generator.empty_board(
            len(game.players), slices=game.mode is GameMode.MILTY
        )
        return await asyncio.to_thread(self.renderer.render_board, board)

    @staticmethod
    def _require_controller(
        game: Game, user_id: int | None, allow_unjoined: bool = False
    ) -> None:
        if (
            user_id is not None
            and not allow_unjoined
            and not any(
                player.telegram_user_id == user_id for player in game.players
            )
        ):
            raise ValueError("Only joined players can control this setup")

    async def _required_game(self, game_id: int) -> Game:
        game = await self.repository.get_game(game_id)
        if game is None:
            raise ValueError("Game no longer exists")
        return game


