from __future__ import annotations

import io
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from PIL import Image

from tibot import __version__
from tibot.domain.content import ContentCatalog
from tibot.domain.models import (
    AlliancePair,
    AllianceSeating,
    AllianceState,
    BoardGeometry,
    BoardLayout,
    DraftState,
    Faction,
    Game,
    GameMode,
    GameStatus,
    GeneratedSetup,
    PickKind,
    Player,
    Slice,
)
from tibot.telegram.callbacks import SetupCallback
from tibot.telegram.formatting import FACTION_WIKI_LINKS, faction_link
from tibot.telegram.handler_helpers import _dismiss_control, _prepare_board_upload
from tibot.telegram.handlers import (
    HELP_TEXT,
    _alliance_pick_log_text,
    _can_control,
    _choice_lines,
    _generation_arguments,
    _pick_log_text,
    _recap_link_preview,
    _roll_arguments,
    _send_alliance_pick_log,
    _send_alliance_slice_mapping_previews,
    _send_game,
    _send_slices,
    _setup_choice_log,
    _undo_arguments,
    version_text,
)
from tibot.telegram.views import (
    alliance_draft_keyboard,
    draft_confirmation_keyboard,
    draft_keyboard,
    game_text,
    mode_keyboard,
    roster_keyboard,
    seed_line,
)


def test_setup_callbacks_are_typed_and_fit_telegram_limit() -> None:
    game = Game(123, -100, GameMode.MILTY, GameStatus.ROSTER, 7, 1, [Player(1, "A")])
    markup = roster_keyboard(game)
    callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert callbacks
    assert all(callback is not None and len(callback.encode()) <= 64 for callback in callbacks)
    first = callbacks[0]
    assert first is not None
    parsed = SetupCallback.unpack(first)
    assert parsed.game_id == 123
    assert parsed.revision == 7


def test_mode_keyboard_offers_both_workflows() -> None:
    labels = [button.text for row in mode_keyboard().inline_keyboard for button in row]
    assert labels == ["Slices", "Whole board"]


def test_roster_recap_uses_six_player_cap_and_alliance_even_rule() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.ROSTER, 1, 1)
    game.players = [Player(index, f"Player {index}") for index in range(1, 5)]
    text = game_text(game)
    assert "Players (4/6):" in text
    labels = [
        button.text
        for row in roster_keyboard(game).inline_keyboard
        for button in row
    ]
    assert "Alliance mode" in labels


def test_free_alliance_recap_places_assignments_under_each_player() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [
        Player(
            1,
            "Marco Tiraboschi",
            telegram_user_id=101,
            faction="The Crimson Rebellion",
            seat=6,
        ),
        Player(2, "pippo", telegram_user_id=102, slice_id=3, seat=3),
        Player(
            3,
            "pluto",
            telegram_user_id=103,
            faction="The Argent Flight",
            seat=1,
        ),
        Player(4, "topolino", telegram_user_id=104, seat=2),
    ]
    game.alliance = AllianceState(
        seating=AllianceSeating.FREE,
        pairs=[AlliancePair(1, (4, 2)), AlliancePair(2, (1, 3))],
    )

    text = game_text(game)

    assert (
        "1. Marco Tiraboschi\n"
        '  - <a href="https://twilight-imperium.fandom.com/wiki/'
        'The_Crimson_Rebellion">The Crimson Rebellion</a>\n'
        "  - Seat 6"
    ) in text
    assert "4. topolino\n  - Seat 2" in text
    assert "Teams:\n- topolino &amp; pippo\n- Marco Tiraboschi &amp; pluto" in text
    assert "Teams:\n- topolino & pippo\n  -" not in text


def test_whole_board_roster_offers_board_only_mode() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.ROSTER, 1, 1)
    labels = [
        button.text
        for row in roster_keyboard(game).inline_keyboard
        for button in row
    ]
    assert "Board only (Twilight's Fall)" in labels


