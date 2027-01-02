from __future__ import annotations

from pathlib import Path

import pytest

from tibot.application import GameService
from tibot.domain import ContentCatalog, SetupGenerator
from tibot.domain.models import (
    AllianceSeating,
    BoardRole,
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
        SetupGenerator(catalog),
        BoardRenderer(catalog.tile_image_dir),
    )


@pytest.mark.asyncio
async def test_roster_survives_restart_and_handle_placeholder_is_claimed(tmp_path: Path) -> None:
    path = tmp_path / "game.db"
    repository, service = await _service(path)
    game = await service.begin(-100, 11, "Creator", "creator", GameMode.MILTY)
    game = await service.add_placeholder(game, "@future_player")
    game_id = game.id
    await repository.close()

    repository, service = await _service(path)
    resumed = await repository.get_active(-100)
    assert resumed is not None and resumed.id == game_id
    game = await service.join(resumed, 22, "Future Player", "future_player")
    assert len(game.players) == 2
    claimed = next(player for player in game.players if player.telegram_user_id == 22)
    assert claimed.display_name == "@future_player"
    await repository.close()


@pytest.mark.asyncio
async def test_matching_current_picker_is_claimed_by_first_choice(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "pick-claim.db")
    game = await repository.create_game(-101, 1, GameMode.WHOLE_BOARD)
    for username in ("alice", "bob", "carol"):
        await repository.add_player(
            game.id, f"@{username}", telegram_username=username
        )
    loaded = await repository.get_game(game.id)
    assert loaded is not None
    game = await service.generate(loaded, seed=17)
    draft = await repository.get_draft(game.id)
    current = next(player for player in game.players if player.id == draft.current_player_id)
    assert current.telegram_username is not None
    faction = (await repository.available_options(game.id, PickKind.FACTION))[0]

    game = await service.pick(
        game,
        PickKind.FACTION,
        faction,
        99,
        current.telegram_username.upper(),
    )

    claimed = next(player for player in game.players if player.id == current.id)
    assert claimed.telegram_user_id == 99
    assert claimed.faction == faction
    await repository.close()


@pytest.mark.asyncio
async def test_unjoined_admin_override_can_pick_and_undo(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "admin-control.db")
    game = await service.begin(-102, 11, "Creator", "creator", GameMode.WHOLE_BOARD)
    game = await service.add_placeholder(game, "Bob")
    game = await service.add_placeholder(game, "Carol")
    game = await service.generate(game, seed=19)
    option = (await repository.available_options(game.id, PickKind.FACTION))[0]

    with pytest.raises(ValueError, match="Only joined players"):
        await service.pick(game, PickKind.FACTION, option, 99)

    game = await service.pick(
        game, PickKind.FACTION, option, 99, allow_unjoined=True
    )
    assert any(player.faction == option for player in game.players)
    game, _, _ = await service.undo_last_choice(game, 99, allow_unjoined=True)
    assert all(player.faction != option for player in game.players)
    await repository.close()


@pytest.mark.asyncio
async def test_joined_player_can_remove_exact_roster_name(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "remove-player.db")
    game = await service.begin(-150, 11, "Creator", "creator", GameMode.MILTY)
    game = await service.add_placeholder(game, "Offline Player")
    game = await service.add_placeholder(game, "Third")
    game = await service.remove_player(game, "offline player", 11)
    assert [player.display_name for player in game.players] == ["Creator", "Third"]

    game = await service.add_placeholder(game, "Replacement")
    game = await service.generate(game, seed=10)
    with pytest.raises(ValueError, match="No roster player"):
        await service.remove_player(game, "Third", 11)
    await repository.close()


@pytest.mark.asyncio
async def test_roster_command_inputs_reject_malformed_or_ambiguous_references(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "command-errors.db")
    game = await service.begin(-151, 11, "Alice", "alice", GameMode.MILTY)
    game = await service.add_placeholder(game, "Bob")

    with pytest.raises(ValueError, match="exactly one"):
        await service.name_alliance(game, "Missing", "Bob", "Team")
    with pytest.raises(ValueError, match="different players"):
        await service.name_alliance(game, "Alice", "Alice", "Team")
    with pytest.raises(ValueError, match="1 to 60"):
        await service.name_alliance(game, "Alice", "Bob", " ")
    with pytest.raises(ValueError, match="player name"):
        await service.remove_player(game, "", 11)
    with pytest.raises(ValueError, match="unclaimed placeholder"):
        await repository.claim(game.id, "Missing", 22, "missing")
    await repository.close()


