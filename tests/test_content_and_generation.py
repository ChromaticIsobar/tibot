from __future__ import annotations

import io
import math
from pathlib import Path

import pytest
from PIL import Image, ImageFont

from tibot.domain import ContentCatalog, ContentError, SetupGenerator
from tibot.domain.layouts import layout_for, slice_layout_for, slice_preview_positions
from tibot.domain.models import BoardGeometry, BoardPosition, BoardRole, Player
from tibot.domain.rendering import BoardRenderer


@pytest.fixture(scope="module")
def catalog() -> ContentCatalog:
    return ContentCatalog.load()


@pytest.mark.parametrize("player_count", range(3, 7))
def test_milty_presets_are_unique_and_reproducible(
    catalog: ContentCatalog, player_count: int
) -> None:
    generator = SetupGenerator(catalog)
    players = list(range(1, player_count + 1))
    first = generator.milty(players, seed=12345)
    second = generator.milty(players, seed=12345)
    assert first.to_dict() == second.to_dict()
    assert len(first.slices) == player_count + 1
    assert len(first.factions) == player_count + 2
    assert len({faction.name for faction in first.factions}) == player_count + 2
    tile_ids = [tile_id for item in first.slices for tile_id in item.tiles]
    assert len(tile_ids) == len(set(tile_ids))
    expected_size = 8 if player_count in (3, 4) else 5
    assert all(len(item.tiles) == expected_size for item in first.slices)
    assert sorted(first.order) == players


@pytest.mark.parametrize(
    ("player_count", "geometry", "systems", "homes", "gaps", "hyperlanes"),
    (
        (3, BoardGeometry.TRIANGLE_3, 24, 3, 9, 0),
        (4, BoardGeometry.RECTANGLE_4, 32, 4, 0, 0),
        (5, BoardGeometry.HYPERLANE_5, 25, 5, 0, 6),
        (6, BoardGeometry.HEXAGON_6, 30, 6, 0, 0),
    ),
)
def test_player_specific_geometry(
    player_count: int,
    geometry: BoardGeometry,
    systems: int,
    homes: int,
    gaps: int,
    hyperlanes: int,
) -> None:
    spec = layout_for(player_count)
    assert spec.geometry is geometry
    assert len(spec.systems) == systems
    assert len(spec.homes) == homes
    assert len(spec.gaps) == gaps
    assert len(spec.hyperlanes) == hyperlanes
    assert len(set(spec.systems)) == systems


def test_three_player_geometry_is_the_original_sparse_triangle() -> None:
    spec = layout_for(3)
    assert spec.homes == tuple(BoardPosition(3, angle) for angle in (3, 9, 15))
    assert set(spec.gaps) == {
        BoardPosition(3, angle) for angle in (17, 0, 1, 5, 6, 7, 11, 12, 13)
    }
    assert all(len(region) == 8 for region in spec.regions)


@pytest.mark.parametrize(("player_count", "size"), ((3, 8), (4, 8), (5, 5), (6, 5)))
def test_slice_layouts_use_original_geometry(player_count: int, size: int) -> None:
    spec = slice_layout_for(player_count)
    assert len(spec.homes) == player_count
    assert all(len(region) == size for region in spec.regions)
    assert len(slice_preview_positions(player_count)) == size + 1
    positions = [position for region in spec.regions for position in region]
    assert len(positions) == len(set(positions))


def test_four_player_slice_geometry_has_its_own_home_coordinates() -> None:
    assert slice_layout_for(4).homes == tuple(
        BoardPosition(3, angle) for angle in (11, 16, 2, 7)
    )


def test_five_player_hyperlanes_match_the_original_layout() -> None:
    assert layout_for(5).hyperlanes == tuple(
        (BoardPosition(*position), tile_id, 0)
        for position, tile_id in zip(
            ((1, 3), (2, 5), (3, 8), (3, 9), (3, 10), (2, 7)),
            ("85A", "88A", "83A", "86A", "84A", "87A"),
            strict=True,
        )
    )


@pytest.mark.parametrize("player_count", range(3, 7))
@pytest.mark.parametrize("slices", (False, True))
def test_empty_generation_board_has_numbered_seat_geometry(
    catalog: ContentCatalog, player_count: int, slices: bool
) -> None:
    board = SetupGenerator(catalog).empty_board(player_count, slices=slices)
    assert sum(tile.role is BoardRole.HOME_PLACEHOLDER for tile in board.tiles) == player_count
    assert sum(tile.position.radius == 0 for tile in board.tiles) == 1
    assert sum(tile.role is BoardRole.HYPERLANE for tile in board.tiles) == (
        6 if player_count == 5 else 0
    )
    image = BoardRenderer(catalog.tile_image_dir).render_board(board)
    assert image.startswith(b"\x89PNG\r\n\x1a\n")