def test_help_lists_registered_commands_and_version_uses_package_version() -> None:
    for command in (
        "/setup",
        "/addplayer",
        "/alliancename",
        "/removeplayer",
        "/undo",
        "/generate",
        "/board",
        "/claim",
        "/randomplayer",
        "/choice",
        "/die",
        "/roll",
        "/version",
        "/result",
    ):
        assert command in HELP_TEXT
    assert version_text() == f"TIBot version: {__version__}"


def test_score_and_warnings_are_hidden_as_spoilers() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.COMPLETE, 1, 1)
    game.setup = GeneratedSetup(seed=2, score=4.5, warnings=["check this"])
    text = game_text(game)
    assert "<tg-spoiler>Seed: 2</tg-spoiler>" in text
    assert "<tg-spoiler>Board score: 4.5\nWarning: check this</tg-spoiler>" in text


def test_seed_line_hides_the_complete_line() -> None:
    assert seed_line(8169840071781047999) == (
        "<tg-spoiler>Seed: 8169840071781047999</tg-spoiler>"
    )


def test_setup_choice_logs_keep_a_choice_history() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    assert _setup_choice_log("join", "", game, "Alice", 0) == (
        "<b>Alice</b> joined the setup."
    )
    assert _setup_choice_log("leave", "", game, "Alice", 0) == (
        "<b>Alice</b> left the setup."
    )
    assert _setup_choice_log("generate", "_", game, "Alice", 0) == (
        "<b>Alice</b> chose classic singles mode."
    )
    assert _setup_choice_log(
        "alliance_seating", AllianceSeating.OPPOSITE.value, game, "Bob", 0
    ) == "<b>Bob</b> chose opposite seating."
    assert seed_line(42, "Speaker seed") == (
        "<tg-spoiler>Speaker seed: 42</tg-spoiler>"
    )


@pytest.mark.asyncio
async def test_chat_admin_can_control_without_joining() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.ROSTER, 1, 1)
    game.players = [Player(10, "Alice", telegram_user_id=10)]
    bot = SimpleNamespace(
        get_chat_member=AsyncMock(return_value=SimpleNamespace(status="administrator"))
    )

    assert await _can_control(game, bot, -100, 99)

    bot.get_chat_member.return_value = SimpleNamespace(status="member")
    assert not await _can_control(game, bot, -100, 99)
    assert await _can_control(game, bot, -100, 10)


def test_active_setup_keyboards_offer_a_new_setup() -> None:
    game = Game(1, -1, GameMode.MILTY, GameStatus.ROSTER, 1, 1)
    roster_labels = [
        button.text for row in roster_keyboard(game).inline_keyboard for button in row
    ]
    draft_labels = [
        button.text
        for row in draft_keyboard(
            game,
            Player(1, "A"),
            {kind: [] for kind in PickKind},
        ).inline_keyboard
        for button in row
    ]
    assert "Start new setup" in roster_labels
    assert "Start new setup" in draft_labels


def test_completed_draft_offers_start_and_undo_last_choice() -> None:
    game = Game(1, -1, GameMode.MILTY, GameStatus.DRAFTING, 3, 1)
    labels = [
        button.text
        for row in draft_confirmation_keyboard(game).inline_keyboard
        for button in row
    ]
    assert labels == ["Start", "Undo last choice", "Start new setup"]


def test_pick_log_distinguishes_own_and_proxy_picks() -> None:
    linked = Player(1, "Alice", telegram_user_id=10)
    placeholder = Player(2, "Charlie")
    assert _pick_log_text(
        linked, PickKind.FACTION, "The Xxcha Kingdom", 10, "Alice"
    ) == (
        "<b>Alice</b> chose faction: <b>"
        '<a href="https://twilight-imperium.fandom.com/wiki/The_Xxcha_Kingdom">'
        "The Xxcha Kingdom</a></b>."
    )
    assert _pick_log_text(
        placeholder, PickKind.FACTION, "The Xxcha Kingdom", 20, "Bob"
    ) == (
        "<b>Charlie</b> had their faction picked by <b>Bob</b>: <b>"
        '<a href="https://twilight-imperium.fandom.com/wiki/The_Xxcha_Kingdom">'
        "The Xxcha Kingdom</a></b>."
    )


