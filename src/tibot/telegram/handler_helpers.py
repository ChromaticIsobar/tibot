"""Telegram workflow helpers shared by command and callback handlers."""

from __future__ import annotations

import hashlib
import html
import io
import logging
import re
from contextlib import suppress

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BufferedInputFile, CallbackQuery, LinkPreviewOptions, Message
from PIL import Image

from tibot.application.service import GameService
from tibot.domain.models import AllianceSeating, Game, GameMode, GameStatus, PickKind, Player
from tibot.infrastructure.database import ConflictError
from tibot.telegram.callbacks import SetupCallback
from tibot.telegram.formatting import faction_link
from tibot.telegram.views import (
    _alliance_mapping_label,
    alliance_draft_keyboard,
    alliance_pairing_keyboard,
    complete_keyboard,
    draft_confirmation_keyboard,
    draft_keyboard,
    game_text,
    mode_keyboard,
    roster_keyboard,
)

# Telegram commands do not carry the message containing the current controls.
# Keep the latest control message per chat so command-driven transitions can
# remove it before posting their next recap. This is intentionally UI-only;
# authoritative game state remains in SQLite.
_CONTROL_MESSAGES: dict[int, Message] = {}
_SLICE_MAPPING_PREVIEWS: dict[int, list[Message]] = {}
_BOARD_MESSAGES: dict[int, tuple[Message, bytes]] = {}
_LOGGER = logging.getLogger(__name__)
_BOARD_MAX_EDGE = 1800
_BOARD_JPEG_QUALITY = 88

def _setup_choice_log(
    action: str,
    value: str,
    game: Game,
    actor_name: str,
    previous_pair_count: int,
) -> str | None:
    actor = f"<b>{html.escape(actor_name)}</b>"
    if action == "new":
        mode = "slices" if value == GameMode.MILTY.value else "whole board"
        return f"{actor} chose {mode} setup mode."
    if action == "join":
        return f"{actor} joined the setup."
    if action == "leave":
        return f"{actor} left the setup."
    if action == "generate" and game.status is GameStatus.DRAFTING:
        return f"{actor} chose classic singles mode."
    if action == "alliance_begin":
        return f"{actor} chose Alliance mode."
    if action == "alliance_method":
        method = "random pairing" if value == "random" else "manual pairing"
        return f"{actor} chose {method}."
    if action == "alliance_seating":
        seating = {
            AllianceSeating.FREE.value: "free seating",
            AllianceSeating.OPPOSITE.value: "opposite seating",
            AllianceSeating.ADJACENT.value: "adjacent seating",
        }.get(value, value)
        return f"{actor} chose {html.escape(seating)}."
    if action == "alliance_member" and game.alliance is not None:
        if len(game.alliance.pairs) <= previous_pair_count:
            return None
        pair = game.alliance.pairs[-1]
        names = {player.id: html.escape(player.display_name) for player in game.players}
        members = " & ".join(names[player_id] for player_id in pair.player_ids)
        return f"{actor} paired {members}."
    return None


async def _apply_setup_action(
    query: CallbackQuery,
    data: SetupCallback,
    game: Game,
    service: GameService,
    *,
    allow_unjoined: bool = False,
) -> Game:
    user = query.from_user
    if data.action == "join":
        return await service.join(game, user.id, user.full_name, user.username)
    if data.action == "leave":
        return await service.leave(game, user.id)
    if data.action == "alliance_begin":
        return await service.begin_alliance(game)
    if data.action == "alliance_method":
        return await service.choose_alliance_method(game, data.value)
    if data.action == "alliance_member":
        return await service.choose_alliance_member(game, int(data.value))
    if data.action == "alliance_seating":
        return await service.choose_alliance_seating(game, AllianceSeating(data.value))
    if data.action == "alliance_pick":
        try:
            step, value = data.value.split("|", 1)
        except ValueError as exc:
            raise ValueError("Invalid alliance choice") from exc
        return await service.alliance_pick(
            game, step, value, user.id, allow_unjoined=allow_unjoined
        )
    if data.action in {kind.value for kind in PickKind}:
        return await service.pick(
            game,
            PickKind(data.action),
            data.value,
            user.id,
            user.username,
            allow_unjoined=allow_unjoined,
        )
    if not allow_unjoined and not _joined(game, user.id):
        raise ValueError("Join the setup before controlling it")
    if data.action == "generate":
        return await service.generate(game)
    if data.action == "board_only":
        return await service.generate_board_only(game)
    if data.action == "reroll":
        return await service.reroll(game)
    if data.action == "start":
        return await service.confirm_start(game, user.id, allow_unjoined=allow_unjoined)
    if data.action == "undo_last":
        updated, _, _ = await service.undo_last_choice(
            game, user.id, allow_unjoined=allow_unjoined
        )
        return updated
    if data.action == "cancel":
        await service.repository.cancel(game)
        game.status = GameStatus.CANCELLED
        return game
    raise ValueError("Unknown setup action")