@pytest.mark.asyncio
async def test_complete_milty_draft_and_reject_stale_revision(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "draft.db")
    game = await service.begin(-200, 101, "One", "one", GameMode.MILTY)
    game = await service.add_placeholder(game, "Two")
    game = await service.add_placeholder(game, "Three")
    stale = game
    game = await service.generate(game, seed=55)
    assert game.status is GameStatus.DRAFTING

    with pytest.raises(ConflictError, match="changed"):
        await service.generate(stale, seed=56)

    while True:
        draft = await repository.get_draft(game.id)
        if draft.complete:
            break
        player = next(item for item in game.players if item.id == draft.current_player_id)
        kind = next(
            candidate
            for candidate, current in (
                (PickKind.FACTION, player.faction),
                (PickKind.SLICE, player.slice_id),
                (PickKind.SEAT, player.seat),
            )
            if current is None
        )
        option = (await repository.available_options(game.id, kind))[0]
        actor = player.telegram_user_id or 101
        game = await service.pick(game, kind, option, actor)

    assert game.status is GameStatus.DRAFTING
    game = await service.confirm_start(game, 101)
    assert game.status is GameStatus.COMPLETE
    assert all(player.faction and player.slice_id and player.seat for player in game.players)
    assert len({player.faction for player in game.players}) == 3
    assert len({player.slice_id for player in game.players}) == 3
    assert len({player.seat for player in game.players}) == 3
    assert game.setup is not None
    assert game.setup.board is not None
    assert sum(
        tile.role is BoardRole.HOME_SYSTEM for tile in game.setup.board.tiles
    ) == 3
    speaker = next(player for player in game.players if player.seat == 1)
    assert game.setup.speaker_player_id == speaker.id
    assert game.setup.speaker_seed is None
    assert await service.render_result(game)
    await repository.close()


@pytest.mark.asyncio
async def test_alliance_random_opposite_draft_maps_two_players_per_team(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "alliance.db")
    game = await service.begin(-700, 1, "Alice", "alice", GameMode.WHOLE_BOARD)
    for name in ("Bob", "Carol", "Dave"):
        game = await service.add_placeholder(game, name)
    game = await service.begin_alliance(game, seed=77)
    game = await service.choose_alliance_method(game, "random")
    assert game.alliance is not None and len(game.alliance.pairs) == 2
    pair = game.alliance.pairs[0]
    names = {player.id: player.display_name for player in game.players}
    first, second = (names[player_id] for player_id in pair.player_ids)
    game = await service.name_alliance(game, first, second, "The Alliance")
    game = await service.choose_alliance_seating(game, AllianceSeating.OPPOSITE)

    first_options = await service.alliance_options(game)
    assert {"seat_pair", "faction1"}.issubset(first_options)
    assert "faction2" not in first_options
    game = await service.alliance_pick(game, "faction1", first_options["faction1"][0], 1)

    while game.alliance is not None and not game.alliance.complete:
        options = await service.alliance_options(game)
        assert any(options.values()), (
            game.alliance.turn_index,
            game.alliance.turns,
            game.alliance.draft_values,
            game.alliance.turns[game.alliance.turn_index]["pair_id"],
        )
        step = next(step for step, values in options.items() if values)
        game = await service.alliance_pick(game, step, options[step][0], 1)

    assert game.alliance is not None and game.alliance.complete
    assert all(player.faction and player.seat for player in game.players)
    assert len({player.seat for player in game.players}) == 4
    game = await service.confirm_start(game, 1)
    assert game.status is GameStatus.COMPLETE
    assert game.setup is not None
    assert game.setup.speaker_player_id is None
    assert game.setup.speaker_seat in {player.seat for player in game.players}
    await repository.close()


