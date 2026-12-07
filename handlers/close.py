import logging

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from constants import ACTIVE_STATUSES, fmt_id
from database import Database
from keyboards import inline as kb
from services import close_request
from states import CloseRequest

log = logging.getLogger(__name__)
router = Router()


async def _start(call: CallbackQuery, state: FSMContext, rid: int, role: str, req):
    await state.clear()
    await state.set_state(CloseRequest.comment)
    await state.update_data(rid=rid, role=role)
    await call.answer()
    await call.message.answer(
        f"Закрытие заявки {fmt_id(rid)}.\nНапишите комментарий / итог (необязательно) или нажмите «Пропустить».",
        reply_markup=kb.skip_kb())


@router.callback_query(F.data.startswith("pclose:"))
async def player_close(call: CallbackQuery, state: FSMContext, db: Database):
    rid = int(call.data.split(":")[1])
    req = await db.get_request(rid)
    if not req or req["user_id"] != call.from_user.id:
        await call.answer("Заявка не найдена", show_alert=True)
        return
    if req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка уже закрыта", show_alert=True)
        return
    await _start(call, state, rid, "player", req)


@router.callback_query(F.data.startswith("sclose:"))
async def support_close(call: CallbackQuery, state: FSMContext, db: Database, is_support: bool):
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
    await _start(call, state, rid, "support", req)


@router.callback_query(F.data.startswith("fclose:"))
async def force_close(call: CallbackQuery, state: FSMContext, db: Database, is_main: bool):
    rid = int(call.data.split(":")[1])
    req = await db.get_request(rid)
    if not is_main or not req:
        await call.answer("Нет доступа", show_alert=True)
        return
    if req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка уже закрыта", show_alert=True)
        return
    await _start(call, state, rid, "admin", req)


async def _finish(bot: Bot, db: Database, state: FSMContext, uid: int, comment, answer):
    data = await state.get_data()
    await state.clear()
    rid, role = data.get("rid"), data.get("role")
    req = await db.get_request(rid) if rid else None
    if not req:
        await answer("Заявка не найдена.")
        return
    allowed = (
        (role == "player" and req["user_id"] == uid)
        or (role == "support" and await db.is_connected(rid, uid))
        or (role == "admin" and await db.is_main(uid))
    )
    if not allowed:
        await answer("⛔ Нет прав закрыть эту заявку.")
        return
    ok = await close_request(bot, db, rid, uid, role, comment)
    await answer(f"✅ Заявка {fmt_id(rid)} закрыта." if ok else "Заявка уже была закрыта.")


@router.message(CloseRequest.comment, F.text, ~F.text.startswith("/"))
async def close_comment(message: Message, state: FSMContext, bot: Bot, db: Database):
    await _finish(bot, db, state, message.from_user.id, message.text.strip()[:500], message.answer)


@router.callback_query(CloseRequest.comment, F.data == "close_skip")
async def close_skip(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    await call.answer()
    await _finish(bot, db, state, call.from_user.id, None, call.message.answer)


@router.message(StateFilter(CloseRequest.comment))
async def close_not_text(message: Message):
    await message.answer("Отправьте комментарий текстом, нажмите «Пропустить» или /cancel.",
                         reply_markup=kb.skip_kb())