async def _send_game(
    message: Message,
    game: Game,
    service: GameService,
    *,
    publish_board: bool = True,
) -> None:
    pairing_incomplete = (
        game.status is GameStatus.PAIRING
        and game.alliance is not None
        and game.alliance.stage in {"method", "pairing"}
    )
    if publish_board and not pairing_incomplete:
        await _try_send_board(message, game, service)
    draft_player, markup = await _screen(game, service)
    control = await message.answer(
        game_text(game, draft_player),
        parse_mode="HTML",
        reply_markup=markup,
        link_preview_options=_recap_link_preview(game),
    )
    _remember_control(message.chat.id, control)


async def _edit_game(
    query: CallbackQuery,
    game: Game,
    service: GameService,
    *,
    publish_board: bool = False,
    advanced: bool = False,
) -> None:
    if not isinstance(query.message, Message):
        return
    draft_player, markup = await _screen(game, service, advanced=advanced)
    if publish_board:
        await _try_send_board(query.message, game, service)
    control = await query.message.answer(
        game_text(game, draft_player),
        parse_mode="HTML",
        reply_markup=markup,
        link_preview_options=_recap_link_preview(game),
    )
    _remember_control(query.message.chat.id, control)


def _recap_link_preview(game: Game) -> LinkPreviewOptions | None:
    # Recaps contain faction wiki links, but are control surfaces rather than
    # link-preview messages. Keep the links clickable without expanding them.
    return LinkPreviewOptions(is_disabled=True)


async def _screen(  # type: ignore[no-untyped-def]
    game: Game, service: GameService, *, advanced: bool = False
):
    if game.status is GameStatus.ROSTER:
        return None, roster_keyboard(game, advanced)
    if game.status is GameStatus.PAIRING:
        return None, alliance_pairing_keyboard(game)
    if game.status is GameStatus.DRAFTING:
        if game.alliance is not None and game.alliance.seating in {
            AllianceSeating.OPPOSITE,
            AllianceSeating.ADJACENT,
        }:
            if game.alliance.complete:
                return None, draft_confirmation_keyboard(game)
            alliance_choices = await service.alliance_options(game)
            return None, alliance_draft_keyboard(
                game, alliance_choices
            )
        draft = await service.repository.get_draft(game.id)
        if draft.complete:
            return None, draft_confirmation_keyboard(game)
        player = next(item for item in game.players if item.id == draft.current_player_id)
        options = {
            kind: await service.repository.available_options(game.id, kind) for kind in PickKind
        }
        return player, draft_keyboard(game, player, options)
    return None, complete_keyboard(game)


async def _send_board(message: Message, game: Game, service: GameService) -> None:
    image = await service.render_result(game)
    if image:
        assert game.setup is not None
        image, extension = _prepare_board_upload(image)
        digest = hashlib.sha256(image).digest()
        previous = _BOARD_MESSAGES.get(message.chat.id)
        if previous is not None and previous[1] == digest:
            with suppress(TelegramAPIError):
                await previous[0].delete()
                # Photo cleanup is cosmetic; never fail a persisted draft action
                # because Telegram rejected deletion of an older image.
        board_message = await message.answer_photo(
            BufferedInputFile(image, filename=f"tibot-{game.setup.seed}.{extension}")
        )
        _BOARD_MESSAGES[message.chat.id] = (board_message, digest)