def test_four_player_slice_placeholders_use_slice_home_numbers(
    catalog: ContentCatalog,
) -> None:
    generator = SetupGenerator(catalog)
    board = generator.empty_board(4, slices=True)
    renderer = BoardRenderer(catalog.tile_image_dir)
    homes = slice_layout_for(4).homes
    captions = []
    for seat, position in enumerate(homes, 1):
        placeholder = board.tile_at(position)
        assert placeholder is not None
        _, caption = renderer._tile_image(placeholder, homes, (100, 100))
        captions.append(caption)
        assert caption == f"SEAT {seat}"
    assert captions == ["SEAT 1", "SEAT 2", "SEAT 3", "SEAT 4"]


def test_four_player_slice_preview_has_even_and_odd_shapes() -> None:
    even = slice_preview_positions(4, "even")
    odd = slice_preview_positions(4, "odd")
    assert len(even) == len(odd) == 9
    assert even != odd
    assert even[-1] == BoardPosition(2, 8)
    assert odd[-1] == BoardPosition(3, 17)


@pytest.mark.parametrize(
    ("player_count", "blue", "red", "anomalies"),
    ((3, 14, 10, 6), (4, 20, 12, 9), (5, 15, 10, 5), (6, 18, 12, 6)),
)
def test_whole_board_is_seeded_and_has_expected_composition(
    catalog: ContentCatalog,
    player_count: int,
    blue: int,
    red: int,
    anomalies: int,
) -> None:
    generator = SetupGenerator(catalog)
    players = list(range(1, player_count + 1))
    first = generator.whole_board(players, seed=9876)
    second = generator.whole_board(players, seed=9876)
    assert first.to_dict() == second.to_dict()
    assert first.board is not None
    systems = [
        tile
        for tile in first.board.tiles
        if tile.role is BoardRole.SYSTEM and tile.position.radius > 0
    ]
    assert len(systems) == blue + red
    assert len({tile.tile_id for tile in systems}) == len(systems)
    tiles = [catalog.tiles[str(item.tile_id)] for item in systems]
    assert sum(tile.color == "blue" for tile in tiles) == blue
    assert sum(tile.color == "red" for tile in tiles) == red
    assert sum(tile.anomaly is not None for tile in tiles) == anomalies
    assert sum(tile.wormhole == "alpha" for tile in tiles) == 2
    assert sum(tile.wormhole == "beta" for tile in tiles) == 2
    assert sorted(first.order) == players


def test_player_count_validation(catalog: ContentCatalog) -> None:
    generator = SetupGenerator(catalog)
    with pytest.raises(ValueError, match="3 to 6"):
        generator.milty([1, 2], seed=1)
    with pytest.raises(ValueError, match="unique"):
        generator.whole_board([1, 2, 2], seed=1)


def test_random_choice_ignores_empty_values_and_is_reproducible(
    catalog: ContentCatalog,
) -> None:
    generator = SetupGenerator(catalog)
    choices = [" Alpha ", "", "  ", "Beta"]
    assert generator.random_choice(choices, seed=99) == generator.random_choice(
        choices, seed=99
    )
    selected, seed = generator.random_choice(choices, seed=99)
    assert selected in {"Alpha", "Beta"}
    assert seed == 99
    with pytest.raises(ValueError, match="non-empty"):
        generator.random_choice(["", " "])


def test_random_die_is_inclusive_seeded_and_validated(catalog: ContentCatalog) -> None:
    generator = SetupGenerator(catalog)
    first = generator.random_die(20, seed=123)
    assert first == generator.random_die(20, seed=123)
    assert 1 <= first[0] <= 20
    assert first[1] == 123
    assert generator.random_die(1, seed=5)[0] == 1
    with pytest.raises(ValueError, match="at least one"):
        generator.random_die(0)


def test_random_roll_is_seeded_and_reports_threshold_count(catalog: ContentCatalog) -> None:
    generator = SetupGenerator(catalog)
    first = generator.random_roll(5, 6, 4, seed=123)
    assert first == generator.random_roll(5, 6, 4, seed=123)
    assert len(first[0]) == 5
    assert all(1 <= result <= 6 for result in first[0])
    assert first[2] == sum(result >= 4 for result in first[0])
    assert generator.random_roll(2, 1, seed=5)[2] is None
    with pytest.raises(ValueError):
        generator.random_roll(0, 6)
    with pytest.raises(ValueError):
        generator.random_roll(2, 0)


def test_custom_slice_and_faction_pool_sizes(catalog: ContentCatalog) -> None:
    setup = SetupGenerator(catalog).milty(
        [1, 2, 3], seed=7, faction_count=7, slice_count=5
    )
    assert len(setup.factions) == 7
    assert len(setup.slices) == 5