def test_alliance_pick_log_uses_team_membership_and_name() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [
        Player(1, "Alice", telegram_user_id=10),
        Player(2, "UserB", telegram_user_id=20),
        Player(3, "UserC", telegram_user_id=30),
        Player(4, "UserD", telegram_user_id=40),
    ]
    from tibot.domain.models import AlliancePair, AllianceState

    game.alliance = AllianceState(
        pairs=[AlliancePair(1, (1, 2)), AlliancePair(2, (3, 4), "The Alliance")]
    )

    assert "Alice</b> chose opposite seats for their team" in _alliance_pick_log_text(
        game, 1, "seat_pair", "1-4", "Alice", 10
    )
    assert 'UserC</b> of "The Alliance" chose opposite seats' in _alliance_pick_log_text(
        game, 2, "seat_pair", "1-4", "UserC", 30
    )
    game.alliance.pairs[1].name = None
    assert "Alice</b> chose opposite seats for UserC and UserD's team" in _alliance_pick_log_text(
        game, 2, "seat_pair", "1-4", "Alice", 10
    )
    game.alliance.pairs[1].name = "The Alliance"
    assert 'Alice</b> chose opposite seats for "The Alliance"' in _alliance_pick_log_text(
        game, 2, "seat_pair", "1-4", "Alice", 99
    )


def test_alliance_mapping_pick_log_does_not_link_same_as_a_faction() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [Player(1, "Alice", telegram_user_id=10), Player(2, "Bob")]
    game.alliance = AllianceState(
        pairs=[AlliancePair(1, (1, 2))],
        draft_values={
            "1": {
                "seat_pair": "1-4",
                "faction1": "The Xxcha Kingdom",
                "faction2": "The Winnu",
            }
        },
    )
    text = _alliance_pick_log_text(game, 1, "faction_map", "same", "Alice", 10)
    assert "Seat 1:" in text
    assert "The_Xxcha_Kingdom" in text
    assert "same" not in text


@pytest.mark.asyncio
async def test_alliance_pick_log_disables_faction_link_previews() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [Player(1, "Alice", telegram_user_id=10), Player(2, "Bob")]
    game.alliance = AllianceState(
        pairs=[AlliancePair(1, (1, 2))],
        draft_values={
            "1": {
                "seat_pair": "1-4",
                "faction1": "The Xxcha Kingdom",
                "faction2": "The Winnu",
            }
        },
    )
    message = SimpleNamespace(answer=AsyncMock())

    await _send_alliance_pick_log(
        message, game, 1, "faction_map", "same", "Alice", 10
    )

    options = message.answer.await_args.kwargs["link_preview_options"]
    assert options.is_disabled


@pytest.mark.asyncio
async def test_alliance_faction_pick_log_keeps_faction_link_preview() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [Player(1, "Alice", telegram_user_id=10), Player(2, "Bob")]
    game.alliance = AllianceState(pairs=[AlliancePair(1, (1, 2))])
    message = SimpleNamespace(answer=AsyncMock())

    await _send_alliance_pick_log(
        message, game, 1, "faction1", "The Xxcha Kingdom", "Alice", 10
    )

    assert "link_preview_options" not in message.answer.await_args.kwargs


def test_game_text_uses_member_names_for_unnamed_team() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.PAIRING, 1, 1)
    game.players = [Player(1, "Alice"), Player(2, "Bob")]
    game.alliance = AllianceState(pairs=[AlliancePair(1, (1, 2))])
    assert "- Alice &amp; Bob" in game_text(game)
    assert "- Alice &amp; Bob: Alice & Bob" not in game_text(game)


def test_game_text_does_not_quote_named_team_recap() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.PAIRING, 1, 1)
    game.players = [Player(1, "Alice"), Player(2, "Bob")]
    game.alliance = AllianceState(
        pairs=[AlliancePair(1, (1, 2), "TheBezt")]
    )
    assert "- TheBezt: Alice & Bob" in game_text(game)
    assert '- "TheBezt":' not in game_text(game)


