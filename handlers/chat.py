import logging

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.types import CallbackQuery, Message, ReactionTypeEmoji

import ui
from constants import ACTIVE_STATUSES, fmt_id
from database import Database
from keyboards import inline as kb
from services import connect_support_flow, log_chat, person, refresh_cards, relay_message, support_recipients

log = logging.getLogger(__name__)
router = Router()


async def _react(message: Message, emoji: str = "👍"):
    try:
        await message.react([ReactionTypeEmoji(emoji=emoji)])
    except Exception:  # noqa: BLE001
        pass


async def resolve_support(db: Database, message: Message, uid: int):
    """-> (rid | None, ошибка | None). (None, None) — у саппорта нет подходящих заявок."""
    if message.reply_to_message:
        mapped = await db.get_mapped(message.chat.id, message.reply_to_message.message_id)
        if mapped:
            req = await db.get_request(mapped)
            if req and req["user_id"] != uid:
                num = fmt_id(mapped)
                if req["status"] not in ACTIVE_STATUSES:
                    return None, f"🔒 Заявка {num} закрыта — писать в неё нельзя."
                return mapped, None  # не подключён — подключим автоматически при отправке
    active = await db.get_active(uid, "support")
    if active:
        req = await db.get_request(active)
        if req and req["status"] in ACTIVE_STATUSES and req["user_id"] != uid:
            return active, None
    open_reqs = await db.support_open_requests(uid)
    if len(open_reqs) == 1:
        return open_reqs[0]["id"], None
    if len(open_reqs) > 1:
        return None, ("У вас несколько заявок в работе. Ответьте (reply) на сообщение нужной заявки "
                      "или откройте её карточку в панели саппорта (/support) — и пишите.")
    return None, None


async def resolve_player(db: Database, message: Message, uid: int):
    if message.reply_to_message:
        mapped = await db.get_mapped(message.chat.id, message.reply_to_message.message_id)
        if mapped:
            req = await db.get_request(mapped)
            if req and req["user_id"] == uid:
                if req["status"] in ACTIVE_STATUSES:
                    return mapped, None
                return None, f"🔒 Заявка {fmt_id(mapped)} закрыта — писать в неё нельзя. Создайте новую: /start."
    active = await db.get_active(uid, "player")
    if active:
        req = await db.get_request(active)
        if req and req["user_id"] == uid and req["status"] in ACTIVE_STATUSES:
            return active, None
    open_reqs = await db.user_open_requests(uid)
    if len(open_reqs) == 1:
        return open_reqs[0]["id"], None
    if len(open_reqs) > 1:
        return None, ("У вас несколько открытых заявок. Выберите нужную в «📂 Мои заявки» → «Писать в эту заявку» "
                      "или ответьте (reply) на сообщение нужной заявки.")
    return None, "У вас нет открытых заявок. Чтобы подать новую, нажмите «📝 Создать заявку»."


async def player_to_support(bot: Bot, db: Database, message: Message, rid: int):
    req = await db.get_request(rid)
    was_waiting = req["status"] == "waiting_player"
    await db.touch(rid, "player")
    await log_chat(db, rid, "player", message.from_user.id, message)
    connected = await db.connected_supports(rid)
    recipients = await support_recipients(db, rid)
    online = set(await db.online_supports())
    header = f"👤 <b>Сообщение от игрока</b> (заявка {fmt_id(rid)})"
    if not connected:
        header += "\n↩️ <i>Ответьте на это сообщение, чтобы взять заявку в работу.</i>"
    markup = None
    delivered = False
    for sid in recipients:
        # В открытой панели сообщение приходит через SSE; Telegram-уведомление не дублируем.
        if sid in online:
            delivered = True
            continue
        ids = await relay_message(bot, message, sid, header, markup)
        for mid in ids:
            await db.map_message(sid, mid, rid)
        delivered = delivered or bool(ids)
    try:
        from webapp.api import publish
        history = await db.last_messages(rid, 1)
        if history:
            await publish({"type": "message", "request_id": rid, "message": dict(history[-1])})
    except Exception:
        log.exception("Не удалось отправить сообщение в Mini App")
    if was_waiting:
        await refresh_cards(bot, db, rid)
    if delivered:
        await _react(message)
    else:
        await ui.fresh(bot, db, message.chat.id, "⚠️ Не удалось доставить сообщение саппортам. Попробуйте позже.",
                       kb.home_kb())


async def support_to_player(bot: Bot, db: Database, message: Message, rid: int, uid: int):
    if not await db.is_connected(rid, uid):
        await connect_support_flow(bot, db, rid, uid)
    req = await db.get_request(rid)
    await db.touch(rid, "support")
    num = fmt_id(rid)
    ids = await relay_message(bot, message, req["user_id"], f"💬 <b>Сообщение от саппорта</b> (заявка {num})")
    for mid in ids:
        await db.map_message(req["user_id"], mid, rid)
    if not ids:
        await ui.fresh(bot, db, message.chat.id,
                       "⚠️ Не удалось доставить сообщение игроку (возможно, он заблокировал бота).",
                       kb.support_panel_kb())
        return
    await log_chat(db, rid, "support", uid, message)
    try:
        from webapp.api import publish
        history = await db.last_messages(rid, 1)
        if history:
            await publish({"type": "message", "request_id": rid, "message": dict(history[-1])})
    except Exception:
        log.exception("Не удалось отправить сообщение в Mini App")
    others = [s for s in await db.connected_supports(rid) if s != uid]
    if others:
        header = f"🛠 <b>Саппорт</b> {await person(db, uid)} → игроку (заявка {num})"
        for sid in others:
            for mid in await relay_message(bot, message, sid, header):
                await db.map_message(sid, mid, rid)
    await _react(message)


@router.message(StateFilter(None))
async def on_message(message: Message, bot: Bot, db: Database, is_support: bool, is_main: bool):
    chat_id = message.chat.id
    if message.text and message.text.startswith("/"):
        await ui.delete_safe(bot, chat_id, message.message_id)
        await ui.fresh(bot, db, chat_id, "Неизвестная команда. Вот меню:", kb.main_menu(is_support, is_main))
        return
    uid = message.from_user.id
    sup_err = None
    if is_support:
        rid, sup_err = await resolve_support(db, message, uid)
        if rid:
            await support_to_player(bot, db, message, rid, uid)
            return
    rid, err = await resolve_player(db, message, uid)
    if rid:
        await player_to_support(bot, db, message, rid)
        return
    await ui.fresh(bot, db, chat_id, sup_err or err, kb.main_menu(is_support, is_main))


@router.callback_query()
async def fallback(call: CallbackQuery):
    await call.answer("Кнопка устарела или недоступна. Откройте /start", show_alert=True)
