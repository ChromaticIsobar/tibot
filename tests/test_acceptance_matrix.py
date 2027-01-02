from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from tibot.application import GameService
from tibot.domain import ContentCatalog, SetupGenerator
from tibot.domain.layouts import layout_for, slice_layout_for
from tibot.domain.models import (
    AllianceSeating,
    BoardRole,
    Game,
    GameMode,
    GameStatus,
    PickKind,
)
from tibot.domain.rendering import BoardRenderer
from tibot.infrastructure.database import ConflictError, GameRepository


async def _service(path: Path) -> tuple[GameRepository, GameService]:
    catalog = ContentCatalog.load()
    repository = GameRepository(path)
    await repository.open()
    return repository, GameService(
        repository,
        SetupGenerator(catalog, candidates=8),
        BoardRenderer(catalog.tile_image_dir),
    )


async def _roster(
    service: GameService, count: int, mode: GameMode
) -> Game:
    game = await service.begin(-900 - count, 1, "Player 1", "player1", mode)
    for index in range(2, count + 1):
        game = await service.add_placeholder(game, f"Player {index}")
    return game


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", (GameMode.MILTY, GameMode.WHOLE_BOARD))
@pytest.mark.parametrize("count", range(3, 7))
async def test_classic_workflow_matrix_completes_and_applies_speaker_rule(
    tmp_path: Path, mode: GameMode, count: int
) -> None:
    repository, service = await _service(tmp_path / f"{mode.value}-{count}.db")
    game = await _roster(service, count, mode)
    game = await service.generate(game, seed=10_000 + count)

    while True:
        draft = await repository.get_draft(game.id)
        if draft.complete:
            break
        player = next(item for item in game.players if item.id == draft.current_player_id)
        kinds = [PickKind.FACTION, PickKind.SEAT]
        if mode is GameMode.MILTY:
            kinds.insert(1, PickKind.SLICE)
        kind = next(
            candidate
            for candidate in kinds
            if {
                PickKind.FACTION: player.faction,
                PickKind.SLICE: player.slice_id,
                PickKind.SEAT: player.seat,
            }[candidate]
            is None
        )
        option = (await repository.available_options(game.id, kind))[0]
        game = await service.pick(game, kind, option, game.created_by)

    completed = await service.confirm_start(game, game.created_by)
    assert completed.status is GameStatus.COMPLETE
    assert completed.setup is not None and completed.setup.board is not None
    assert all(player.faction and player.seat for player in completed.players)
    if mode is GameMode.MILTY:
        assert all(player.slice_id for player in completed.players)
        speaker = next(player for player in completed.players if player.seat == 1)
        assert completed.setup.speaker_player_id == speaker.id
        assert completed.setup.speaker_seed is None
    else:
        assert completed.setup.speaker_player_id in {
            player.id for player in completed.players
        }
        assert completed.setup.speaker_seed is not None
    assert sum(
        tile.role is BoardRole.HOME_SYSTEM for tile in completed.setup.board.tiles
    ) == count
    expected_layout = slice_layout_for(count) if mode is GameMode.MILTY else layout_for(count)
    home_tiles = {
        tile.position
        for tile in completed.setup.board.tiles
        if tile.role is BoardRole.HOME_SYSTEM
    }
    assert home_tiles == set(expected_layout.homes)
    if mode is GameMode.MILTY and count == 5:
        hyperlanes = {
            tile.tile_id
            for tile in completed.setup.board.tiles
            if tile.role is BoardRole.HYPERLANE
        }
        assert hyperlanes == {"85A", "88A", "83A", "86A", "84A", "87A"}
    assert await service.render_result(completed)
    await repository.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", (GameMode.MILTY, GameMode.WHOLE_BOARD))
@pytest.mark.parametrize("count", (4, 6))
async def test_alliance_free_seating_completes_for_supported_counts_and_modes(
    tmp_path: Path, mode: GameMode, count: int
) -> None:
    repository, service = await _service(tmp_path / f"alliance-free-{mode.value}-{count}.db")
    game = await _roster(service, count, mode)
    game = await service.begin_alliance(game, seed=20_000 + count)
    game = await service.choose_alliance_method(game, "random")
    game = await service.choose_alliance_seating(game, AllianceSeating.FREE)
    draft_order = (await repository.get_draft(game.id)).player_order
    assert draft_order == tuple(game.setup.order if game.setup is not None else ())

    while True:
        draft = await repository.get_draft(game.id)
        if draft.complete:
            break
        player = next(item for item in game.players if item.id == draft.current_player_id)
        kinds = [PickKind.FACTION, PickKind.SEAT]
        if mode is GameMode.MILTY:
            kinds.insert(1, PickKind.SLICE)
        kind = next(
            candidate
            for candidate in kinds
            if {
                PickKind.FACTION: player.faction,
                PickKind.SLICE: player.slice_id,
                PickKind.SEAT: player.seat,
            }[candidate]
            is None
        )
        option = (await repository.available_options(game.id, kind))[0]
        game = await service.pick(game, kind, option, game.created_by)

    completed = await service.confirm_start(game, game.created_by)
    assert completed.alliance is not None
    assert completed.alliance.seating is AllianceSeating.FREE
    assert completed.status is GameStatus.COMPLETE
    assert completed.setup is not None and completed.setup.speaker_seed is not None
    assert completed.setup.speaker_player_id in {
        player.id for player in completed.players
    }
    await repository.close()