def test_alliance_recap_nests_completed_assignments_under_team() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.COMPLETE, 1, 1)
    game.players = [
        Player(1, "Alice", faction="The Xxcha Kingdom", seat=2),
        Player(2, "Bob", faction="The Winnu", seat=5),
    ]
    game.alliance = AllianceState(
        pairs=[AlliancePair(1, (1, 2), "The Alliance")]
    )
    text = game_text(game)
    assert "1. Alice" in text
    assert "1. Alice - " not in text
    assert "- The Alliance: Alice & Bob" in text
    assert "  - " + faction_link("The Xxcha Kingdom") + ", Seat 2" in text
    assert "  - " + faction_link("The Winnu") + ", Seat 5" in text


def test_alliance_recap_hides_draft_order_until_seating_is_chosen() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.PAIRING, 1, 1)
    game.players = [Player(1, "Alice"), Player(2, "Bob")]
    game.setup = GeneratedSetup(seed=4, order=[1, 2])
    game.alliance = AllianceState(pairs=[AlliancePair(1, (1, 2))])
    assert "Draft order:" not in game_text(game)


def test_constrained_alliance_recap_uses_pair_draft_order() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [Player(1, "Alice"), Player(2, "Bob"), Player(3, "Carol"), Player(4, "Dave")]
    game.setup = GeneratedSetup(seed=4, order=[1, 2, 3, 4])
    game.alliance = AllianceState(
        seating=AllianceSeating.OPPOSITE,
        pairs=[AlliancePair(1, (1, 2)), AlliancePair(2, (3, 4))],
        turns=[
            {"pair_id": 2, "step": "seat_pair"},
            {"pair_id": 1, "step": "seat_pair"},
        ],
    )
    text = game_text(game)
    assert "1. Carol &amp; Dave" in text
    assert "2. Alice &amp; Bob" in text


def test_constrained_alliance_current_pick_uses_member_handles() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [
        Player(1, "Alice Example", telegram_username="alice"),
        Player(2, "Offline Player"),
    ]
    game.setup = GeneratedSetup(seed=4, order=[1, 2])
    game.alliance = AllianceState(
        seating=AllianceSeating.OPPOSITE,
        pairs=[AlliancePair(1, (1, 2), "The Alliance")],
        turns=[{"pair_id": 1, "step": "seat_pair"}],
    )

    text = game_text(game)

    assert 'Current pick: <b>"The Alliance" (@alice &amp; Offline Player)</b>' in text


def test_constrained_alliance_speaker_uses_named_team_and_seat() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.COMPLETE, 1, 1)
    game.players = [
        Player(1, "Alice", faction="The Xxcha Kingdom", seat=3),
        Player(2, "Bob", faction="The Winnu", seat=4),
    ]
    game.setup = GeneratedSetup(seed=4, speaker_seat=3, speaker_seed=9)
    game.alliance = AllianceState(
        seating=AllianceSeating.OPPOSITE,
        pairs=[AlliancePair(1, (1, 2), "The Doctors")],
    )

    text = game_text(game)

    assert "Speaker: <b>The Xxcha Kingdom of The Doctors (Seat 3)</b>" in text
    assert "Speaker seed: 9" in text
    assert "Speaker: <b><a href" not in text


def test_constrained_alliance_speaker_uses_member_names_for_unnamed_team() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.COMPLETE, 1, 1)
    game.players = [
        Player(1, "Alice", faction="The Xxcha Kingdom", seat=3),
        Player(2, "Bob", faction="The Winnu", seat=4),
    ]
    game.setup = GeneratedSetup(seed=4, speaker_seat=3)
    game.alliance = AllianceState(
        seating=AllianceSeating.ADJACENT,
        pairs=[AlliancePair(1, (1, 2))],
    )

    text = game_text(game)

    assert "Speaker: <b>The Xxcha Kingdom of Alice &amp; Bob (Seat 3)</b>" in text
    assert "Speaker: <b><a href" not in text