@pytest.mark.asyncio
async def test_alliance_component_turns_use_repeating_endpoint_snake(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "alliance-snake.db")
    game = await service.begin(-702, 1, "Alice", "alice", GameMode.WHOLE_BOARD)
    for name in ("Bob", "Carol", "Dave", "Eve", "Frank"):
        game = await service.add_placeholder(game, name)
    game = await service.begin_alliance(game, seed=77)
    game = await service.choose_alliance_method(game, "random")
    game = await service.choose_alliance_seating(game, AllianceSeating.OPPOSITE)

    assert game.alliance is not None
    order = [pair.id for pair in game.alliance.pairs]
    turn_order = [int(turn["pair_id"]) for turn in game.alliance.turns]
    order = turn_order[: len(order)]
    assert turn_order[: len(order) * 3] == (
        order + list(reversed(order)) + order
    )

    picked_pairs = []
    for _ in range(len(order) * 3):
        options = await service.alliance_options(game)
        picked_pairs.append(int(game.alliance.turns[game.alliance.turn_index]["pair_id"]))
        step = next(step for step, values in options.items() if values)
        game = await service.alliance_pick(game, step, options[step][0], 1)
    assert picked_pairs == order + list(reversed(order)) + order
    await repository.close()


@pytest.mark.asyncio
async def test_alliance_manual_pairing_and_team_name(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "manual-alliance.db")
    game = await service.begin(-701, 1, "Alice", "alice", GameMode.MILTY)
    for name in ("Bob", "Carol", "Dave"):
        game = await service.add_placeholder(game, name)
    with pytest.raises(ValueError, match="Teams must be assigned"):
        await service.name_alliance(game, "Alice", "Bob", "The Alliance")
    game = await service.begin_alliance(game, seed=77)
    game = await service.choose_alliance_method(game, "manual")
    ids = {player.display_name: player.id for player in game.players}
    assert ids["Alice"] is not None and ids["Bob"] is not None
    game = await service.choose_alliance_member(game, ids["Alice"])
    game = await service.choose_alliance_member(game, ids["Bob"])
    assert game.alliance is not None
    game = await service.name_alliance(game, "Alice", "Bob", "The Alliance")
    assert game.alliance.pairs[0].name == "The Alliance"
    await repository.close()


@pytest.mark.asyncio
async def test_alliance_adjacent_slice_draft_constrains_and_maps_choices(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "adjacent-alliance.db")
    game = await service.begin(-703, 1, "Alice", "alice", GameMode.MILTY)
    for name in ("Bob", "Carol", "Dave"):
        game = await service.add_placeholder(game, name)
    game = await service.begin_alliance(game, seed=91)
    game = await service.choose_alliance_method(game, "random")
    game = await service.choose_alliance_seating(game, AllianceSeating.ADJACENT)
    while game.alliance is not None and not game.alliance.complete:
        options = await service.alliance_options(game)
        assert any(options.values()), (
            game.alliance.turn_index,
            game.alliance.turns,
            game.alliance.draft_values,
        )
        step = next(step for step, values in options.items() if values)
        game = await service.alliance_pick(game, step, options[step][0], 1)

    assert game.alliance is not None and game.alliance.complete
    assert all(player.faction and player.slice_id and player.seat for player in game.players)
    assert len({player.faction for player in game.players}) == 4
    assert len({player.slice_id for player in game.players}) == 4
    assert len({player.seat for player in game.players}) == 4
    await repository.close()


@pytest.mark.asyncio
async def test_alliance_team_names_are_unique_after_pairing(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "alliance-names.db")
    game = await service.begin(-704, 1, "Alice", "alice", GameMode.WHOLE_BOARD)
    for name in ("Bob", "Carol", "Dave"):
        game = await service.add_placeholder(game, name)
    game = await service.begin_alliance(game, seed=77)
    game = await service.choose_alliance_method(game, "random")
    assert game.alliance is not None
    names = {player.id: player.display_name for player in game.players}
    first_pair, second_pair = game.alliance.pairs
    first = [names[player_id] for player_id in first_pair.player_ids]
    second = [names[player_id] for player_id in second_pair.player_ids]
    game = await service.name_alliance(game, first[0], first[1], "The Alliance")
    with pytest.raises(ValueError, match="already in use"):
        await service.name_alliance(game, second[0], second[1], "The Alliance")
    await repository.close()


@pytest.mark.asyncio
async def test_roster_cap_is_six_players(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "player-cap.db")
    game = await service.begin(-702, 1, "One", "one", GameMode.WHOLE_BOARD)
    for index in range(2, 7):
        game = await service.add_placeholder(game, f"Player {index}")
    with pytest.raises(ValueError, match="at most 6 players"):
        await service.add_placeholder(game, "Player 7")
    await repository.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("count", (2, 3, 5))