@pytest.mark.asyncio
async def test_alliance_manual_pairing_supports_six_players_and_names_pair_afterward(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "alliance-manual-six.db")
    game = await _roster(service, 6, GameMode.WHOLE_BOARD)
    game = await service.begin_alliance(game, seed=20_006)
    game = await service.choose_alliance_method(game, "manual")
    players = {player.display_name: player.id for player in game.players}
    for first, second in (
        ("Player 1", "Player 2"),
        ("Player 3", "Player 4"),
        ("Player 5", "Player 6"),
    ):
        first_id = players[first]
        second_id = players[second]
        assert first_id is not None and second_id is not None
        game = await service.choose_alliance_member(game, first_id)
        game = await service.choose_alliance_member(game, second_id)

    game = await service.name_alliance(game, "Player 3", "Player 4", "The Middle Team")
    assert game.alliance is not None
    named = next(pair for pair in game.alliance.pairs if pair.name == "The Middle Team")
    assert named.player_ids == (players["Player 3"], players["Player 4"])
    assert game.alliance.stage == "seating"
    await repository.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", (GameMode.MILTY, GameMode.WHOLE_BOARD))
@pytest.mark.parametrize("seating", (AllianceSeating.OPPOSITE, AllianceSeating.ADJACENT))
@pytest.mark.parametrize("count", (4, 6))
async def test_alliance_constrained_matrix_completes_and_maps_unique_choices(
    tmp_path: Path,
    mode: GameMode,
    seating: AllianceSeating,
    count: int,
) -> None:
    repository, service = await _service(
        tmp_path / f"alliance-{seating.value}-{mode.value}-{count}.db"
    )
    game = await _roster(service, count, mode)
    game = await service.begin_alliance(game, seed=30_000 + count)
    game = await service.choose_alliance_method(game, "random")
    game = await service.choose_alliance_seating(game, seating)

    while game.alliance is not None and not game.alliance.complete:
        options = await service.alliance_options(game)
        step = next(step for step, values in options.items() if values)
        game = await service.alliance_pick(game, step, options[step][0], game.created_by)

    assert game.alliance is not None and game.alliance.complete
    assert all(player.faction and player.seat for player in game.players)
    assert len({player.faction for player in game.players}) == count
    assert len({player.seat for player in game.players}) == count
    if mode is GameMode.MILTY:
        assert all(player.slice_id for player in game.players)
        assert len({player.slice_id for player in game.players}) == count
    completed = await service.confirm_start(game, game.created_by)
    assert completed.status is GameStatus.COMPLETE
    assert completed.setup is not None and completed.setup.speaker_seed is not None
    assert completed.setup.speaker_player_id is None
    assert completed.setup.speaker_seat in {player.seat for player in completed.players}
    await repository.close()


@pytest.mark.asyncio
async def test_duplicate_concurrent_press_only_records_one_choice(tmp_path: Path) -> None:
    path = tmp_path / "duplicate-press.db"
    repository, service = await _service(path)
    game = await _roster(service, 3, GameMode.WHOLE_BOARD)
    game = await service.generate(game, seed=40_003)
    draft = await repository.get_draft(game.id)
    option = (await repository.available_options(game.id, PickKind.FACTION))[0]

    results = await asyncio.gather(
        service.pick(game, PickKind.FACTION, option, game.created_by),
        service.pick(game, PickKind.FACTION, option, game.created_by),
        return_exceptions=True,
    )
    assert sum(isinstance(result, Game) for result in results) == 1
    assert sum(isinstance(result, ConflictError) for result in results) == 1
    current = await repository.get_game(game.id)
    assert current is not None
    assert (await repository.get_draft(game.id)).pick_index == draft.pick_index + 1
    await repository.close()