def test_constrained_alliance_speaker_derives_seat_for_legacy_setup() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.COMPLETE, 1, 1)
    game.players = [
        Player(1, "Alice", faction="The Xxcha Kingdom", seat=3),
        Player(2, "Bob", faction="The Winnu", seat=4),
    ]
    game.setup = GeneratedSetup(seed=4, speaker_player_id=1)
    game.alliance = AllianceState(
        seating=AllianceSeating.OPPOSITE,
        pairs=[AlliancePair(1, (1, 2), "The Doctors")],
    )

    assert "Speaker: <b>The Xxcha Kingdom of The Doctors (Seat 3)</b>" in game_text(game)


def test_constrained_alliance_current_pick_does_not_double_escape_separator() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [
        Player(1, "Alice Example", telegram_username="alice"),
        Player(2, "Offline Player"),
    ]
    game.setup = GeneratedSetup(seed=4, order=[1, 2])
    game.alliance = AllianceState(
        seating=AllianceSeating.OPPOSITE,
        pairs=[AlliancePair(1, (1, 2))],
        turns=[{"pair_id": 1, "step": "seat_pair"}],
    )

    text = game_text(game)

    assert "Current pick: <b>@alice &amp; Offline Player</b>" in text
    assert "&amp;amp;" not in text


def test_constrained_alliance_recap_shows_previous_component_choices() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [Player(1, "Alice"), Player(2, "Bob")]
    game.setup = GeneratedSetup(seed=4, order=[1, 2])
    game.alliance = AllianceState(
        seating=AllianceSeating.OPPOSITE,
        pairs=[AlliancePair(1, (1, 2))],
        draft_values={
            "1": {
                "seat_pair": "1-2",
                "faction1": "The Xxcha Kingdom",
            }
        },
        turns=[{"pair_id": 1, "step": "components"}],
    )
    text = game_text(game)
    assert "Seats: 1 &amp; 2" in text
    assert "The Xxcha Kingdom" in text


def test_alliance_mapping_buttons_show_concrete_assignments() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.alliance = AllianceState(
        seating=AllianceSeating.OPPOSITE,
        pairs=[AlliancePair(1, (1, 2))],
        turns=[{"pair_id": 1, "step": "faction_map"}],
        turn_index=0,
        draft_values={
            "1": {
                "seat_pair": "2-5",
                "faction1": "The Xxcha Kingdom",
                "faction2": "The Winnu",
            }
        },
    )
    labels = [
        button.text
        for row in alliance_draft_keyboard(game, {"faction_map": ["same", "swap"]}).inline_keyboard
        for button in row
    ]
    assert labels[:2] == [
        "Seat 2: The Xxcha Kingdom / Seat 5: The Winnu",
        "Seat 2: The Winnu / Seat 5: The Xxcha Kingdom",
    ]


def test_alliance_slice_mapping_buttons_show_concrete_assignments() -> None:
    game = Game(1, -1, GameMode.MILTY, GameStatus.DRAFTING, 1, 1)
    game.alliance = AllianceState(
        seating=AllianceSeating.OPPOSITE,
        pairs=[AlliancePair(1, (1, 2))],
        turns=[{"pair_id": 1, "step": "slice_map"}],
        turn_index=0,
        draft_values={
            "1": {
                "seat_pair": "2-5",
                "slice1": "1",
                "slice2": "4",
            }
        },
    )
    labels = [
        button.text
        for row in alliance_draft_keyboard(game, {"slice_map": ["same", "swap"]}).inline_keyboard
        for button in row
    ]
    assert labels[:2] == [
        "Seat 2: Slice 1 / Seat 5: Slice 4",
        "Seat 2: Slice 4 / Seat 5: Slice 1",
    ]
def test_faction_links_include_irregular_wiki_pages() -> None:
    assert faction_link("The Universities of Jol-Nar") == (
        '<a href="https://twilight-imperium.fandom.com/wiki/'
        'The_Universities_of_Jol-Nar">The Universities of Jol-Nar</a>'
    )
    assert FACTION_WIKI_LINKS["The L1Z1X Mindnet"].endswith("/The_L1Z1X_Mindnet")
    assert FACTION_WIKI_LINKS["The Firmament"].endswith(
        "/The_Firmament_/_The_Obsidian"
    )
    with pytest.raises(ValueError, match="Missing wiki link"):
        faction_link("Unknown <Faction>")


