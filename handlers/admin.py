import logging
import math

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

import config
from constants import ACTIVE_STATUSES, STATUS_TITLES, fmt_id
from database import Database
from filters import IsMain
from keyboards import inline as kb
from services import (edit_or_send, fmt_duration, notify_supports, person, plain_name, refresh_cards,
                      safe_send, send_card)
from states import AdminStates

log = logging.getLogger(__name__)
router = Router()
router.message.filter(IsMain())
router.callback_query.filter(IsMain())

ADMIN_TEXT = "👑 <b>Админ-панель</b>"
FILTER_TITLES = {"all": "Все", **STATUS_TITLES}


def _parse_id(command: CommandObject):
    if not command.args:
        return None
    try:
        return int(command.args.split()[0])
    except ValueError:
        return None


# ---------- логика прав ----------
async def do_add(bot: Bot, db: Database, by: int, uid: int, main: bool = False) -> str:
    inserted = await db.add_support(uid, by, main)
    if inserted:
        await safe_send(bot, uid, "🛠 Вам выданы права " + ("главного саппорта" if main else "саппорта")
                        + ". Нажмите /start, чтобы открыть панель.")
        return f"✅ Пользователь <code>{uid}</code> добавлен как " + ("главный саппорт." if main else "саппорт.")
    if main:
        await safe_send(bot, uid, "👑 Вам выданы права главного саппорта.")
        return f"⭐ Пользователь <code>{uid}</code> теперь главный саппорт."
    return f"ℹ️ Пользователь <code>{uid}</code> уже саппорт."


async def do_remove(bot: Bot, db: Database, uid: int) -> str:
    if uid == config.MAIN_SUPPORT_ID:
        return "⛔ Владельца бота нельзя лишить прав."
    if not await db.is_support(uid):
        return f"ℹ️ Пользователь <code>{uid}</code> не является саппортом."
    rids = await db.remove_support(uid)
    for rid in rids:
        await refresh_cards(bot, db, rid)
    await safe_send(bot, uid, "Ваши права саппорта сняты.")
    extra = f" Отключён от заявок: {len(rids)}." if rids else ""
    return f"🗑 Права саппорта у <code>{uid}</code> сняты.{extra}"


async def do_demote(bot: Bot, db: Database, uid: int) -> str:
    if uid == config.MAIN_SUPPORT_ID:
        return "⛔ Владельца нельзя разжаловать."
    if not await db.is_support(uid) or not await db.is_main(uid):
        return f"ℹ️ Пользователь <code>{uid}</code> не главный саппорт."
    await db.set_main(uid, False)
    await safe_send(bot, uid, "Права главного саппорта сняты, вы остаётесь саппортом.")
    return f"🔻 <code>{uid}</code> больше не главный саппорт."


async def _sups_view(db: Database):
    rows = []
    lines = ["👥 <b>Саппорты</b>"]
    for s in await db.list_supports():
        uid = s["user_id"]
        main = bool(s["is_main"])
        rows.append((uid, await plain_name(db, uid), main))
        lines.append(("⭐ " if main else "• ") + await person(db, uid)
                     + (" — владелец" if uid == config.MAIN_SUPPORT_ID else ""))
    return "\n".join(lines), kb.supports_kb(rows, config.MAIN_SUPPORT_ID)


