"""Text and keyboard construction for Telegram setup screens."""

from __future__ import annotations

import html

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from tibot.domain.models import AllianceSeating, Game, GameMode, GameStatus, PickKind, Player
from tibot.domain.rules import MAX_PLAYERS, alliance_player_count_is_eligible
from tibot.telegram.callbacks import SetupCallback
from tibot.telegram.formatting import faction_link


def mode_keyboard() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(
        text="Slices",
        callback_data=SetupCallback(game_id=0, revision=0, action="new", value="milty"),
    )
    builder.button(
        text="Whole board",
        callback_data=SetupCallback(game_id=0, revision=0, action="new", value="whole_board"),
    )
    builder.adjust(1)
    return builder.as_markup()


def _player_label(player: Player) -> str:
    if player.telegram_username:
        return f"@{html.escape(player.telegram_username.lstrip('@'))}"
    return html.escape(player.display_name).replace("@", "&#64;")


def game_text(game: Game, draft_player: Player | None = None) -> str:
    title = "Slices" if game.mode is GameMode.MILTY else "Whole board"
    lines = [f"<b>{title}</b>", f"Status: {game.status.value.replace('_', ' ').title()}", ""]
    lines.append(f"Players ({len(game.players)}/{MAX_PLAYERS}):")
    free_alliance = (
        game.alliance is not None
        and bool(game.alliance.pairs)
        and game.alliance.seating is AllianceSeating.FREE
    )
    for index, player in enumerate(game.players, start=1):
        marker = " (placeholder)" if player.is_placeholder else ""
        picks = _player_picks(player)
        if game.alliance is None or not game.alliance.pairs:
            lines.append(
                f"{index}. {player.display_name}{marker}"
                + (f" - {', '.join(picks)}" if picks else "")
            )
        elif free_alliance:
            lines.append(f"{index}. {player.display_name}{marker}")
            lines.extend(f"  - {pick}" for pick in picks)
        else:
            lines.append(f"{index}. {player.display_name}{marker}")
    if game.status is GameStatus.ROSTER:
        lines.extend(("", "Join with the button or use /addplayer NAME."))
    if game.alliance is not None and game.alliance.pairs:
        lines.extend(("", "Teams:"))
        names = {player.id: player.display_name for player in game.players}
        for pair in game.alliance.pairs:
            members = " & ".join(names[player_id] for player_id in pair.player_ids)
            label = html.escape(pair.name) if pair.name else html.escape(members)
            details = [] if free_alliance else _alliance_pair_details(game, pair.id)
            lines.append(f"- {label}: {members}" if pair.name else f"- {label}")
            lines.extend(f"  - {detail}" for detail in details)
    if draft_player is not None:
        picker = _player_label(draft_player)
        lines.extend(("", f"Current pick: <b>{picker}</b>"))
    elif (
        game.status is GameStatus.DRAFTING
        and game.alliance is not None
        and game.alliance.seating in {
            AllianceSeating.OPPOSITE,
            AllianceSeating.ADJACENT,
        }
        and not game.alliance.complete
    ):
        turn = game.alliance.turns[game.alliance.turn_index]
        pair = next(
            item for item in game.alliance.pairs if item.id == int(turn["pair_id"])
        )
        members = " &amp; ".join(
            _player_label(
                next(player for player in game.players if player.id == player_id)
            )
            for player_id in pair.player_ids
        )
        team = (
            f'"{html.escape(pair.name)}" ({members})'
            if pair.name
            else members
        )
        lines.extend(("", f"Current pick: <b>{team}</b>"))
    if game.setup is not None:
        lines.extend(("", seed_line(game.setup.seed)))
        names = {player.id: player.display_name for player in game.players}
        show_draft_order = not (
            game.alliance is not None and game.alliance.seating is None
        )
        if game.setup.order and show_draft_order:
            lines.extend(("", "Draft order:"))
            constrained = (
                game.alliance is not None
                and game.alliance.seating in {
                    AllianceSeating.OPPOSITE,
                    AllianceSeating.ADJACENT,
                }
            )
            if constrained and game.alliance is not None:
                pair_by_id = {pair.id: pair for pair in game.alliance.pairs}
                pair_order: list[int] = []
                for turn in game.alliance.turns:
                    pair_id = int(turn["pair_id"])
                    if pair_id not in pair_order:
                        pair_order.append(pair_id)
                lines.extend(
                    f"{index}. {pair_label(pair_by_id[pair_id], names)}"
                    for index, pair_id in enumerate(pair_order, start=1)
                )
            else:
                lines.extend(
                    f"{index}. {names[player_id]}"
                    for index, player_id in enumerate(game.setup.order, start=1)
                )
        if game.status is GameStatus.DRAFTING and game.setup.slices:
            lines.append("")
            lines.extend(
                f"Slice {item.id}: {', '.join(item.tiles)} "
                f"({item.resources} resources / {item.influence} influence)"
                for item in game.setup.slices
            )
        if game.status is GameStatus.DRAFTING and game.setup.factions:
            lines.extend(("", "Faction pool:"))
            lines.extend(f"- {faction_link(faction.name)}" for faction in game.setup.factions)
        constrained = (
            game.alliance is not None
            and game.alliance.seating
            in {AllianceSeating.OPPOSITE, AllianceSeating.ADJACENT}
        )
        if constrained:
            speaker_label = _constrained_speaker_label(game)
            if speaker_label is not None:
                lines.extend(("", f"Speaker: <b>{speaker_label}</b>"))
                if game.setup.speaker_seed is not None:
                    lines.append(seed_line(game.setup.speaker_seed, "Speaker seed"))
        elif game.setup.speaker_player_id is not None:
            lines.extend(("", f"Speaker: <b>{names[game.setup.speaker_player_id]}</b>"))
            if game.setup.speaker_seed is not None:
                lines.append(seed_line(game.setup.speaker_seed, "Speaker seed"))
        diagnostics: list[str] = []
        if game.setup.score is not None:
            diagnostics.append(f"Board score: {game.setup.score}")
        diagnostics.extend(f"Warning: {warning}" for warning in game.setup.warnings)
        if diagnostics:
            lines.extend(("", f"<tg-spoiler>{'\n'.join(diagnostics)}</tg-spoiler>"))
    return "\n".join(lines)