async def test_alliance_requires_even_roster_larger_than_two(
    tmp_path: Path, count: int
) -> None:
    repository, service = await _service(tmp_path / f"alliance-ineligible-{count}.db")
    game = await service.begin(-703 - count, 1, "One", "one", GameMode.WHOLE_BOARD)
    for index in range(2, count + 1):
        game = await service.add_placeholder(game, f"Player {index}")
    with pytest.raises(ValueError, match="even roster of at least 4"):
        await service.begin_alliance(game)
    await repository.close()


@pytest.mark.asyncio
async def test_undo_choice_rewinds_later_picks_and_restores_options(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "undo.db")
    game = await service.begin(-250, 101, "One", "one", GameMode.MILTY)
    game = await service.add_placeholder(game, "Two")
    game = await service.add_placeholder(game, "Three")
    game = await service.generate(game, seed=75)
    picked_names: list[str] = []
    picked_values: list[str] = []
    for _ in range(3):
        draft = await repository.get_draft(game.id)
        player = next(item for item in game.players if item.id == draft.current_player_id)
        value = (await repository.available_options(game.id, PickKind.FACTION))[0]
        picked_names.append(player.display_name)
        picked_values.append(value)
        game = await service.pick(
            game, PickKind.FACTION, value, player.telegram_user_id or 101
        )

    game, rewound = await service.undo_choice(
        game, picked_names[1], PickKind.FACTION, 101
    )
    assert rewound == 2
    draft = await repository.get_draft(game.id)
    assert draft.pick_index == 1
    by_name = {player.display_name: player for player in game.players}
    assert by_name[picked_names[0]].faction == picked_values[0]
    assert by_name[picked_names[1]].faction is None
    assert by_name[picked_names[2]].faction is None
    available = await repository.available_options(game.id, PickKind.FACTION)
    assert picked_values[1] in available
    assert picked_values[2] in available
    await repository.close()


@pytest.mark.asyncio
async def test_completed_draft_can_undo_last_choice_before_start(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "confirm.db")
    game = await service.begin(-275, 101, "One", "one", GameMode.WHOLE_BOARD)
    game = await service.add_placeholder(game, "Two")
    game = await service.add_placeholder(game, "Three")
    game = await service.generate(game, seed=85)

    while True:
        draft = await repository.get_draft(game.id)
        if draft.complete:
            break
        player = next(item for item in game.players if item.id == draft.current_player_id)
        kind = next(
            candidate
            for candidate, current in (
                (PickKind.FACTION, player.faction),
                (PickKind.SEAT, player.seat),
            )
            if current is None
        )
        option = (await repository.available_options(game.id, kind))[0]
        game = await service.pick(game, kind, option, player.telegram_user_id or 101)

    assert game.status is GameStatus.DRAFTING
    assert game.setup is not None and game.setup.speaker_player_id is None
    completed_pick_index = (await repository.get_draft(game.id)).pick_index
    game, player_name, kind = await service.undo_last_choice(game, 101)
    draft = await repository.get_draft(game.id)
    assert not draft.complete
    assert draft.pick_index == completed_pick_index - 1
    assert draft.current_player_id == next(
        player.id for player in game.players if player.display_name == player_name
    )

    game, _, _ = await service.undo_last_choice(game, 101)
    assert (await repository.get_draft(game.id)).pick_index == completed_pick_index - 2

    while True:
        draft = await repository.get_draft(game.id)
        if draft.complete:
            break
        player = next(item for item in game.players if item.id == draft.current_player_id)
        kind = next(
            candidate
            for candidate, current in (
                (PickKind.FACTION, player.faction),
                (PickKind.SEAT, player.seat),
            )
            if current is None
        )
        option = (await repository.available_options(game.id, kind))[0]
        game = await service.pick(game, kind, option, 101)
    game = await service.confirm_start(game, 101)
    assert game.status is GameStatus.COMPLETE
    assert game.setup is not None and game.setup.speaker_player_id is not None
    await repository.close()