def _prepare_board_upload(image: bytes) -> tuple[bytes, str]:
    """Reduce board media for Telegram without changing domain render output."""
    try:
        with Image.open(io.BytesIO(image)) as source:
            source.load()
            working: Image.Image = source.copy()
            width, height = working.size
            if max(width, height) > _BOARD_MAX_EDGE:
                scale = _BOARD_MAX_EDGE / max(width, height)
                working = working.resize(
                    (round(width * scale), round(height * scale)),
                    Image.Resampling.LANCZOS,
                )
            if "A" in working.getbands():
                rgba = working.convert("RGBA")
                rgb = Image.new("RGB", rgba.size, (10, 13, 20))
                rgb.paste(rgba, mask=rgba.getchannel("A"))
            else:
                rgb = working.convert("RGB")
            output = io.BytesIO()
            rgb.save(
                output,
                format="JPEG",
                quality=_BOARD_JPEG_QUALITY,
                optimize=True,
                progressive=True,
            )
            return output.getvalue(), "jpg"
    except (OSError, ValueError):
        # Keep test doubles and unexpected renderer output publishable.
        return image, "png"


async def _try_send_board(message: Message, game: Game, service: GameService) -> None:
    """Publish optional board media without blocking the workflow recap."""
    try:
        await _send_board(message, game, service)
    except TelegramAPIError:
        _LOGGER.warning(
            "Could not publish board image for chat %s; continuing with workflow UI",
            message.chat.id,
            exc_info=True,
        )


async def _send_slices(message: Message, game: Game, service: GameService) -> None:
    assert game.setup is not None
    slices = {item.id: item for item in game.setup.slices}
    for slice_id, shape, image in await service.render_slices(game):
        item = slices[slice_id]
        shape_label = f" ({shape})" if shape else ""
        filename_shape = f"-{shape}" if shape else ""
        await message.answer_photo(
            BufferedInputFile(image, filename=f"slice-{slice_id}{filename_shape}.png"),
            caption=(
                f"<b>Slice {slice_id}{shape_label}</b>\n"
                f"{item.resources} resources / {item.influence} influence"
            ),
            parse_mode="HTML",
        )


async def _send_alliance_slice_mapping_previews(
    message: Message, game: Game, service: GameService
) -> None:
    rendered = await service.render_alliance_slice_mapping_options(game)
    previews: list[Message] = []
    for choice, image in rendered:
        preview = await message.answer_photo(
            BufferedInputFile(image, filename=f"slice-assignment-{choice}.png"),
            caption=_alliance_mapping_label(game, "slice_map", choice),
        )
        if isinstance(preview, Message):
            previews.append(preview)
    if previews:
        _SLICE_MAPPING_PREVIEWS[message.chat.id] = previews


async def _send_pick_log(
    message: Message,
    game: Game,
    player_id: int,
    kind: PickKind,
    value: str,
    actor_id: int,
    actor_name: str,
) -> None:
    player = next(item for item in game.players if item.id == player_id)
    await message.answer(
        _pick_log_text(player, kind, value, actor_id, actor_name),
        parse_mode="HTML",
    )


async def _send_alliance_pick_log(
    message: Message,
    game: Game,
    pair_id: int,
    step: str,
    value: str,
    actor_name: str,
    actor_id: int,
) -> None:
    text = _alliance_pick_log_text(
        game,
        pair_id,
        step,
        value,
        actor_name,
        actor_id,
    )
    if step in {"faction_map", "slice_map"}:
        # Mapping logs keep faction links clickable without opening a preview.
        await message.answer(
            text,
            parse_mode="HTML",
            link_preview_options=_recap_link_preview(game),
        )
    else:
        await message.answer(text, parse_mode="HTML")


