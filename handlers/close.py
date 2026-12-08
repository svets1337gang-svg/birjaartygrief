import logging

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

import ui
from constants import ACTIVE_STATUSES, fmt_id
from database import Database
from keyboards import inline as kb
from services import close_request
from states import CloseRequest

log = logging.getLogger(__name__)
router = Router()


def _prompt(rid):
    return (f"🔒 <b>Закрытие заявки {fmt_id(rid)}</b>\n"
            "Напишите комментарий / итог (необязательно) или нажмите «Пропустить».")


async def _start(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database, rid: int, role: str):
    await state.clear()
    await state.set_state(CloseRequest.comment)
    await state.update_data(rid=rid, role=role)
    await call.answer()
    await ui.cb_show(call, bot, db, _prompt(rid), kb.skip_kb())


@router.callback_query(F.data.startswith("pclose:"))
async def player_close(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    rid = int(call.data.split(":")[1])
    req = await db.get_request(rid)
    if not req or req["user_id"] != call.from_user.id:
        await call.answer("Заявка не найдена", show_alert=True)
        return
    if req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка уже закрыта", show_alert=True)
        return
    await _start(call, state, bot, db, rid, "player")


@router.callback_query(F.data.startswith("sclose:"))
async def support_close(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database, is_support: bool):
    rid = int(call.data.split(":")[1])
    req = await db.get_request(rid)
    if not is_support or not req:
        await call.answer("Нет доступа", show_alert=True)
        return
    if req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка уже закрыта", show_alert=True)
        return
    if not await db.is_connected(rid, call.from_user.id):
        await call.answer("Закрыть заявку может только подключённый саппорт", show_alert=True)
        return
    await _start(call, state, bot, db, rid, "support")


@router.callback_query(F.data.startswith("fclose:"))
async def force_close(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database, is_main: bool):
    rid = int(call.data.split(":")[1])
    req = await db.get_request(rid)
    if not is_main or not req:
        await call.answer("Нет доступа", show_alert=True)
        return
    if req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка уже закрыта", show_alert=True)
        return
    await _start(call, state, bot, db, rid, "admin")


async def _finish(bot: Bot, db: Database, state: FSMContext, chat_id: int, uid: int, comment):
    data = await state.get_data()
    await state.clear()
    rid, role = data.get("rid"), data.get("role")
    req = await db.get_request(rid) if rid else None
    markup = kb.home_kb() if role == "player" else kb.support_panel_kb()
    if not req:
        await ui.show(bot, db, chat_id, "Заявка не найдена.", markup)
        return
    allowed = (
        (role == "player" and req["user_id"] == uid)
        or (role == "support" and await db.is_connected(rid, uid))
        or (role == "admin" and await db.is_main(uid))
    )
    if not allowed:
        await ui.show(bot, db, chat_id, "⛔ Нет прав закрыть эту заявку.", markup)
        return
    ok = await close_request(bot, db, rid, uid, role, comment)
    await ui.show(bot, db, chat_id,
                  f"✅ Заявка {fmt_id(rid)} закрыта." if ok else "Заявка уже была закрыта.", markup)


@router.message(CloseRequest.comment, F.text, ~F.text.startswith("/"))
async def close_comment(message: Message, state: FSMContext, bot: Bot, db: Database):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await _finish(bot, db, state, message.chat.id, message.from_user.id, message.text.strip()[:500])


@router.callback_query(CloseRequest.comment, F.data == "close_skip")
async def close_skip(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    await call.answer()
    await _finish(bot, db, state, call.message.chat.id, call.from_user.id, None)


@router.message(StateFilter(CloseRequest.comment))
async def close_not_text(message: Message, bot: Bot, db: Database, state: FSMContext):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    rid = (await state.get_data()).get("rid")
    await ui.show(bot, db, message.chat.id, "⚠️ Отправьте комментарий текстом.\n\n" + _prompt(rid), kb.skip_kb())
