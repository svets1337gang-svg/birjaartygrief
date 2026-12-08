import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

import ui
from constants import ACTIVE_STATUSES, fmt_id
from database import Database
from filters import IsSupport
from keyboards import inline as kb
from services import (card_target, log_event, notify_supports, person, plain_name, refresh_cards,
                      reject_request, safe_send, send_files, send_history, show_card)
from states import RejectRequest

log = logging.getLogger(__name__)
router = Router()
router.message.filter(IsSupport())
router.callback_query.filter(IsSupport())

PANEL_TEXT = "🛠 <b>Панель саппорта</b>"
BACK_BY_KEY = {"p": "menu:support", "smy": "smy", "snew": "snew"}


@router.message(Command("support"), StateFilter("*"))
async def cmd_support(message: Message, state: FSMContext, bot: Bot, db: Database):
    await state.clear()
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await ui.fresh(bot, db, message.chat.id, PANEL_TEXT, kb.support_panel_kb())


@router.callback_query(F.data == "menu:support", StateFilter("*"))
async def cb_support(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    await state.clear()
    await call.answer()
    await ui.cb_show(call, bot, db, PANEL_TEXT, kb.support_panel_kb())


@router.callback_query(F.data == "smy")
async def cb_my(call: CallbackQuery, bot: Bot, db: Database):
    reqs = await db.support_open_requests(call.from_user.id)
    await call.answer()
    text = f"📂 <b>Ваши заявки в работе</b> ({len(reqs)}):" if reqs else "📂 У вас нет заявок в работе."
    await ui.cb_show(call, bot, db, text, kb.support_list_kb(reqs, "smy"))


@router.callback_query(F.data == "snew")
async def cb_new(call: CallbackQuery, bot: Bot, db: Database):
    reqs = await db.list_requests("new", 20, 0)
    await call.answer()
    text = f"🆕 <b>Новые заявки</b> ({len(reqs)}):" if reqs else "🆕 Новых заявок нет."
    await ui.cb_show(call, bot, db, text, kb.support_list_kb(reqs, "snew"))


@router.callback_query(F.data.startswith("sv:"))
async def cb_view(call: CallbackQuery, bot: Bot, db: Database):
    parts = call.data.split(":")
    rid = int(parts[1])
    back = BACK_BY_KEY.get(parts[2] if len(parts) > 2 else "p", "menu:support")
    if not await db.get_request(rid):
        await call.answer("Заявка не найдена", show_alert=True)
        return
    await call.answer()
    await ui.adopt(call, db)
    await show_card(bot, db, rid, call.from_user.id, back)


@router.callback_query(F.data.startswith("join:"))
async def cb_join(call: CallbackQuery, bot: Bot, db: Database):
    rid = int(call.data.split(":")[1])
    uid = call.from_user.id
    req = await db.get_request(rid)
    if not req:
        await call.answer("Заявка не найдена", show_alert=True)
        return
    if req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка уже закрыта", show_alert=True)
        return
    before = await db.connected_supports(rid)
    if not await db.connect_support(rid, uid):
        await db.set_active(uid, "support", rid)
        await call.answer("Вы уже подключены к этой заявке")
        return
    await db.set_active(uid, "support", rid)
    await call.answer("Вы подключились. Ваши сообщения будут уходить игроку.", show_alert=True)
    num = fmt_id(rid)
    await log_event(db, rid, f"Саппорт {await plain_name(db, uid)} подключился")
    if before:
        await notify_supports(
            bot, db, rid, f"➕ Саппорт {await person(db, uid)} подключился к заявке {num}.", exclude=(uid,))
    else:
        await safe_send(bot, req["user_id"],
                        f"👨‍💻 Ваша заявка {num} принята в работу. Саппорт напишет вам в этом чате.")
    await refresh_cards(bot, db, rid, also=card_target(call))
    await send_history(bot, db, rid, uid, skip_empty=True)


@router.callback_query(F.data.startswith("leave:"))
async def cb_leave(call: CallbackQuery, bot: Bot, db: Database):
    rid = int(call.data.split(":")[1])
    uid = call.from_user.id
    if not await db.is_connected(rid, uid):
        await call.answer("Вы не подключены к этой заявке", show_alert=True)
        await refresh_cards(bot, db, rid, also=card_target(call))
        return
    await db.disconnect_support(rid, uid)
    await call.answer("Вы отключились от заявки")
    await log_event(db, rid, f"Саппорт {await plain_name(db, uid)} отключился")
    await notify_supports(
        bot, db, rid, f"➖ Саппорт {await person(db, uid)} отключился от заявки {fmt_id(rid)}.", exclude=(uid,))
    await refresh_cards(bot, db, rid, also=card_target(call))


@router.callback_query(F.data.startswith("act:"))
async def cb_active(call: CallbackQuery, db: Database):
    rid = int(call.data.split(":")[1])
    req = await db.get_request(rid)
    if not req or req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка закрыта", show_alert=True)
        return
    if not await db.is_connected(rid, call.from_user.id):
        await call.answer("Сначала подключитесь к заявке", show_alert=True)
        return
    await db.set_active(call.from_user.id, "support", rid)
    await call.answer(f"Теперь ваши сообщения идут в заявку {fmt_id(rid)}", show_alert=True)


# ---------- история ----------
@router.callback_query(F.data.startswith("hist:"))
async def cb_hist(call: CallbackQuery, bot: Bot, db: Database):
    rid = int(call.data.split(":")[1])
    if not await db.get_request(rid):
        await call.answer("Заявка не найдена", show_alert=True)
        return
    await call.answer()
    await send_history(bot, db, rid, call.from_user.id)


@router.callback_query(F.data.startswith("hfiles:"))
async def cb_hfiles(call: CallbackQuery, bot: Bot, db: Database):
    rid = int(call.data.split(":")[1])
    await call.answer("Отправляю файлы…")
    await send_files(bot, db, rid, call.from_user.id)


# ---------- отклонение с причиной ----------
def _reject_prompt(rid):
    return (f"❌ <b>Отклонение заявки {fmt_id(rid)}</b>\n"
            "Напишите причину — она будет отправлена игроку.")


@router.callback_query(F.data.startswith("rej:"))
async def cb_reject(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    rid = int(call.data.split(":")[1])
    req = await db.get_request(rid)
    if not req or req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка уже закрыта", show_alert=True)
        return
    await state.clear()
    await state.set_state(RejectRequest.reason)
    await state.update_data(rid=rid)
    await call.answer()
    await ui.cb_show(call, bot, db, _reject_prompt(rid), kb.cancel_kb())


@router.message(RejectRequest.reason, F.text, ~F.text.startswith("/"))
async def on_reason(message: Message, state: FSMContext, bot: Bot, db: Database):
    chat_id = message.chat.id
    await ui.delete_safe(bot, chat_id, message.message_id)
    rid = (await state.get_data()).get("rid")
    reason = message.text.strip()[:500]
    if len(reason) < 2:
        await ui.show(bot, db, chat_id, "⚠️ Причина слишком короткая.\n\n" + _reject_prompt(rid), kb.cancel_kb())
        return
    await state.clear()
    ok = await reject_request(bot, db, rid, message.from_user.id, reason) if rid else False
    await ui.show(bot, db, chat_id,
                  f"❌ Заявка {fmt_id(rid)} отклонена, игрок уведомлён." if ok else "Заявка уже закрыта или не найдена.",
                  kb.support_panel_kb())


@router.message(StateFilter(RejectRequest.reason))
async def reason_not_text(message: Message, state: FSMContext, bot: Bot, db: Database):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    rid = (await state.get_data()).get("rid")
    await ui.show(bot, db, message.chat.id, "⚠️ Отправьте причину текстом.\n\n" + _reject_prompt(rid), kb.cancel_kb())