@pytest.mark.asyncio
async def test_whole_board_reroll_retains_previous_result(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "whole.db")
    game = await service.begin(-300, 1, "One", "one", GameMode.WHOLE_BOARD)
    game = await service.add_placeholder(game, "Two")
    game = await service.add_placeholder(game, "Three")
    game = await service.generate(game, seed=100)
    assert game.status is GameStatus.DRAFTING
    assert game.setup is not None and game.setup.seed == 100
    assert game.setup.speaker_player_id is None

    while True:
        draft = await repository.get_draft(game.id)
        if draft.complete:
            break
        player = next(item for item in game.players if item.id == draft.current_player_id)
        kind = next(
            candidate
            for candidate, current in (
                (PickKind.FACTION, player.faction),
                (PickKind.SEAT, player.seat),
            )
            if current is None
        )
        option = (await repository.available_options(game.id, kind))[0]
        game = await service.pick(game, kind, option, player.telegram_user_id or 1)

    assert game.status is GameStatus.DRAFTING
    assert game.setup is not None and game.setup.speaker_player_id is None
    game = await service.confirm_start(game, 1)
    assert game.status is GameStatus.COMPLETE
    assert game.setup is not None
    assert game.setup.speaker_player_id in {player.id for player in game.players}
    assert game.setup.speaker_seed is not None
    assert game.setup.board is not None
    assert sum(
        tile.role is BoardRole.HOME_SYSTEM for tile in game.setup.board.tiles
    ) == 3

    rerolled = await service.reroll(game)
    assert rerolled.setup is not None and rerolled.setup.seed != 100
    assert rerolled.previous_setup is not None and rerolled.previous_setup.seed == 100
    assert rerolled.status is GameStatus.DRAFTING
    assert rerolled.setup.speaker_player_id is None
    assert all(
        player.faction is None and player.slice_id is None and player.seat is None
        for player in rerolled.players
    )
    await repository.close()


@pytest.mark.asyncio
async def test_migration_archives_incompatible_active_drafts(tmp_path: Path) -> None:
    path = tmp_path / "migration.db"
    repository, service = await _service(path)
    game = await service.begin(-400, 1, "One", "one", GameMode.WHOLE_BOARD)
    game = await service.add_placeholder(game, "Two")
    game = await service.add_placeholder(game, "Three")
    game = await service.generate(game, seed=200)
    assert game.status is GameStatus.DRAFTING
    sql_root = Path(__file__).parent / "sql"
    await repository.connection.execute(
        (sql_root / "downgrade_to_v1.sql").read_text(encoding="utf-8")
    )
    await repository.connection.commit()
    await repository.close()

    repository, _ = await _service(path)
    migrated = await repository.get_game(game.id)
    assert migrated is not None
    assert migrated.status is GameStatus.ARCHIVED
    cursor = await repository.connection.execute(
        (sql_root / "schema_version_count.sql").read_text(encoding="utf-8")
    )
    version_row = await cursor.fetchone()
    assert version_row is not None and version_row[0] == 1
    await repository.close()


@pytest.mark.asyncio
async def test_whole_board_can_complete_without_a_draft(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "board-only.db")
    game = await service.begin(-500, 1, "One", "one", GameMode.WHOLE_BOARD)
    game = await service.add_placeholder(game, "Two")
    game = await service.add_placeholder(game, "Three")
    game = await service.generate_board_only(game, seed=300)
    assert game.status is GameStatus.COMPLETE
    assert game.setup is not None and game.setup.board_only
    assert game.setup.seed == 300
    assert game.setup.order == []
    assert game.setup.factions == []
    assert game.setup.speaker_player_id is None
    assert await service.render_result(game)
    rerolled = await service.reroll(game)
    assert rerolled.status is GameStatus.COMPLETE
    assert rerolled.setup is not None and rerolled.setup.board_only
    assert rerolled.previous_setup is not None and rerolled.previous_setup.seed == 300
    await repository.close()


@pytest.mark.asyncio
async def test_undo_choice_resolves_player_handle(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "undo-handle.db")
    game = await repository.create_game(-251, 101, GameMode.WHOLE_BOARD)
    for user_id, username in enumerate(("MarcoTiraboschi", "PlayerTwo", "PlayerThree"), 101):
        await repository.add_player(
            game.id,
            username,
            user_id,
            username,
        )
    game = await repository.get_game(game.id)
    assert game is not None
    game = await service.generate(game, seed=76)
    draft = await repository.get_draft(game.id)
    current = next(player for player in game.players if player.id == draft.current_player_id)
    option = (await repository.available_options(game.id, PickKind.FACTION))[0]
    game = await service.pick(
        game,
        PickKind.FACTION,
        option,
        current.telegram_user_id or 101,
        current.telegram_username,
    )

    game, rewound, kind = await service.undo_player_choice(
        game, f"@{current.telegram_username}", 101
    )

    assert rewound == 1
    assert kind is PickKind.FACTION
    assert next(
        player for player in game.players if player.id == current.id
    ).faction is None
    await repository.close()