def _player_picks(player: Player) -> list[str]:
    return [
        value
        for value in (
            faction_link(player.faction) if player.faction else None,
            f"Slice {player.slice_id}" if player.slice_id else None,
            f"Seat {player.seat}" if player.seat else None,
        )
        if value
    ]


def _constrained_speaker_label(game: Game) -> str | None:
    if game.setup is None or game.alliance is None:
        return None
    speaker_seat = game.setup.speaker_seat
    if speaker_seat is None and game.setup.speaker_player_id is not None:
        legacy_speaker = next(
            (player for player in game.players if player.id == game.setup.speaker_player_id),
            None,
        )
        speaker_seat = legacy_speaker.seat if legacy_speaker is not None else None
    if speaker_seat is None:
        return None
    speaker = next((player for player in game.players if player.seat == speaker_seat), None)
    if speaker is None or speaker.faction is None:
        return None
    pair = next(
        (pair for pair in game.alliance.pairs if speaker.id in pair.player_ids),
        None,
    )
    if pair is None:
        return None
    if pair.name:
        team = html.escape(pair.name)
    else:
        members = " &amp; ".join(
            html.escape(player.display_name)
            for player in game.players
            if player.id in pair.player_ids
        )
        team = members
    return f"{html.escape(speaker.faction)} of {team} (Seat {speaker_seat})"


def pair_label(pair, names: dict[int | None, str]) -> str:  # type: ignore[no-untyped-def]
    members = " & ".join(names[player_id] for player_id in pair.player_ids)
    return html.escape(pair.name) if pair.name else html.escape(members)


def _alliance_pair_details(game: Game, pair_id: int) -> list[str]:
    if game.alliance is None:
        return []
    pair = next(item for item in game.alliance.pairs if item.id == pair_id)
    members = [
        next(player for player in game.players if player.id == player_id)
        for player_id in pair.player_ids
    ]
    if any(player.faction or player.slice_id or player.seat for player in members):
        return [
            ", ".join(
                value
                for value in (
                    faction_link(player.faction) if player.faction else None,
                    f"Slice {player.slice_id}" if player.slice_id else None,
                    f"Seat {player.seat}" if player.seat else None,
                )
                if value
            )
            for player in members
            if player.faction or player.slice_id or player.seat
        ]
    values = game.alliance.draft_values.get(str(pair_id), {})
    details: list[str] = []
    factions = [values[key] for key in ("faction1", "faction2") if key in values]
    if factions:
        details.append("Factions: " + ", ".join(faction_link(str(item)) for item in factions))
    slices = [values[key] for key in ("slice1", "slice2") if key in values]
    if slices:
        details.append("Slices: " + ", ".join(f"{item}" for item in slices))
    if "seat_pair" in values:
        details.append(
            "Seats: "
            + html.escape(str(values["seat_pair"]).replace("-", " & "))
        )
    else:
        seats = [values[key] for key in ("seat1", "seat2") if key in values]
        if seats:
            details.append(
                "Seats: "
                + html.escape(" & ".join(str(item) for item in seats))
            )
    return details


def seed_line(seed: int, label: str = "Seed") -> str:
    return f"<tg-spoiler>{label}: {seed}</tg-spoiler>"