def test_slice_board_preview_appears_as_soon_as_a_player_gets_a_seat(
    catalog: ContentCatalog,
) -> None:
    generator = SetupGenerator(catalog)
    setup = generator.milty([1, 2, 3], seed=8)
    players = [Player(1, "One"), Player(2, "Two"), Player(3, "Three")]
    preview = generator.preview_board(setup, players)
    assert preview is not None
    assert sum(tile.role is BoardRole.SLICE_PLACEHOLDER for tile in preview.tiles) == 24
    players[0].seat = 2
    preview = generator.preview_board(setup, players)
    assert preview is not None
    assert sum(tile.role is BoardRole.SYSTEM for tile in preview.tiles) == 1
    assert sum(tile.role is BoardRole.SLICE_PLACEHOLDER for tile in preview.tiles) == 24
    players[0].slice_id = setup.slices[0].id
    preview = generator.preview_board(setup, players)
    assert preview is not None
    assert sum(tile.role is BoardRole.SYSTEM for tile in preview.tiles) == 9
    assert sum(tile.role is BoardRole.SLICE_PLACEHOLDER for tile in preview.tiles) == 16


def test_slice_preview_labels_unassigned_regions_by_seat(
    catalog: ContentCatalog,
) -> None:
    generator = SetupGenerator(catalog)
    setup = generator.milty([1, 2, 3, 4], seed=8)
    preview = generator.preview_board(
        setup, [Player(index, f"Player {index}") for index in range(1, 5)]
    )
    assert preview is not None
    placeholders = [
        tile for tile in preview.tiles if tile.role is BoardRole.SLICE_PLACEHOLDER
    ]
    assert {tile.tile_id for tile in placeholders} == {
        "1",
        "2",
        "3",
        "4",
    }


def test_slice_board_image_refreshes_for_seat_faction_and_slice_picks(
    catalog: ContentCatalog,
) -> None:
    generator = SetupGenerator(catalog)
    setup = generator.milty([1, 2, 3], seed=9)
    renderer = BoardRenderer(catalog.tile_image_dir)
    players = [Player(1, "Alice"), Player(2, "Bob"), Player(3, "Carol")]
    players[0].seat = 1
    seat_board = generator.preview_board(setup, players)
    assert seat_board is not None
    captions: list[str] = []

    def capture_caption(image, position, caption, font_size, max_width) -> None:  # type: ignore[no-untyped-def]
        captions.append(caption)

    renderer._caption = capture_caption  # type: ignore[method-assign]
    seat_image = renderer.render_board(
        seat_board,
        {slice_layout_for(3).homes[0]: players[0].display_name},
    )
    assert "Alice" in captions

    players[0].faction = setup.factions[0].name
    faction_board = generator.preview_board(setup, players)
    assert faction_board is not None
    faction_image = renderer.render_board(faction_board)

    players[0].slice_id = setup.slices[0].id
    slice_board = generator.preview_board(setup, players)
    assert slice_board is not None
    slice_image = renderer.render_board(slice_board)
    assert seat_image != faction_image != slice_image


def test_missing_submodule_has_actionable_error(tmp_path: Path) -> None:
    with pytest.raises(ContentError, match="submodule update --init --recursive"):
        ContentCatalog.load(tmp_path / "missing")


@pytest.mark.parametrize("player_count", range(3, 7))
def test_renderer_produces_tightly_cropped_native_png(
    catalog: ContentCatalog, player_count: int
) -> None:
    setup = SetupGenerator(catalog).whole_board(
        list(range(1, player_count + 1)), seed=42
    )
    assert setup.board is not None
    data = BoardRenderer(catalog.tile_image_dir).render_board(setup.board)
    image = Image.open(io.BytesIO(data))
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert image.mode == "RGBA"
    assert 1_800 <= image.width <= 2_100
    assert 1_850 <= image.height <= 2_300
    assert len(data) > 100_000


def test_home_name_uses_default_font_or_shrinks_to_fit(catalog: ContentCatalog) -> None:
    renderer = BoardRenderer(catalog.tile_image_dir)
    short = renderer._fitted_font("Ada", 59, 295)
    long = renderer._fitted_font("A very long placeholder player name", 59, 295)
    assert isinstance(short, ImageFont.FreeTypeFont)
    assert isinstance(long, ImageFont.FreeTypeFont)
    assert short.size == 59
    assert long.size < short.size
    left, _, right, _ = long.getbbox(
        "A very long placeholder player name",
        stroke_width=max(2, math.ceil(long.size * 0.1)),
    )
    assert right - left <= 295
