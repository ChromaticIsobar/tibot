"""Telegram commands and inline-button handlers."""

from __future__ import annotations

import html
import logging
import shlex

from aiogram import Router
from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message

from tibot import __version__
from tibot.application.service import GameService
from tibot.domain.models import Game, GameMode, GameStatus, PickKind
from tibot.infrastructure.database import ConflictError
from tibot.telegram.callbacks import SetupCallback
from tibot.telegram.handler_helpers import (
    _alliance_pick_log_text,  # noqa: F401
    _apply_setup_action,
    _can_control,
    _chat_admin,
    _choice_lines,
    _controlled_roster,
    _dismiss_control,
    _dismiss_last_control,
    _dismiss_slice_mapping_previews,
    _edit_game,
    _generation_arguments,
    _joined,
    _message_user,
    _pick_changes_board,
    _pick_log_text,  # noqa: F401
    _recap_link_preview,  # noqa: F401
    _replace_with_mode_picker,
    _roll_arguments,
    _run_message,
    _send_alliance_pick_log,
    _send_alliance_slice_mapping_previews,
    _send_game,
    _send_pick_log,
    _send_slices,
    _setup_choice_log,
    _undo_arguments,
)
from tibot.telegram.views import mode_keyboard, seed_line

logger = logging.getLogger(__name__)

HELP_TEXT = (
    "<b>TIBot</b> prepares 3-6 player Twilight Imperium games.\n\n"
    "/setup - create or resume a setup\n"
    "/addplayer NAME - add a handle or placeholder\n"
    "/alliancename TEAM | USER TEAM | USER_A USER_B TEAM - name an assigned team\n"
    "/removeplayer NAME - remove a roster player\n"
    "/undo - undo the latest draft choice\n"
    "/undo PLAYER NAME - rewind that player's latest choice\n"
    "/undo PLAYER NAME CHOICE - rewind a specific faction, slice, or seat pick\n"
    "/generate [SEED] [factions=N] [slices=N] - generate with overrides\n"
    "/board [SEED] - generate only a whole board\n"
    "/claim NAME - claim a placeholder\n"
    "/randomplayer - choose a random player from the active or last completed roster\n"
    "/choice - choose from non-empty lines\n"
    "/die N - roll a number from 1 through N\n"
    "/roll N[dM] [TH] - roll N dice (d10 by default) and count results >= TH\n"
    "/version - show the current bot version\n"
    "/result - show the active setup"
)


def version_text() -> str:
    return f"TIBot version: {__version__}"