def _alliance_pick_log_text(
    game: Game,
    pair_id: int,
    step: str,
    value: str,
    actor_name: str,
    actor_id: int | None,
) -> str:
    if game.alliance is None:
        return ""
    pair = next(item for item in game.alliance.pairs if item.id == pair_id)
    members = [
        next(player for player in game.players if player.id == item)
        for item in pair.player_ids
    ]
    actor = html.escape(actor_name)
    team_members = " and ".join(html.escape(player.display_name) for player in members)
    choice = value.replace("-", " and ")
    action = {
        "seat_pair": "opposite seats",
        "seat1": "adjacent seating",
        "seat2": "adjacent seating",
        "faction1": "faction",
        "faction2": "faction",
        "slice1": "slice",
        "slice2": "slice",
        "faction_map": "faction-to-seat assignment",
        "slice_map": "slice-to-seat assignment",
    }.get(step, step)
    if step in {"faction1", "faction2"}:
        rendered_choice = faction_link(value)
    elif step in {"faction_map", "slice_map"}:
        rendered_choice = _alliance_mapping_log_text(game, pair_id, step, value)
    else:
        rendered_choice = html.escape(choice)
    member_of_team = any(member.telegram_user_id == actor_id for member in members)
    if pair.name:
        team = html.escape(pair.name)
        if member_of_team:
            return (
                f"<b>{actor}</b> of \"{team}\" chose {action}: "
                f"<b>{rendered_choice}</b>."
            )
        return (
            f"<b>{actor}</b> chose {action} for \"{team}\": "
            f"<b>{rendered_choice}</b>."
        )
    if member_of_team:
        return (
            f"<b>{actor}</b> chose {action} for their team: "
            f"<b>{rendered_choice}</b>."
        )
    return (
        f"<b>{actor}</b> chose {action} for {team_members}'s team: "
        f"<b>{rendered_choice}</b>."
    )


def _alliance_mapping_log_text(
    game: Game, pair_id: int, step: str, value: str
) -> str:
    if game.alliance is None:
        return html.escape(value)
    values = game.alliance.draft_values.get(str(pair_id), {})
    if "seat_pair" in values:
        seats = [int(item) for item in str(values["seat_pair"]).split("-")]
    elif "seat1" in values and "seat2" in values:
        seats = [int(str(values["seat1"])), int(str(values["seat2"]))]
    else:
        return html.escape(value)
    if step == "faction_map":
        assignments = [
            faction_link(str(values["faction1"])),
            faction_link(str(values["faction2"])),
        ]
    else:
        assignments = [
            f"Slice {html.escape(str(values['slice1']))}",
            f"Slice {html.escape(str(values['slice2']))}",
        ]
    if value == "swap":
        assignments.reverse()
    return " / ".join(
        f"Seat {seat}: {assignment}"
        for seat, assignment in zip(seats, assignments, strict=True)
    )


def _pick_log_text(
    player: Player,
    kind: PickKind,
    value: str,
    actor_id: int,
    actor_name: str,
) -> str:
    choice = f"Slice {value}" if kind is PickKind.SLICE else value
    player_name = html.escape(player.display_name)
    escaped_choice = (
        faction_link(value) if kind is PickKind.FACTION else html.escape(choice)
    )
    if player.telegram_user_id == actor_id:
        return f"<b>{player_name}</b> chose {kind.value}: <b>{escaped_choice}</b>."
    return (
        f"<b>{player_name}</b> had their {kind.value} picked by "
        f"<b>{html.escape(actor_name)}</b>: <b>{escaped_choice}</b>."
    )


def _pick_changes_board(game: Game, player_id: int) -> bool:
    player = next(item for item in game.players if item.id == player_id)
    return player.seat is not None


async def _run_message(  # type: ignore[no-untyped-def]
    message: Message,
    operation,
    service: GameService,
    *,
    publish_slices: bool = False,
) -> None:
    try:
        await _dismiss_last_control(message.chat.id)
        game = await operation
        if publish_slices:
            await _send_slices(message, game, service)
        await _send_game(message, game, service)
    except (ValueError, ConflictError) as exc:
        await message.answer(html.escape(str(exc)))
        current = await service.repository.get_active(message.chat.id)
        if current is not None:
            await _send_game(message, current, service)


def _joined(game: Game, user_id: int) -> bool:
    return any(player.telegram_user_id == user_id for player in game.players)