def test_every_catalog_faction_has_a_wiki_link() -> None:
    catalog_names = {faction.name for faction in ContentCatalog.load().factions}
    assert set(FACTION_WIKI_LINKS) == catalog_names


def test_legacy_faction_names_link_with_canonical_display_names() -> None:
    assert faction_link("The Lizix Mindnet") == (
        '<a href="https://twilight-imperium.fandom.com/wiki/The_L1Z1X_Mindnet">'
        "The L1Z1X Mindnet</a>"
    )
    assert "The Mahact Gene-Sorcerers</a>" in faction_link(
        "The Mahact Gene-sorcerers"
    )
    assert faction_link("The Vuil'raith Cabal") == (
        '<a href="https://twilight-imperium.fandom.com/wiki/The_Vuil%27Raith_Cabal">'
        "The Vuil&#x27;Raith Cabal</a>"
    )


def test_current_picker_uses_linked_telegram_handle() -> None:
    game = Game(1, -1, GameMode.MILTY, GameStatus.DRAFTING, 1, 1)
    linked = Player(1, "Alice Example", telegram_user_id=10, telegram_username="alice")
    placeholder = Player(2, "Offline Player")
    assert "Current pick: <b>@alice</b>" in game_text(game, linked)
    assert "Current pick: <b>Offline Player</b>" in game_text(game, placeholder)


def test_recaps_disable_faction_link_previews() -> None:
    drafting = Game(1, -1, GameMode.MILTY, GameStatus.DRAFTING, 1, 1)
    complete = Game(2, -1, GameMode.MILTY, GameStatus.COMPLETE, 1, 1)
    options = _recap_link_preview(drafting)
    assert options is not None and options.is_disabled
    options = _recap_link_preview(complete)
    assert options is not None and options.is_disabled


def test_slice_draft_recap_includes_faction_pool() -> None:
    game = Game(1, -1, GameMode.MILTY, GameStatus.DRAFTING, 1, 1)
    game.setup = GeneratedSetup(
        seed=2,
        factions=[Faction("The Xxcha Kingdom", "14")],
    )

    text = game_text(game)

    assert "Faction pool:" in text
    assert "The_Xxcha_Kingdom" in text


def test_choice_parser_uses_nonempty_lines() -> None:
    assert _choice_lines("/choice First\n\n Second \nThird") == [
        "First",
        "Second",
        "Third",
    ]


def test_undo_arguments_support_player_names_with_spaces() -> None:
    assert _undo_arguments("Offline Player faction") == (
        "Offline Player",
        PickKind.FACTION,
    )
    assert _undo_arguments("@alice faction") == ("@alice", PickKind.FACTION)
    assert _undo_arguments("Offline Player") == ("Offline Player", None)
    assert _undo_arguments("@alice") == ("@alice", None)


def test_generation_arguments_parse_seed_and_pool_overrides() -> None:
    assert _generation_arguments("816 factions=7 slices=5") == (816, 7, 5)
    assert _generation_arguments("slices=5 816 factions=7") == (816, 7, 5)
    with pytest.raises(ValueError, match="Usage: /generate"):
        _generation_arguments("816 817")


def test_roll_arguments_parse_dice_and_threshold() -> None:
    assert _roll_arguments("3d6") == (3, 6, None)
    assert _roll_arguments("4") == (4, 10, None)
    assert _roll_arguments("10D20 15") == (10, 20, 15)
    with pytest.raises(ValueError, match="Usage: /roll"):
        _roll_arguments("3x6")
    with pytest.raises(ValueError, match="Usage: /roll"):
        _roll_arguments("3d6 4 extra")