# ---------- команды ----------
@router.message(Command("admin"), StateFilter("*"))
async def cmd_admin(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(ADMIN_TEXT, reply_markup=kb.admin_menu_kb())


@router.message(Command("supports"), StateFilter("*"))
async def cmd_supports(message: Message, db: Database):
    text, markup = await _sups_view(db)
    await message.answer(text, reply_markup=markup)


@router.message(Command("add_support"), StateFilter("*"))
async def cmd_add_support(message: Message, command: CommandObject, bot: Bot, db: Database):
    uid = _parse_id(command)
    if uid is None:
        await message.answer("Использование: <code>/add_support &lt;id&gt;</code>")
        return
    await message.answer(await do_add(bot, db, message.from_user.id, uid))


@router.message(Command("remove_support"), StateFilter("*"))
async def cmd_remove_support(message: Message, command: CommandObject, bot: Bot, db: Database):
    uid = _parse_id(command)
    if uid is None:
        await message.answer("Использование: <code>/remove_support &lt;id&gt;</code>")
        return
    await message.answer(await do_remove(bot, db, uid))


@router.message(Command("add_main"), StateFilter("*"))
async def cmd_add_main(message: Message, command: CommandObject, bot: Bot, db: Database):
    uid = _parse_id(command)
    if uid is None:
        await message.answer("Использование: <code>/add_main &lt;id&gt;</code>")
        return
    await message.answer(await do_add(bot, db, message.from_user.id, uid, main=True))


@router.message(Command("remove_main"), StateFilter("*"))
async def cmd_remove_main(message: Message, command: CommandObject, bot: Bot, db: Database):
    uid = _parse_id(command)
    if uid is None:
        await message.answer("Использование: <code>/remove_main &lt;id&gt;</code>")
        return
    await message.answer(await do_demote(bot, db, uid))


# ---------- меню ----------
@router.callback_query(F.data == "menu:admin", StateFilter("*"))
async def cb_admin(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.answer()
    await edit_or_send(call, ADMIN_TEXT, kb.admin_menu_kb())


@router.callback_query(F.data == "adm:noop")
async def cb_noop(call: CallbackQuery):
    await call.answer()


@router.callback_query(F.data == "menu:requests")
async def cb_filters(call: CallbackQuery, db: Database):
    counts = {"all": await db.count_requests()}
    for st in STATUS_TITLES:
        counts[st] = await db.count_requests(st)
    await call.answer()
    await edit_or_send(call, "📋 <b>Заявки</b> — выберите фильтр по статусу:", kb.admin_filters_kb(counts))


@router.callback_query(F.data.startswith("adm:list:"))
async def cb_list(call: CallbackQuery, db: Database):
    _, _, status, page = call.data.split(":")
    page = max(0, int(page))
    total = await db.count_requests(status)
    pages = max(1, math.ceil(total / config.PAGE_SIZE))
    page = min(page, pages - 1)
    reqs = await db.list_requests(status, config.PAGE_SIZE, page * config.PAGE_SIZE)
    await call.answer()
    text = f"📋 <b>{FILTER_TITLES.get(status, status)}</b> — всего: {total}"
    if not reqs:
        text += "\nЗаявок нет."
    await edit_or_send(call, text, kb.admin_list_kb(reqs, status, page, total))


@router.callback_query(F.data == "adm:stats")
async def cb_stats(call: CallbackQuery, db: Database):
    s = await db.stats()
    text = (
        "📊 <b>Статистика</b>\n\n"
        f"Всего заявок: <b>{s['total']}</b>\n"
        f"🆕 Новых: {s['new']}\n"
        f"🛠 В работе: {s['in_work']}\n"
        f"⏳ Ожидают ответа игрока: {s['waiting_player']}\n"
        f"✅ Закрыто: <b>{s['done']}</b>\n"
        f"❌ Отклонено: <b>{s['rejected']}</b>\n\n"
        f"⏱ Среднее время обработки (создание → закрытие): {fmt_duration(s['avg_close'])}\n"
        f"⚡ Среднее время до взятия в работу: {fmt_duration(s['avg_take'])}\n"
        f"👥 Саппортов: {s['supports']}"
    )
    await call.answer()
    await edit_or_send(call, text, kb.admin_menu_kb())


# ---------- саппорты ----------
@router.callback_query(F.data == "adm:sups")
async def cb_sups(call: CallbackQuery, db: Database):
    text, markup = await _sups_view(db)
    await call.answer()
    await edit_or_send(call, text, markup)


@router.callback_query(F.data.startswith(("adm:promote:", "adm:demote:", "adm:rm:")))
async def cb_sup_action(call: CallbackQuery, bot: Bot, db: Database):
    _, action, uid = call.data.split(":")
    uid = int(uid)
    if action == "promote":
        if not await db.is_support(uid):
            await call.answer("Пользователь не саппорт", show_alert=True)
            return
        msg = await do_add(bot, db, call.from_user.id, uid, main=True)
    elif action == "demote":
        msg = await do_demote(bot, db, uid)
    else:
        msg = await do_remove(bot, db, uid)
    await call.answer("Готово")
    text, markup = await _sups_view(db)
    await edit_or_send(call, msg + "\n\n" + text, markup)


@router.callback_query(F.data == "adm:addsup")
async def cb_addsup(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(AdminStates.add_support)
    await call.answer()
    await call.message.answer(
        "Отправьте Telegram ID нового саппорта (числом). Он должен хотя бы раз нажать /start у бота. /cancel — отмена.",
        reply_markup=kb.cancel_kb())


@router.message(AdminStates.add_support, F.text, ~F.text.startswith("/"))
async def on_addsup(message: Message, state: FSMContext, bot: Bot, db: Database):
    try:
        uid = int(message.text.strip())
    except ValueError:
        await message.answer("Нужен числовой ID. Попробуйте ещё раз или /cancel.")
        return
    await state.clear()
    await message.answer(await do_add(bot, db, message.from_user.id, uid), reply_markup=kb.admin_menu_kb())


# ---------- переназначение ----------
@router.callback_query(F.data.startswith("adm:reassign:"))
async def cb_reassign(call: CallbackQuery, db: Database):
    rid = int(call.data.split(":")[2])
    req = await db.get_request(rid)
    if not req or req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка закрыта", show_alert=True)
        return
    rows = [(sid, await plain_name(db, sid)) for sid in await db.support_ids()]
    await call.answer()
    await call.message.answer(
        f"🔁 Кому назначить заявку {fmt_id(rid)}? Остальные саппорты будут отключены от неё.",
        reply_markup=kb.reassign_kb(rid, rows))


@router.callback_query(F.data.startswith("adm:to:"))
async def cb_reassign_to(call: CallbackQuery, bot: Bot, db: Database):
    _, _, rid, target = call.data.split(":")
    rid, target = int(rid), int(target)
    req = await db.get_request(rid)
    if not req or req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка закрыта", show_alert=True)
        return
    if not await db.is_support(target):
        await call.answer("Пользователь не саппорт", show_alert=True)
        return
    old = [s for s in await db.connected_supports(rid) if s != target]
    await db.reassign(rid, target)
    num = fmt_id(rid)
    who = await person(db, target)
    for sid in old:
        await safe_send(bot, sid, f"🔁 Заявка {num} переназначена на {who}.")
    await safe_send(bot, target, f"🔁 Вам назначена заявка {num}. Вы подключены и она стала активной.")
    await send_card(bot, db, rid, target)
    await refresh_cards(bot, db, rid)
    await call.answer("Заявка переназначена", show_alert=True)
    await call.message.edit_text(f"✅ Заявка {num} переназначена на {who}.")
