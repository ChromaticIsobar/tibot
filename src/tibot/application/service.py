"""Use cases shared by Telegram and tests."""

from __future__ import annotations

import asyncio
import secrets
from random import Random

from tibot.domain.generation import SetupGenerator
from tibot.domain.layouts import layout_for, slice_layout_for
from tibot.domain.models import (
    AlliancePair,
    AllianceSeating,
    AllianceState,
    DraftState,
    Game,
    GameMode,
    GameStatus,
    PickKind,
    Player,
)
from tibot.domain.rendering import BoardRenderer
from tibot.infrastructure.database import GameRepository


class GameService:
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

    async def remove_player(self, game: Game, name: str, acting_user_id: int) -> Game:
        self._require_controller(game, acting_user_id)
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
        if len(game.players) > 6:
            raise ValueError("8-player generation is not available yet")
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
        if len(game.players) > 6:
            raise ValueError("8-player generation is not available yet")
        ids = [player.id for player in game.players if player.id is not None]
        setup = await asyncio.to_thread(self.generator.whole_board, ids, seed)
        setup.factions = []
        setup.order = []
        setup.board_only = True
        return await self.repository.save_generation(game, setup, GameStatus.COMPLETE)

    async def begin_alliance(
        self,
        game: Game,
        seed: int | None = None,
        faction_count: int | None = None,
        slice_count: int | None = None,
    ) -> Game:
        self._require_controller(game, None)
        count = len(game.players)
        if count not in (4, 6, 8):
            raise ValueError("Alliance mode requires 4, 6, or 8 players")
        if count > 6:
            raise ValueError("8-player generation is not available yet")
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
        def resolve(reference: str) -> Player:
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
        first_player = resolve(first)
        second_player = resolve(second)
        if (
            first_player.id is None
            or second_player.id is None
            or first_player.id == second_player.id
        ):
            raise ValueError("A team needs two different players")
        normalized = name.strip()
        if not normalized or len(normalized) > 60:
            raise ValueError("Team names must contain 1 to 60 characters")
        alliance = game.alliance or AllianceState(stage="method", seed=secrets.randbits(63))
        key = self._pair_key(first_player.id, second_player.id)
        pair = next(
            (
                item
                for item in alliance.pairs
                if set(item.player_ids) == {first_player.id, second_player.id}
            ),
            None,
        )
        if pair is None:
            if any(
                pending.casefold() == normalized.casefold()
                for pending in alliance.pending_names.values()
            ) or any(
                item.name
                and item.name.casefold() == normalized.casefold()
                for item in alliance.pairs
            ):
                raise ValueError("That team name is already in use")
            alliance.pending_names[key] = normalized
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

    async def alliance_options(self, game: Game) -> dict[str, list[str]]:
        if game.alliance is None or game.alliance.complete:
            return {}
        turn = game.alliance.turns[game.alliance.turn_index]
        pair = next(item for item in game.alliance.pairs if item.id == int(turn["pair_id"]))
        values = game.alliance.draft_values.setdefault(str(pair.id), {})
        steps = [
            str(item["step"])
            for item in game.alliance.turns
            if int(item["pair_id"]) == pair.id
        ]
        base_steps = [step for step in steps if not step.endswith("_map")]
        missing = [step for step in base_steps if step not in values]
        if missing:
            options: dict[str, list[str]] = {}
            for step in missing:
                options[step] = await self._alliance_step_options(game, pair, step, values)
            return options
        mapping = next(
            (step for step in steps if step.endswith("_map") and step not in values),
            None,
        )
        return {mapping: ["same", "swap"]} if mapping else {}

    async def _alliance_step_options(
        self,
        game: Game,
        pair: AlliancePair,
        step: str,
        values: dict[str, object],
    ) -> list[str]:
        if step == "seat_pair":
            count = len(game.players)
            opposite = {(1, 3), (2, 4)} if count == 4 else {(1, 4), (2, 5), (3, 6)}
            used = {player.seat for player in game.players if player.seat is not None}
            return [
                f"{a}-{b}" for a, b in sorted(opposite)
                if a not in used and b not in used
            ]
        if step == "seat1":
            return [
                str(seat)
                for seat in range(1, len(game.players) + 1)
                if self._valid_first_adjacent_seat(game, seat, pair)
            ]
        if step == "seat2":
            if "seat1" not in values:
                return []
            first = int(str(values["seat1"]))
            used = {player.seat for player in game.players if player.seat is not None}
            return [
                str(seat)
                for seat in range(1, len(game.players) + 1)
                if seat not in used
                and seat != first
                and self._seats_adjacent(first, seat, len(game.players))
                and self._remaining_adjacent_matching(game, {first, seat}, pair.id)
            ]
        if step in {"faction1", "faction2"}:
            return await self.repository.available_options(game.id, PickKind.FACTION)
        if step in {"slice1", "slice2"}:
            return await self.repository.available_options(game.id, PickKind.SLICE)
        return []

    async def choose_alliance_seating(self, game: Game, seating: AllianceSeating) -> Game:
        if game.alliance is None or game.alliance.stage != "seating":
            raise ValueError("Choose alliance pairs first")
        if seating is AllianceSeating.FREE:
            ids = [int(player.id) for player in game.players if player.id is not None]
            Random(game.alliance.seed).shuffle(ids)
            draft = DraftState(
                tuple(ids),
                (PickKind.FACTION, PickKind.SLICE, PickKind.SEAT)
                if game.mode is GameMode.MILTY
                else (PickKind.FACTION, PickKind.SEAT),
            )
            alliance = game.alliance
            alliance.seating = seating
            alliance.stage = "drafting"
            return await self.repository.save_alliance(
                game, alliance, status=GameStatus.DRAFTING,
                draft_order=list(draft.player_order), pick_index=0,
                action=(None, 0, "seating_mode", seating.value, None),
            )
        turns = self._alliance_turns(game, seating)
        alliance = game.alliance
        alliance.seating = seating
        alliance.stage = "drafting"
        alliance.turns = turns
        alliance.turn_index = 0
        alliance.draft_values = {}
        return await self.repository.save_alliance(
            game,
            alliance,
            status=GameStatus.DRAFTING,
            action=(None, 0, "seating_mode", seating.value, None),
        )

    def _alliance_turns(self, game: Game, seating: AllianceSeating) -> list[dict[str, object]]:
        steps = (
            ["seat_pair", "faction1", "faction2", "faction_map"]
            if seating is AllianceSeating.OPPOSITE
            else ["seat1", "seat2", "faction1", "faction2", "faction_map"]
        )
        if game.mode is GameMode.MILTY:
            insert_at = 3 if seating is AllianceSeating.OPPOSITE else 4
            steps[insert_at:insert_at] = ["slice1", "slice2"]
            steps.extend(["slice_map"])
        order = list(game.alliance.pairs if game.alliance else [])
        rng = Random(game.alliance.seed if game.alliance else 0)
        rng.shuffle(order)
        turns: list[dict[str, object]] = []
        for pair in order:
            turns.extend({"pair_id": pair.id, "step": step} for step in steps)
        return turns

    async def alliance_pick(
        self, game: Game, step: str, value: str, acting_user_id: int
    ) -> Game:
        if game.status is not GameStatus.DRAFTING or game.alliance is None:
            raise ValueError("Alliance draft is not active")
        alliance = game.alliance
        if alliance.seating is AllianceSeating.FREE:
            raise ValueError("Free seating uses individual draft buttons")
        if alliance.complete:
            raise ValueError("Draft is already complete")
        turn = alliance.turns[alliance.turn_index]
        pair = next(pair for pair in alliance.pairs if pair.id == int(turn["pair_id"]))
        if not any(player.telegram_user_id == acting_user_id for player in game.players):
            raise ValueError("Join the setup before controlling it")
        values = alliance.draft_values.setdefault(str(pair.id), {})
        pair_steps = [
            str(item["step"])
            for item in alliance.turns
            if int(item["pair_id"]) == pair.id
        ]
        if step not in pair_steps or step in values:
            raise ValueError("That choice is not currently active")
        base_steps = [item for item in pair_steps if not item.endswith("_map")]
        if step.endswith("_map") and any(item not in values for item in base_steps):
            raise ValueError("Choose the team components before assigning them")
        await self._validate_alliance_step(game, pair, step, value, values)
        values[step] = value
        if step.endswith("_map"):
            alliance.turn_index += 1
        elif all(item in values for item in base_steps):
            alliance.turn_index = next(
                index
                for index, item in enumerate(alliance.turns)
                if int(item["pair_id"]) == pair.id and str(item["step"]) not in values
            )
        else:
            alliance.turn_index = next(
                index
                for index, item in enumerate(alliance.turns)
                if int(item["pair_id"]) == pair.id
                and str(item["step"]) in base_steps
                and str(item["step"]) not in values
            )
        if step in {"faction_map", "slice_map"}:
            self._apply_alliance_mapping(game, pair, values, step)
        alliance.action_history.append(
            {"pair_id": pair.id, "step": step, "value": value}
        )
        return await self.repository.save_alliance(
            game,
            alliance,
            status=GameStatus.DRAFTING,
            consume=(
                [(PickKind.FACTION, value)]
                if step in {"faction1", "faction2"}
                else [(PickKind.SLICE, value)]
                if step in {"slice1", "slice2"}
                else None
            ),
            action=(pair.id, alliance.turn_index - 1, step, value, acting_user_id),
        )

    async def _validate_alliance_step(
        self, game: Game, pair: AlliancePair, step: str, value: str, values: dict[str, object]
    ) -> None:
        if step == "seat_pair":
            seats = self._parse_seats(value)
            if (
                game.alliance
                and game.alliance.seating is AllianceSeating.OPPOSITE
                and tuple(sorted(seats))
                not in (
                    {(1, 3), (2, 4)}
                    if len(game.players) == 4
                    else {(1, 4), (2, 5), (3, 6)}
                )
            ):
                raise ValueError("Choose an opposite seat pair")
            self._validate_available_seats(game, seats)
        elif step == "seat1":
            seat = int(value)
            if not self._valid_first_adjacent_seat(game, seat, pair):
                raise ValueError("That first seat would make adjacent seating impossible")
        elif step == "seat2":
            seat1 = int(str(values.get("seat1")))
            seat2 = int(value)
            if not self._seats_adjacent(seat1, seat2, len(game.players)):
                raise ValueError("The two team seats must be adjacent")
            self._validate_available_seats(game, (seat1, seat2))
            if not self._remaining_adjacent_matching(
                game, {seat1, seat2}, pair.id
            ):
                raise ValueError("That choice would make adjacent seating impossible")
        elif step in {"faction_map", "slice_map"}:
            if value not in {"same", "swap"}:
                raise ValueError("Choose same or swapped assignment")
        elif step.startswith("faction"):
            if value not in await self.repository.available_options(game.id, PickKind.FACTION):
                raise ValueError("That faction is no longer available")
        elif step.startswith("slice"):
            if value not in await self.repository.available_options(game.id, PickKind.SLICE):
                raise ValueError("That slice is no longer available")

    def _parse_seats(self, value: str) -> tuple[int, int]:
        try:
            first, second = value.split("-", 1)
            seats = (int(first), int(second))
        except (ValueError, TypeError) as exc:
            raise ValueError("Choose a pair of seats") from exc
        if seats[0] == seats[1]:
            raise ValueError("A team needs two different seats")
        return seats

    def _validate_available_seats(self, game: Game, seats: tuple[int, int]) -> None:
        used = {player.seat for player in game.players if player.seat is not None}
        if any(seat in used for seat in seats):
            raise ValueError("One of those seats is already taken")

    def _valid_first_adjacent_seat(self, game: Game, seat: int, pair: AlliancePair) -> bool:
        if seat < 1 or seat > len(game.players):
            return False
        used = {player.seat for player in game.players if player.seat is not None}
        if seat in used:
            return False
        for other in range(1, len(game.players) + 1):
            if (
                other != seat
                and other not in used
                and self._seats_adjacent(seat, other, len(game.players))
                and self._remaining_adjacent_matching(
                    game, {seat, other}, pair.id
                )
            ):
                return True
        return False

    def _remaining_adjacent_matching(
        self, game: Game, selected: set[int], current_pair_id: int
    ) -> bool:
        used = {
            int(player.seat)
            for player in game.players
            if player.seat is not None
        } | selected
        remaining_pairs = [
            pair
            for pair in (game.alliance.pairs if game.alliance else [])
            if pair.id != current_pair_id
            and not all(
                player.seat is not None
                for player in game.players
                if player.id in pair.player_ids
            )
        ]
        available = [
            seat for seat in range(1, len(game.players) + 1) if seat not in used
        ]

        def match(index: int, seats: tuple[int, ...]) -> bool:
            if index == len(remaining_pairs):
                return True
            for left_index, left in enumerate(seats):
                for right in seats[left_index + 1 :]:
                    if self._seats_adjacent(left, right, len(game.players)):
                        rest = seats[:left_index] + seats[left_index + 1 :]
                        right_index = rest.index(right)
                        rest = rest[:right_index] + rest[right_index + 1 :]
                        if match(index + 1, rest):
                            return True
            return False

        return match(0, tuple(available))

    @staticmethod
    def _seats_adjacent(first: int, second: int, count: int) -> bool:
        distance = abs(first - second)
        return distance == 1 or distance == count - 1

    def _apply_alliance_mapping(
        self, game: Game, pair: AlliancePair, values: dict[str, object], step: str
    ) -> None:
        seats = self._parse_seats(str(values.get("seat_pair"))) if "seat_pair" in values else (
            int(str(values["seat1"])), int(str(values["seat2"]))
        )
        players = [
            next(player for player in game.players if player.id == player_id)
            for player_id in pair.player_ids
        ]
        faction_values = [str(values["faction1"]), str(values["faction2"])]
        slice_values = (
            [int(str(values["slice1"])), int(str(values["slice2"]))]
            if "slice1" in values
            else []
        )
        if step == "faction_map":
            if values["faction_map"] == "swap":
                faction_values.reverse()
            for player, faction in zip(players, faction_values, strict=True):
                player.faction = faction
        if step == "slice_map":
            if values["slice_map"] == "swap":
                slice_values.reverse()
            for player, slice_id in zip(players, slice_values, strict=True):
                player.slice_id = slice_id
        for player, seat in zip(players, seats, strict=True):
            player.seat = seat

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
        self._require_controller(game, acting_user_id)
        updated = await self.repository.pick(game, player_id, kind, value, acting_user_id)
        return updated

    async def confirm_start(self, game: Game, acting_user_id: int) -> Game:
        self._require_controller(game, acting_user_id)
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
        )
        return await self.repository.finalize_setup(game)

    async def undo_last_choice(
        self, game: Game, acting_user_id: int
    ) -> tuple[Game, str, PickKind]:
        self._require_controller(game, acting_user_id)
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
            pair_turns = [
                (index, str(item["step"]))
                for index, item in enumerate(alliance.turns)
                if int(item["pair_id"]) == pair.id
            ]
            base_steps = [item for _, item in pair_turns if not item.endswith("_map")]
            if all(item in values for item in base_steps):
                alliance.turn_index = next(
                    (index for index, item in pair_turns if item not in values),
                    pair_turns[-1][0] + 1,
                )
            else:
                alliance.turn_index = pair_turns[0][0]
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
    ) -> tuple[Game, int]:
        self._require_controller(game, acting_user_id)
        rewound = await self.repository.undo_pick(game, player_name, kind)
        return await self._required_game(game.id), rewound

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

    async def render_slices(self, game: Game) -> list[tuple[int, bytes]]:
        if game.setup is None:
            return []
        return [
            (
                item.id,
                await asyncio.to_thread(
                    self.renderer.render_slice, item.tiles, len(game.players)
                ),
            )
            for item in game.setup.slices
        ]

    async def render_empty_board(self, game: Game) -> bytes:
        board = self.generator.empty_board(
            len(game.players), slices=game.mode is GameMode.MILTY
        )
        return await asyncio.to_thread(self.renderer.render_board, board)

    @staticmethod
    def _require_controller(game: Game, user_id: int | None) -> None:
        if user_id is not None and not any(
            player.telegram_user_id == user_id for player in game.players
        ):
            raise ValueError("Only joined players can control this setup")

    async def _required_game(self, game_id: int) -> Game:
        game = await self.repository.get_game(game_id)
        if game is None:
            raise ValueError("Game no longer exists")
        return game
