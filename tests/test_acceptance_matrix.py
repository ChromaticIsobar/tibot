from __future__ import annotations

from pathlib import Path

import pytest

from tibot.application import GameService
from tibot.domain import ContentCatalog, SetupGenerator
from tibot.domain.models import BoardRole, Game, GameMode, GameStatus, PickKind
from tibot.domain.rendering import BoardRenderer
from tibot.infrastructure.database import GameRepository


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
    assert await service.render_result(completed)
    await repository.close()