def roster_keyboard(game: Game, advanced: bool = False) -> InlineKeyboardMarkup:
    rows = [
            [
                _button(game, "Join", "join"),
                _button(game, "Leave", "leave"),
            ],
            [_button(game, "Classic singles mode", "generate")],
        ]
    if alliance_player_count_is_eligible(len(game.players)):
        rows.append([_button(game, "Alliance mode", "alliance_begin")])
    if game.mode is GameMode.WHOLE_BOARD:
        rows.append([_button(game, "Board only (Twilight's Fall)", "board_only")])
    rows.append([_button(game, "Advanced commands", "advanced")])
    if advanced:
        rows.extend(
            [
                [_button(game, "Manual player", "help_add")],
                [_button(game, "Seed and pool sizes", "help_generate")],
            ]
        )
    rows.append([_button(game, "Cancel", "cancel")])
    rows.append([_button(game, "Start new setup", "new_setup")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def alliance_pairing_keyboard(game: Game) -> InlineKeyboardMarkup:
    alliance = game.alliance
    if alliance is None or alliance.stage == "method":
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [_button(game, "Random pairs", "alliance_method", "random")],
                [_button(game, "Manual pairs", "alliance_method", "manual")],
            ]
        )
    if alliance.stage == "pairing":
        paired = {player_id for pair in alliance.pairs for player_id in pair.player_ids}
        rows = []
        for player in game.players:
            if player.id not in paired and player.id != alliance.pending_player_id:
                rows.append(
                    [_button(game, player.display_name, "alliance_member", str(player.id))]
                )
        if alliance.pending_player_id is not None:
            selected = next(
                player for player in game.players if player.id == alliance.pending_player_id
            )
            rows.insert(0, [_button(game, f"First player: {selected.display_name}", "noop")])
        return InlineKeyboardMarkup(inline_keyboard=rows)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(game, "Free seating", "alliance_seating", AllianceSeating.FREE.value)],
            [_button(game, "Opposite seating", "alliance_seating", AllianceSeating.OPPOSITE.value)],
            [_button(game, "Adjacent seating", "alliance_seating", AllianceSeating.ADJACENT.value)],
        ]
    )


def alliance_draft_keyboard(
    game: Game, options_by_step: dict[str, list[str]]
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for step, options in options_by_step.items():
        for value in options:
            label = value
            if step in {"faction_map", "slice_map"}:
                label = _alliance_mapping_label(game, step, value)
            elif step == "seat_pair":
                label = f"Seats {value.replace('-', ' and ')}"
            elif step in {"seat1", "seat2"}:
                label = f"Seat {value}"
            elif step.startswith("slice"):
                label = f"Slice {value}"
            builder.button(
                text=label,
                callback_data=_callback(game, "alliance_pick", f"{step}|{value}"),
            )
    builder.button(text="Start new setup", callback_data=_callback(game, "new_setup", "_"))
    builder.adjust(1)
    return builder.as_markup()


def _alliance_mapping_label(game: Game, step: str, value: str) -> str:
    if game.alliance is None or not game.alliance.turns:
        return value
    turn = game.alliance.turns[game.alliance.turn_index]
    pair_id = str(turn["pair_id"])
    values = game.alliance.draft_values.get(pair_id, {})
    if "seat_pair" in values:
        seats = [int(item) for item in str(values["seat_pair"]).split("-")]
    else:
        seats = [int(str(values[key])) for key in ("seat1", "seat2")]
    if step == "faction_map":
        assignments = [str(values["faction1"]), str(values["faction2"])]
    else:
        assignments = [
            f"Slice {values['slice1']}",
            f"Slice {values['slice2']}",
        ]
    if value == "swap":
        assignments.reverse()
    return " / ".join(
        f"Seat {seat}: {assignment}"
        for seat, assignment in zip(seats, assignments, strict=True)
    )


def draft_keyboard(
    game: Game,
    player: Player,
    options: dict[PickKind, list[str]],
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if player.faction is None:
        for value in options[PickKind.FACTION]:
            builder.button(text=value, callback_data=_callback(game, "faction", value))
    if player.slice_id is None:
        for value in options[PickKind.SLICE]:
            builder.button(text=f"Slice {value}", callback_data=_callback(game, "slice", value))
    if player.seat is None:
        for value in options[PickKind.SEAT]:
            label = f"Seat {value}"
            if game.mode is GameMode.MILTY and value == "1":
                label += " (Speaker)"
            builder.button(text=label, callback_data=_callback(game, "seat", value))
    builder.button(text="Start new setup", callback_data=_callback(game, "new_setup", "_"))
    builder.adjust(1)
    return builder.as_markup()


def draft_confirmation_keyboard(game: Game) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_button(game, "Start", "start")],
            [_button(game, "Undo last choice", "undo_last")],
            [_button(game, "Start new setup", "new_setup")],
        ]
    )


def complete_keyboard(game: Game) -> InlineKeyboardMarkup | None:
    if game.mode is not GameMode.WHOLE_BOARD:
        return None
    return InlineKeyboardMarkup(inline_keyboard=[[_button(game, "Reroll", "reroll")]])


def _button(game: Game, text: str, action: str, value: str = "_") -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=_callback(game, action, value))


def _callback(game: Game, action: str, value: str) -> str:
    return SetupCallback(
        game_id=game.id,
        revision=game.revision,
        action=action,
        value=value,
    ).pack()