@pytest.mark.asyncio
async def test_alliance_name_can_target_a_member_of_an_assigned_team(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "alliance-name-shortcuts.db")
    game = await service.begin(-152, 11, "Alice", "alice", GameMode.WHOLE_BOARD)
    for name in ("Bob", "Carol", "Dave"):
        game = await service.add_placeholder(game, name)
    game = await service.begin_alliance(game, seed=7)
    game = await service.choose_alliance_method(game, "random")

    game = await service.name_alliance_for_member(game, "@alice", "The Alliance")
    assert game.alliance is not None
    team = next(pair for pair in game.alliance.pairs if 1 in pair.player_ids)
    assert team.name == "The Alliance"

    game = await service.name_alliance_for_member(game, "Alice", "Renamed Team")
    assert game.alliance is not None
    team = next(pair for pair in game.alliance.pairs if 1 in pair.player_ids)
    assert team.name == "Renamed Team"
    other_id = next(
        player_id
        for pair in game.alliance.pairs
        if pair.id != team.id
        for player_id in pair.player_ids
    )
    other = next(player for player in game.players if player.id == other_id)
    with pytest.raises(ValueError, match="different teams"):
        await service.name_alliance(game, "Alice", other.display_name, "Wrong Team")
    await repository.close()


@pytest.mark.asyncio
async def test_latest_completed_setup_is_available_after_current_setup_ends(
    tmp_path: Path,
) -> None:
    repository, service = await _service(tmp_path / "latest-complete.db")
    game = await service.begin(-550, 1, "One", "one", GameMode.WHOLE_BOARD)
    for name in ("Two", "Three"):
        game = await service.add_placeholder(game, name)
    completed = await service.generate_board_only(game, seed=301)

    newer = await repository.create_game(-550, 2, GameMode.MILTY)
    await repository.cancel(newer)

    latest = await repository.get_latest_completed(-550)
    assert latest is not None and latest.id == completed.id
    await repository.close()


@pytest.mark.asyncio
async def test_reroll_completed_alliance_clears_old_assignments(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "alliance-reroll.db")
    game = await service.begin(-501, 1, "One", "one", GameMode.WHOLE_BOARD)
    for name in ("Two", "Three", "Four"):
        game = await service.add_placeholder(game, name)
    game = await service.begin_alliance(game, seed=301)
    game = await service.choose_alliance_method(game, "random")
    game = await service.choose_alliance_seating(game, AllianceSeating.OPPOSITE)
    while game.alliance is not None and not game.alliance.complete:
        options = await service.alliance_options(game)
        step = next(step for step, values in options.items() if values)
        game = await service.alliance_pick(game, step, options[step][0], 1)
    completed = await service.confirm_start(game, 1)
    rerolled = await service.reroll(completed)

    assert rerolled.status is GameStatus.DRAFTING
    assert rerolled.alliance is None
    assert all(player.faction is None and player.seat is None for player in rerolled.players)
    draft = await repository.get_draft(rerolled.id)
    assert not draft.complete
    await repository.close()


@pytest.mark.asyncio
async def test_new_setup_rejects_superseded_generation(tmp_path: Path) -> None:
    repository, service = await _service(tmp_path / "replacement.db")
    old = await service.begin(-600, 1, "One", "one", GameMode.MILTY)
    old = await service.add_placeholder(old, "Two")
    old = await service.add_placeholder(old, "Three")

    replacement = await service.begin(-600, 1, "One", "one", GameMode.WHOLE_BOARD)
    assert replacement.status is GameStatus.ROSTER
    archived = await repository.get_game(old.id)
    assert archived is not None and archived.status is GameStatus.ARCHIVED
    with pytest.raises(ConflictError, match="changed"):
        await service.generate(old, seed=400)

    active = await repository.get_active(-600)
    assert active is not None and active.id == replacement.id
    await repository.close()