def test_advanced_roster_keyboard_exposes_manual_and_generation_controls() -> None:
    game = Game(1, -1, GameMode.MILTY, GameStatus.ROSTER, 1, 1)
    labels = [
        button.text
        for row in roster_keyboard(game, advanced=True).inline_keyboard
        for button in row
    ]
    assert "Manual player" in labels
    assert "Seed and pool sizes" in labels


@pytest.mark.asyncio
async def test_slice_publication_sends_each_image_with_summary_caption() -> None:
    game = Game(1, -1, GameMode.MILTY, GameStatus.DRAFTING, 1, 1)
    game.setup = GeneratedSetup(
        seed=7,
        slices=[
            Slice(1, ("19",), 5, 6),
            Slice(2, ("20",), 7, 8),
        ],
    )
    message = SimpleNamespace(answer_photo=AsyncMock())
    service = SimpleNamespace(
        render_slices=AsyncMock(
            return_value=[(1, None, b"png-1"), (2, None, b"png-2")]
        )
    )

    await _send_slices(message, game, service)

    assert message.answer_photo.await_count == 2
    captions = [call.kwargs["caption"] for call in message.answer_photo.await_args_list]
    assert captions == [
        "<b>Slice 1</b>\n5 resources / 6 influence",
        "<b>Slice 2</b>\n7 resources / 8 influence",
    ]
    filenames = [call.args[0].filename for call in message.answer_photo.await_args_list]
    assert filenames == ["slice-1.png", "slice-2.png"]


@pytest.mark.asyncio
async def test_alliance_slice_mapping_previews_use_assignment_captions() -> None:
    game = Game(1, -1, GameMode.MILTY, GameStatus.DRAFTING, 1, 1)
    game.alliance = AllianceState(
        seating=AllianceSeating.OPPOSITE,
        pairs=[AlliancePair(1, (1, 2))],
        turns=[{"pair_id": 1, "step": "slice_map"}],
        turn_index=0,
        draft_values={
            "1": {
                "seat_pair": "2-5",
                "slice1": "1",
                "slice2": "4",
            }
        },
    )
    message = SimpleNamespace(chat=SimpleNamespace(id=1), answer_photo=AsyncMock())
    service = SimpleNamespace(
        render_alliance_slice_mapping_options=AsyncMock(
            return_value=[("same", b"same"), ("swap", b"swap")]
        )
    )

    await _send_alliance_slice_mapping_previews(message, game, service)

    captions = [call.kwargs["caption"] for call in message.answer_photo.await_args_list]
    assert captions == [
        "Seat 2: Slice 1 / Seat 5: Slice 4",
        "Seat 2: Slice 4 / Seat 5: Slice 1",
    ]