@pytest.mark.asyncio
async def test_active_draft_resumes_after_repository_restart(tmp_path: Path) -> None:
    path = tmp_path / "restart-draft.db"
    repository, service = await _service(path)
    game = await _roster(service, 3, GameMode.MILTY)
    game = await service.generate(game, seed=40_004)
    draft = await repository.get_draft(game.id)
    await repository.close()

    repository, resumed_service = await _service(path)
    resumed = await repository.get_active(game.chat_id)
    assert resumed is not None and resumed.status is GameStatus.DRAFTING
    resumed_draft = await repository.get_draft(resumed.id)
    assert resumed_draft.pick_index == draft.pick_index
    assert resumed_draft.current_player_id == draft.current_player_id
    option = (await repository.available_options(resumed.id, PickKind.FACTION))[0]
    updated = await resumed_service.pick(resumed, PickKind.FACTION, option, resumed.created_by)
    assert updated.revision > resumed.revision
    await repository.close()


@pytest.mark.asyncio
async def test_roster_commands_select_active_players_and_apply_generation_overrides(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "command-controls.db")
    game = await _roster(service, 3, GameMode.MILTY)
    player_ids = {player.id for player in game.players}

    random_player = service.generator.random_order(
        [int(player_id) for player_id in player_ids if player_id is not None],
        seed=50_003,
    )
    assert random_player.order[0] in player_ids

    generated = await service.generate(
        game,
        seed=50_004,
        faction_count=7,
        slice_count=5,
    )
    assert generated.setup is not None
    assert generated.setup.seed == 50_004
    assert len(generated.setup.factions) == 7
    assert len(generated.setup.slices) == 5
    await repository.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "preferred_order",
    (
        (PickKind.FACTION, PickKind.SLICE, PickKind.SEAT),
        (PickKind.SLICE, PickKind.SEAT, PickKind.FACTION),
        (PickKind.SEAT, PickKind.FACTION, PickKind.SLICE),
    ),
)
async def test_classic_slice_draft_accepts_component_types_in_different_orders(
    tmp_path: Path,
    preferred_order: tuple[PickKind, ...],
) -> None:
    repository, service = await _service(
        tmp_path / ("order-" + "-".join(item.value for item in preferred_order) + ".db")
    )
    game = await _roster(service, 3, GameMode.MILTY)
    game = await service.generate(game, seed=50_100)

    while True:
        draft = await repository.get_draft(game.id)
        if draft.complete:
            break
        player = next(item for item in game.players if item.id == draft.current_player_id)
        current = {
            PickKind.FACTION: player.faction,
            PickKind.SLICE: player.slice_id,
            PickKind.SEAT: player.seat,
        }
        selected_kind = None
        option = None
        for kind in preferred_order:
            if current[kind] is None:
                available = await repository.available_options(game.id, kind)
                if available:
                    selected_kind = kind
                    option = available[0]
                    break
        assert selected_kind is not None and option is not None
        game = await service.pick(game, selected_kind, option, game.created_by)

    assert all(player.faction and player.slice_id and player.seat for player in game.players)
    await repository.close()


@pytest.mark.asyncio
async def test_adjacent_seating_rejects_invalid_seats_and_preserves_matching(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "adjacent-invalid.db")
    game = await _roster(service, 4, GameMode.WHOLE_BOARD)
    game = await service.begin_alliance(game, seed=50_200)
    game = await service.choose_alliance_method(game, "random")
    game = await service.choose_alliance_seating(game, AllianceSeating.ADJACENT)

    options = await service.alliance_options(game)
    assert "seat1" in options
    with pytest.raises(ValueError, match="first seat"):
        await service.alliance_pick(game, "seat1", "0", game.created_by)

    first = options["seat1"][0]
    game = await service.alliance_pick(game, "seat1", first, game.created_by)
    options = await service.alliance_options(game)
    while "seat2" not in options:
        step = next(step for step, values in options.items() if values)
        game = await service.alliance_pick(game, step, options[step][0], game.created_by)
        options = await service.alliance_options(game)
    assert "seat2" in options
    pair_id = int(game.alliance.turns[game.alliance.turn_index]["pair_id"])
    first_seat = int(game.alliance.draft_values[str(pair_id)]["seat1"])
    invalid_second = next(
        seat
        for seat in range(1, len(game.players) + 1)
        if seat != first_seat
        and abs(seat - first_seat) not in {1, len(game.players) - 1}
    )
    with pytest.raises(ValueError, match="adjacent"):
        await service.alliance_pick(game, "seat2", str(invalid_second), game.created_by)
    assert options["seat2"]
    await repository.close()