def create_router(service: GameService) -> Router:
    router = Router(name="tibot")

    @router.message(Command("start", "help"))
    async def help_command(message: Message) -> None:
        await message.answer(HELP_TEXT, parse_mode="HTML")

    @router.message(Command("version"))
    async def version_command(message: Message) -> None:
        await message.answer(version_text())

    @router.message(Command("setup"))
    async def setup_command(message: Message, command: CommandObject) -> None:
        if message.chat.type == "private":
            await message.answer("Add me to a group chat to prepare a game.")
            return
        await _dismiss_last_control(message.chat.id)
        game = await service.repository.get_active(message.chat.id)
        if command.args and command.args.strip().casefold() == "new":
            if game is not None and not await _can_control(
                game, message.bot, message.chat.id, _message_user(message).id
            ):
                await message.answer(
                    "Join the active setup or use a chat-admin account before replacing it."
                )
                return
            await message.answer("Choose a new setup mode:", reply_markup=mode_keyboard())
            return
        if game is None:
            await message.answer("Choose a setup mode:", reply_markup=mode_keyboard())
        else:
            await _send_game(message, game, service)

    @router.message(Command("addplayer"))
    async def add_player_command(message: Message, command: CommandObject) -> None:
        game = await service.repository.get_active(message.chat.id)
        if game is None:
            await message.answer("Start a setup first with /setup.")
            return
        user = _message_user(message)
        if not await _can_control(game, message.bot, message.chat.id, user.id):
            await message.answer(
                "Join the setup or use a chat-admin account to add players."
            )
            return
        name = (command.args or "").strip()
        if not name:
            await message.answer("Usage: /addplayer NAME or /addplayer @handle")
            return
        await _run_message(message, service.add_placeholder(game, name), service)

    @router.message(Command("removeplayer"))
    async def remove_player_command(message: Message, command: CommandObject) -> None:
        game = await _controlled_roster(message, service)
        if game is None:
            return
        name = (command.args or "").strip()
        if not name:
            await message.answer("Usage: /removeplayer NAME")
            return
        user = _message_user(message)
        is_admin = await _chat_admin(message.bot, message.chat.id, user.id)
        await _run_message(
            message,
            service.remove_player(
                game, name, user.id, allow_unjoined=is_admin
            ),
            service,
        )

    @router.message(Command("claim"))
    async def claim_command(message: Message, command: CommandObject) -> None:
        game = await service.repository.get_active(message.chat.id)
        if game is None:
            await message.answer("There is no active setup.")
            return
        name = (command.args or "").strip()
        if not name:
            await message.answer("Usage: /claim NAME")
            return
        user = _message_user(message)
        try:
            await service.repository.claim(
                game.id, name, user.id, user.username
            )
            await message.answer(f"Claimed {html.escape(name)}.")
        except ValueError as exc:
            await message.answer(html.escape(str(exc)))

    @router.message(Command("alliancename"))
    async def alliance_name_command(message: Message, command: CommandObject) -> None:
        game = await service.repository.get_active(message.chat.id)
        if game is None:
            await message.answer("There is no active setup.")
            return
        await _dismiss_last_control(message.chat.id)
        try:
            args = shlex.split(command.args or "")
            if len(args) == 1:
                actor = message.from_user
                if actor is None:
                    raise ValueError("A Telegram user is required for this command")
                sender = (
                    f"@{actor.username}"
                    if actor.username
                    else actor.full_name
                )
                updated = await service.name_alliance_for_member(game, sender, args[0])
            elif len(args) == 2:
                updated = await service.name_alliance_for_member(game, args[0], args[1])
            elif len(args) >= 3:
                updated = await service.name_alliance(
                    game, args[0], args[1], " ".join(args[2:])
                )
            else:
                raise ValueError(
                    "Usage: /alliancename TEAM | /alliancename USER TEAM | "
                    "/alliancename USER_A USER_B TEAM"
                )
            await _send_game(message, updated, service, publish_board=False)
        except ValueError as exc:
            await message.answer(html.escape(str(exc)))
            current = await service.repository.get_active(message.chat.id)
            if current is not None:
                await _send_game(message, current, service, publish_board=False)

    @router.message(Command("generate"))
    async def generate_command(message: Message, command: CommandObject) -> None:
        game = await _controlled_roster(message, service)
        if game is None:
            return
        try:
            seed, factions, slices = _generation_arguments(command.args)
            await _run_message(
                message,
                service.generate(game, seed, factions, slices),
                service,
                publish_slices=True,
            )
        except ValueError as exc:
            await message.answer(html.escape(str(exc)))

    @router.message(Command("board"))
    async def board_command(message: Message, command: CommandObject) -> None:
        game = await _controlled_roster(message, service)
        if game is None:
            return
        try:
            seed = int(command.args) if command.args else None
            await _run_message(
                message,
                service.generate_board_only(game, seed),
                service,
            )
        except ValueError as exc:
            await message.answer(html.escape(str(exc)))

    @router.message(Command("undo"))
    async def undo_command(message: Message, command: CommandObject) -> None:
        game = await service.repository.get_active(message.chat.id)
        if game is None or game.status is not GameStatus.DRAFTING:
            await message.answer("There is no active draft to rewind.")
            return
        user = _message_user(message)
        is_admin = await _chat_admin(message.bot, message.chat.id, user.id)
        if not _joined(game, user.id) and not is_admin:
            await message.answer(
                "Join the setup or use a chat-admin account before controlling it."
            )
            return
        try:
            if command.args and command.args.strip():
                player_name, kind = _undo_arguments(command.args)
                if kind is None:
                    game, rewound, kind = await service.undo_player_choice(
                        game, player_name, user.id, allow_unjoined=is_admin
                    )
                else:
                    game, rewound = await service.undo_choice(
                        game, player_name, kind, user.id, allow_unjoined=is_admin
                    )
            else:
                game, player_name, kind = await service.undo_last_choice(
                    game, user.id, allow_unjoined=is_admin
                )
                rewound = 1
            suffix = "" if rewound == 1 else f" and {rewound - 1} later pick(s)"
            await message.answer(
                f"<b>{html.escape(user.full_name)}</b> rewound "
                f"<b>{html.escape(player_name)}</b>'s {kind.value} choice{suffix}.",
                parse_mode="HTML",
            )
            await _send_game(message, game, service)
        except (ValueError, ConflictError) as exc:
            await message.answer(str(exc))

    @router.message(Command("randomplayer"))
    async def random_player_command(message: Message) -> None:
        game = await service.repository.get_active(message.chat.id)
        if game is None:
            game = await service.repository.get_latest_completed(message.chat.id)
        if game is None or not game.players:
            await message.answer("This command needs an active or completed setup roster.")
            return
        player_ids = [player.id for player in game.players if player.id is not None]
        result = service.generator.random_order(player_ids)
        names = {player.id: player.display_name for player in game.players}
        await message.answer(
            f"Random player: <b>{html.escape(names[result.order[0]])}</b>\n\n"
            f"{seed_line(result.seed)}",
            parse_mode="HTML",
        )

    @router.message(Command("choice"))
    async def choice_command(message: Message) -> None:
        try:
            choice, seed = service.generator.random_choice(_choice_lines(message.text))
            await message.answer(
                f"Choice: <b>{html.escape(choice)}</b>\n\n{seed_line(seed)}",
                parse_mode="HTML",
            )
        except ValueError as exc:
            await message.answer(
                f"{html.escape(str(exc))}\n\n"
                "Put each option on its own line after /choice."
            )

    @router.message(Command("die"))
    async def die_command(message: Message, command: CommandObject) -> None:
        try:
            if not command.args or len(command.args.split()) != 1:
                raise ValueError("Usage: /die N")
            result, seed = service.generator.random_die(int(command.args))
            await message.answer(
                f"d{int(command.args)}: <b>{result}</b>\n\n{seed_line(seed)}",
                parse_mode="HTML",
            )
        except ValueError as exc:
            await message.answer(html.escape(str(exc)))

    @router.message(Command("roll"))
    async def roll_command(message: Message, command: CommandObject) -> None:
        try:
            count, sides, threshold = _roll_arguments(command.args)
            results, seed, threshold_count = service.generator.random_roll(
                count, sides, threshold
            )
            response = f"Roll {count}d{sides}: <b>{', '.join(map(str, results))}</b>"
            if threshold is not None and threshold_count is not None:
                response += f"\nHits: <b>{threshold_count}</b>"
            await message.answer(
                f"{response}\n\n{seed_line(seed)}",
                parse_mode="HTML",
            )
        except ValueError as exc:
            await message.answer(html.escape(str(exc)))

    @router.message(Command("result"))
    async def result_command(message: Message) -> None:
        game = await service.repository.get_latest(message.chat.id)
        if game is None:
            await message.answer("There is no setup in this chat yet.")
            return
        await _send_game(message, game, service)

    @router.callback_query(SetupCallback.filter())
    async def setup_callback(query: CallbackQuery, callback_data: SetupCallback) -> None:
        if query.message is None:
            return
        picked_player_id: int | None = None
        alliance_turn: dict[str, object] | None = None
        previous_pair_count = 0
        game: Game | None = None
        control_removed = False
        try:
            if callback_data.action == "new":
                await query.answer()
                if isinstance(query.message, Message):
                    await _dismiss_control(query.message)
                    control_removed = True
                game = await service.begin(
                    query.message.chat.id,
                    query.from_user.id,
                    query.from_user.full_name,
                    query.from_user.username,
                    GameMode(callback_data.value),
                )
            else:
                loaded_game = await service.repository.get_game(callback_data.game_id)
                if loaded_game is None or loaded_game.chat_id != query.message.chat.id:
                    raise ValueError("This setup no longer exists")
                game = loaded_game
                if game.alliance is not None:
                    previous_pair_count = len(game.alliance.pairs)
                if game.revision != callback_data.revision:
                    raise ConflictError("This screen is stale; use /setup to refresh")
                await _dismiss_slice_mapping_previews(query.message.chat.id)
                if callback_data.action == "new_setup":
                    is_admin = await _chat_admin(
                        query.bot, query.message.chat.id, query.from_user.id
                    )
                    if not _joined(game, query.from_user.id) and not is_admin:
                        raise ValueError(
                            "Join the setup or use a chat-admin account before replacing it"
                        )
                    await query.answer()
                    if isinstance(query.message, Message):
                        await _replace_with_mode_picker(query.message)
                    return
                if callback_data.action == "advanced":
                    await query.answer()
                    if isinstance(query.message, Message):
                        await _dismiss_control(query.message)
                        control_removed = True
                    await _edit_game(query, game, service, advanced=True)
                    return
                if callback_data.action == "help_add":
                    await query.answer(
                        "Send /addplayer NAME, /addplayer @handle, or /removeplayer NAME",
                        show_alert=True,
                    )
                    return
                if callback_data.action == "help_generate":
                    await query.answer(
                        "Send /generate [SEED] [factions=N] [slices=N], or /board [SEED]",
                        show_alert=True,
                    )
                    return
                if callback_data.action == "noop":
                    await query.answer()
                    return
                if callback_data.action in {kind.value for kind in PickKind}:
                    draft = await service.repository.get_draft(game.id)
                    picked_player_id = draft.current_player_id
                if (
                    callback_data.action == "alliance_pick"
                    and game.alliance is not None
                    and not game.alliance.complete
                ):
                    current_turn = game.alliance.turns[game.alliance.turn_index]
                    selected_step = callback_data.value.split("|", 1)[0]
                    alliance_turn = {
                        "pair_id": current_turn["pair_id"],
                        "step": selected_step,
                    }
                await query.answer()
                if isinstance(query.message, Message):
                    await _dismiss_control(query.message)
                    control_removed = True
                is_admin = await _chat_admin(
                    query.bot, query.message.chat.id, query.from_user.id
                )
                control_actions = {
                    "advanced",
                    "help_add",
                    "help_generate",
                    "join",
                    "leave",
                    "noop",
                }
                if (
                    callback_data.action not in control_actions
                    and not _joined(game, query.from_user.id)
                    and not is_admin
                ):
                    raise ValueError(
                        "Join the setup or use a chat-admin account before controlling it"
                    )
                game = await _apply_setup_action(
                    query,
                    callback_data,
                    game,
                    service,
                    allow_unjoined=is_admin,
                )
            alliance_pairing_complete = (
                callback_data.action in {"alliance_method", "alliance_member"}
                and game.alliance is not None
                and game.alliance.stage == "seating"
            )
            publish_board = callback_data.action in {
                "generate", "board_only", "reroll"
            } or alliance_pairing_complete
            if callback_data.action == "undo_last" and isinstance(query.message, Message):
                await query.message.answer("The last draft choice was undone.")
            if callback_data.action == "undo_last":
                publish_board = True
            if (
                callback_data.action == "generate"
                and game.setup is not None
                and game.setup.slices
                and isinstance(query.message, Message)
            ):
                await _send_slices(query.message, game, service)
            if (
                alliance_pairing_complete
                and game.setup is not None
                and game.setup.slices
                and isinstance(query.message, Message)
            ):
                await _send_slices(query.message, game, service)
            if picked_player_id is not None and isinstance(query.message, Message):
                kind = PickKind(callback_data.action)
                await _send_pick_log(
                    query.message,
                    game,
                    picked_player_id,
                    kind,
                    callback_data.value,
                    query.from_user.id,
                    query.from_user.full_name,
                )
                publish_board = _pick_changes_board(game, picked_player_id)
            if callback_data.action == "alliance_pick" and isinstance(query.message, Message):
                if alliance_turn is not None:
                    await _send_alliance_pick_log(
                        query.message,
                        game,
                        int(str(alliance_turn["pair_id"])),
                        str(alliance_turn["step"]),
                        callback_data.value.split("|", 1)[1],
                        query.from_user.full_name,
                        query.from_user.id,
                    )
                publish_board = True
            if isinstance(query.message, Message):
                choice_log = _setup_choice_log(
                    callback_data.action,
                    callback_data.value,
                    game,
                    query.from_user.full_name,
                    previous_pair_count,
                )
                if choice_log is not None:
                    await query.message.answer(choice_log, parse_mode="HTML")
                if (
                    callback_data.action == "alliance_pick"
                    and game.alliance is not None
                    and not game.alliance.complete
                    and game.alliance.turn_index < len(game.alliance.turns)
                    and game.alliance.turns[game.alliance.turn_index].get("step")
                    == "slice_map"
                ):
                    await _send_alliance_slice_mapping_previews(
                        query.message, game, service
                    )
            await _edit_game(query, game, service, publish_board=publish_board)
        except (ValueError, ConflictError) as exc:
            if control_removed and isinstance(query.message, Message):
                await query.message.answer(html.escape(str(exc)))
                if game is not None:
                    current = await service.repository.get_game(game.id)
                    if current is not None:
                        await _send_game(query.message, current, service)
                else:
                    await query.message.answer(
                        "Choose a setup mode:", reply_markup=mode_keyboard()
                    )
            else:
                await query.answer(str(exc), show_alert=True)
        except Exception:
            logger.exception("Setup callback failed")
            if control_removed and isinstance(query.message, Message):
                await query.message.answer("The setup could not be updated. Try again.")
                if game is not None:
                    current = await service.repository.get_game(game.id)
                    if current is not None:
                        await _send_game(query.message, current, service)
                else:
                    await query.message.answer(
                        "Choose a setup mode:", reply_markup=mode_keyboard()
                    )
            else:
                await query.answer(
                    "The setup could not be updated. Try again.", show_alert=True
                )

    return router