@pytest.mark.asyncio
async def test_anonymous_board_is_sent_before_drafting_recap() -> None:
    game = Game(1, -1, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [Player(1, "Alice")]
    game.setup = GeneratedSetup(
        seed=7,
        board=BoardLayout(BoardGeometry.HEXAGON_6, 3),
        order=[1],
    )
    events: list[str] = []
    board_message = SimpleNamespace(
        chat=SimpleNamespace(id=1),
        message_id=9,
        delete=AsyncMock(),
        edit_reply_markup=AsyncMock(),
    )
    message = SimpleNamespace(
        chat=SimpleNamespace(id=1),
        answer_photo=AsyncMock(
            side_effect=lambda *_args, **_kwargs: (
                events.append("board") or board_message
            )
        ),
        answer=AsyncMock(side_effect=lambda *_args, **_kwargs: events.append("recap")),
    )
    service = SimpleNamespace(
        render_result=AsyncMock(return_value=b"anonymous-board"),
        repository=SimpleNamespace(
            get_draft=AsyncMock(
                return_value=DraftState((1,), (PickKind.FACTION, PickKind.SEAT))
            ),
            available_options=AsyncMock(return_value=[]),
        ),
    )

    await _send_game(message, game, service)

    assert events == ["board", "recap"]
    assert service.render_result.await_count == 1

    events.clear()
    await _send_game(message, game, service, publish_board=False)

    assert events == ["recap"]

    events.clear()
    await _send_game(message, game, service)
    assert events == ["board", "recap"]
    assert service.render_result.await_count == 2
    board_message.delete.assert_awaited_once()

    game.status = GameStatus.PAIRING
    game.alliance = AllianceState(stage="method")
    events.clear()
    await _send_game(message, game, service)

    assert events == ["recap"]


@pytest.mark.asyncio
async def test_changed_board_replaces_previous_board_message() -> None:
    game = Game(2, -2, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [Player(1, "Alice")]
    game.setup = GeneratedSetup(
        seed=8,
        board=BoardLayout(BoardGeometry.HEXAGON_6, 3),
        order=[1],
    )
    old_board = SimpleNamespace(
        chat=SimpleNamespace(id=2),
        message_id=10,
        delete=AsyncMock(),
        edit_reply_markup=AsyncMock(),
    )
    new_board = SimpleNamespace(
        chat=SimpleNamespace(id=2),
        message_id=11,
        delete=AsyncMock(),
        edit_reply_markup=AsyncMock(),
    )
    message = SimpleNamespace(
        chat=SimpleNamespace(id=2),
        answer_photo=AsyncMock(side_effect=[old_board, new_board, new_board]),
        answer=AsyncMock(),
    )
    service = SimpleNamespace(
        render_result=AsyncMock(
            side_effect=[b"first-board", b"second-board", b"second-board"]
        ),
        repository=SimpleNamespace(
            get_draft=AsyncMock(
                return_value=DraftState((1,), (PickKind.FACTION, PickKind.SEAT))
            ),
            available_options=AsyncMock(return_value=[]),
        ),
    )

    await _send_game(message, game, service)
    await _send_game(message, game, service)
    await _send_game(message, game, service)

    assert message.answer_photo.await_count == 3
    old_board.delete.assert_not_awaited()
    new_board.delete.assert_awaited_once()


@pytest.mark.asyncio
async def test_stale_control_cleanup_does_not_abort_workflow() -> None:
    message = SimpleNamespace(
        chat=SimpleNamespace(id=3),
        message_id=12,
        delete=AsyncMock(side_effect=TelegramBadRequest("delete", "message to delete not found")),
        edit_reply_markup=AsyncMock(
            side_effect=TelegramBadRequest("edit", "message to edit not found")
        ),
    )

    await _dismiss_control(message)

    message.delete.assert_awaited_once()
    message.edit_reply_markup.assert_awaited_once_with(reply_markup=None)


@pytest.mark.asyncio
async def test_board_upload_timeout_still_publishes_workflow_ui() -> None:
    game = Game(4, -4, GameMode.WHOLE_BOARD, GameStatus.DRAFTING, 1, 1)
    game.players = [Player(1, "Alice")]
    game.setup = GeneratedSetup(
        seed=9,
        board=BoardLayout(BoardGeometry.HEXAGON_6, 3),
        order=[1],
    )
    message = SimpleNamespace(
        chat=SimpleNamespace(id=4),
        answer_photo=AsyncMock(
            side_effect=TelegramNetworkError("sendPhoto", "Request timeout error")
        ),
        answer=AsyncMock(),
    )
    service = SimpleNamespace(
        render_result=AsyncMock(return_value=b"board"),
        repository=SimpleNamespace(
            get_draft=AsyncMock(
                return_value=DraftState((1,), (PickKind.FACTION, PickKind.SEAT))
            ),
            available_options=AsyncMock(return_value=[]),
        ),
    )

    await _send_game(message, game, service)

    message.answer.assert_awaited_once()


def test_board_upload_is_downscaled_and_encoded_as_jpeg() -> None:
    source = Image.new("RGBA", (2000, 2200), (10, 13, 20, 255))
    input_buffer = io.BytesIO()
    source.save(input_buffer, format="PNG")

    image, extension = _prepare_board_upload(input_buffer.getvalue())

    with Image.open(io.BytesIO(image)) as prepared:
        assert extension == "jpg"
        assert prepared.format == "JPEG"
        assert prepared.size == (1636, 1800)