@pytest.mark.asyncio
async def test_pair_undo_restores_component_options_and_mapping_state(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "alliance-undo.db")
    game = await _roster(service, 4, GameMode.WHOLE_BOARD)
    game = await service.begin_alliance(game, seed=50_300)
    game = await service.choose_alliance_method(game, "random")
    game = await service.choose_alliance_seating(game, AllianceSeating.OPPOSITE)

    options = await service.alliance_options(game)
    seat_pair = options["seat_pair"][0]
    game = await service.alliance_pick(game, "seat_pair", seat_pair, game.created_by)
    game, _, _ = await service.undo_last_choice(game, game.created_by)
    assert seat_pair in (await service.alliance_options(game))["seat_pair"]

    game = await service.alliance_pick(game, "seat_pair", seat_pair, game.created_by)
    while game.alliance is not None and not game.alliance.complete:
        options = await service.alliance_options(game)
        step = next(step for step, values in options.items() if values)
        game = await service.alliance_pick(game, step, options[step][0], game.created_by)
    assert game.alliance is not None and game.alliance.complete

    game, _, _ = await service.undo_last_choice(game, game.created_by)
    assert game.alliance is not None and not game.alliance.complete
    assert any(player.faction is None or player.seat is None for player in game.players)
    await repository.close()


@pytest.mark.asyncio
async def test_pairing_resumes_after_repository_restart(tmp_path: Path) -> None:
    path = tmp_path / "pairing-restart.db"
    repository, service = await _service(path)
    game = await _roster(service, 4, GameMode.WHOLE_BOARD)
    game = await service.begin_alliance(game, seed=50_400)
    game = await service.choose_alliance_method(game, "manual")
    first_id = game.players[0].id
    assert first_id is not None
    game = await service.choose_alliance_member(game, first_id)
    await repository.close()

    repository, service = await _service(path)
    resumed = await repository.get_active(game.chat_id)
    assert resumed is not None and resumed.status is GameStatus.PAIRING
    assert resumed.alliance is not None and resumed.alliance.pending_player_id == first_id
    second_id = resumed.players[1].id
    assert second_id is not None
    resumed = await service.choose_alliance_member(resumed, second_id)
    assert resumed.alliance is not None and len(resumed.alliance.pairs) == 1
    await repository.close()


@pytest.mark.asyncio
async def test_concurrent_generations_leave_one_authoritative_result(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "concurrent-generation.db")
    game = await _roster(service, 3, GameMode.WHOLE_BOARD)
    results = await asyncio.gather(
        service.generate(game, seed=50_501),
        service.generate(game, seed=50_502),
        return_exceptions=True,
    )
    assert sum(isinstance(result, Game) for result in results) == 1
    assert sum(isinstance(result, ConflictError) for result in results) == 1
    active = await repository.get_active(game.chat_id)
    assert active is not None and active.setup is not None
    assert active.setup.seed in {50_501, 50_502}
    await repository.close()


@pytest.mark.asyncio
async def test_deleted_database_recreates_clean_schema(tmp_path: Path) -> None:
    path = tmp_path / "deleted.db"
    repository, _ = await _service(path)
    await repository.close()
    path.unlink()

    repository, _ = await _service(path)
    assert await repository.get_latest(12345) is None
    cursor = await repository.connection.execute("SELECT MAX(version) FROM schema_versions")
    version = await cursor.fetchone()
    assert version is not None and version[0] >= 2
    await repository.close()


@pytest.mark.asyncio
async def test_alliance_name_can_be_set_during_draft_and_other_joined_player_can_press(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "alliance-controls.db")
    game = await service.begin(-950, 1, "Alice", "alice", GameMode.WHOLE_BOARD)
    for name in ("Bob", "Carol", "Dave"):
        game = await service.add_placeholder(game, name)
    bob = next(player for player in game.players if player.display_name == "Bob")
    assert bob.id is not None
    await repository.claim(game.id, "Bob", 2, "bob")
    game = await repository.get_game(game.id)
    assert game is not None

    game = await service.begin_alliance(game, seed=50_600)
    game = await service.choose_alliance_method(game, "random")
    pair = game.alliance.pairs[0] if game.alliance is not None else None
    assert pair is not None
    names = {player.id: player.display_name for player in game.players}
    first, second = (names[player_id] for player_id in pair.player_ids)
    game = await service.name_alliance(game, first, second, "Mid Draft Team")
    assert next(item for item in game.alliance.pairs if item.id == pair.id).name == (
        "Mid Draft Team"
    )
    game = await service.choose_alliance_seating(game, AllianceSeating.OPPOSITE)
    options = await service.alliance_options(game)
    step = next(step for step, values in options.items() if values)
    updated = await service.alliance_pick(game, step, options[step][0], 2)
    assert updated.alliance is not None
    await repository.close()


@pytest.mark.asyncio
async def test_whole_board_reroll_is_rejected_after_a_draft_pick(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "reroll-after-pick.db")
    game = await _roster(service, 3, GameMode.WHOLE_BOARD)
    game = await service.generate(game, seed=50_700)
    option = (await repository.available_options(game.id, PickKind.FACTION))[0]
    game = await service.pick(game, PickKind.FACTION, option, game.created_by)
    with pytest.raises(ValueError, match="cannot be rerolled"):
        await service.reroll(game)
    await repository.close()