async def _chat_admin(bot: Bot | None, chat_id: int, user_id: int) -> bool:
    if bot is None:
        return False
    try:
        member = await bot.get_chat_member(chat_id, user_id)
    except TelegramAPIError:
        return False
    return member.status in {"administrator", "creator"}


async def _can_control(game: Game, bot: Bot | None, chat_id: int, user_id: int) -> bool:
    return _joined(game, user_id) or await _chat_admin(bot, chat_id, user_id)


def _message_user(message: Message):  # type: ignore[no-untyped-def]
    if message.from_user is None:
        raise ValueError("This command requires a Telegram user")
    return message.from_user


async def _controlled_roster(message: Message, service: GameService) -> Game | None:
    game = await service.repository.get_active(message.chat.id)
    if game is None or game.status is not GameStatus.ROSTER:
        await message.answer("Start or resume a roster first with /setup.")
        return None
    user = _message_user(message)
    if not await _can_control(game, message.bot, message.chat.id, user.id):
        await message.answer("Join the setup or use a chat-admin account to control it.")
        return None
    return game


def _generation_arguments(arguments: str | None) -> tuple[int | None, int | None, int | None]:
    seed = factions = slices = None
    for argument in (arguments or "").split():
        if argument.startswith("factions="):
            factions = int(argument.removeprefix("factions="))
        elif argument.startswith("slices="):
            slices = int(argument.removeprefix("slices="))
        elif seed is None:
            seed = int(argument)
        else:
            raise ValueError("Usage: /generate [SEED] [factions=N] [slices=N]")
    return seed, factions, slices


def _roll_arguments(arguments: str | None) -> tuple[int, int, int | None]:
    parts = (arguments or "").split()
    if len(parts) not in {1, 2}:
        raise ValueError("Usage: /roll N[dM] [TH]")
    match = re.fullmatch(r"(\d+)(?:[dD](\d+))?", parts[0])
    if match is None:
        raise ValueError("Usage: /roll N[dM] [TH]")
    threshold = int(parts[1]) if len(parts) == 2 else None
    return int(match.group(1)), int(match.group(2) or 10), threshold


def _choice_lines(text: str | None) -> list[str]:
    if not text:
        return []
    first, *remaining = text.splitlines()
    first_choice = first.partition(" ")[2].strip()
    return [choice.strip() for choice in (first_choice, *remaining) if choice.strip()]


def _undo_arguments(arguments: str | None) -> tuple[str, PickKind | None]:
    if not arguments or not arguments.strip():
        raise ValueError("Usage: /undo [PLAYER NAME] [faction|slice|seat]")
    parts = arguments.rsplit(maxsplit=1)
    if len(parts) == 2:
        try:
            return parts[0].strip(), PickKind(parts[1].casefold())
        except ValueError:
            pass
    return arguments.strip(), None


async def _replace_with_mode_picker(message: Message) -> None:
    await _dismiss_control(message)
    control = await message.answer("Choose a new setup mode:", reply_markup=mode_keyboard())
    _remember_control(message.chat.id, control)


def _remember_control(chat_id: int, message: Message | None) -> None:
    if isinstance(message, Message):
        _CONTROL_MESSAGES[chat_id] = message


def _forget_control(message: Message) -> None:
    current = _CONTROL_MESSAGES.get(message.chat.id)
    if current is not None and current.message_id == message.message_id:
        _CONTROL_MESSAGES.pop(message.chat.id, None)


async def _dismiss_last_control(chat_id: int) -> None:
    message = _CONTROL_MESSAGES.pop(chat_id, None)
    if message is not None:
        await _dismiss_control(message)


async def _dismiss_slice_mapping_previews(chat_id: int) -> None:
    previews = _SLICE_MAPPING_PREVIEWS.pop(chat_id, [])
    for preview in previews:
        await _dismiss_control(preview)


async def _dismiss_control(message: Message) -> None:
    _forget_control(message)
    try:
        await message.delete()
    except TelegramAPIError:
        # A control can be deleted by Telegram or another workflow update
        # before this cleanup runs. Neither cleanup attempt is authoritative.
        with suppress(TelegramAPIError):
            await message.edit_reply_markup(reply_markup=None)


