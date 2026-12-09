import logging
import math

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, MenuButtonWebApp, MenuButtonDefault, WebAppInfo

import config
import ui
from constants import ACTIVE_STATUSES, STATUS_TITLES, fmt_id
from database import Database
from filters import IsMain
from keyboards import inline as kb
from services import (fmt_duration, log_event, person, plain_name, refresh_cards, safe_send, send_card,
                      send_history, show_card)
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
        if config.WEBAPP_URL:
            try:
                await bot.set_chat_menu_button(chat_id=uid, menu_button=MenuButtonWebApp(
                    text="Открыть панель", web_app=WebAppInfo(url=config.WEBAPP_URL)))
            except Exception:
                log.exception("Не удалось установить Menu Button новому саппорту")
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
    try:
        await bot.set_chat_menu_button(chat_id=uid, menu_button=MenuButtonDefault())
    except Exception:
        pass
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


async def _sups_view(db: Database, prefix: str = ""):
    rows = []
    lines = ["👥 <b>Саппорты</b>"]
    for s in await db.list_supports():
        uid = s["user_id"]
        main = bool(s["is_main"])
        rows.append((uid, await plain_name(db, uid), main))
        lines.append(("⭐ " if main else "• ") + await person(db, uid)
                     + (" — владелец" if uid == config.MAIN_SUPPORT_ID else ""))
    text = "\n".join(lines)
    return (prefix + "\n\n" + text if prefix else text), kb.supports_kb(rows, config.MAIN_SUPPORT_ID)


async def _cmd_result(message: Message, bot: Bot, db: Database, text: str):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await ui.fresh(bot, db, message.chat.id, text, kb.admin_menu_kb())


# ---------- команды ----------
@router.message(Command("admin"), StateFilter("*"))
async def cmd_admin(message: Message, state: FSMContext, bot: Bot, db: Database):
    await state.clear()
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await ui.fresh(bot, db, message.chat.id, ADMIN_TEXT, kb.admin_menu_kb())


@router.message(Command("supports"), StateFilter("*"))
async def cmd_supports(message: Message, bot: Bot, db: Database):
    text, markup = await _sups_view(db)
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await ui.fresh(bot, db, message.chat.id, text, markup)


@router.message(Command("add_support"), StateFilter("*"))
async def cmd_add_support(message: Message, command: CommandObject, bot: Bot, db: Database):
    uid = _parse_id(command)
    text = ("Использование: <code>/add_support &lt;id&gt;</code>" if uid is None
            else await do_add(bot, db, message.from_user.id, uid))
    await _cmd_result(message, bot, db, text)


@router.message(Command("remove_support"), StateFilter("*"))
async def cmd_remove_support(message: Message, command: CommandObject, bot: Bot, db: Database):
    uid = _parse_id(command)
    text = ("Использование: <code>/remove_support &lt;id&gt;</code>" if uid is None
            else await do_remove(bot, db, uid))
    await _cmd_result(message, bot, db, text)


@router.message(Command("add_main"), StateFilter("*"))
async def cmd_add_main(message: Message, command: CommandObject, bot: Bot, db: Database):
    uid = _parse_id(command)
    text = ("Использование: <code>/add_main &lt;id&gt;</code>" if uid is None
            else await do_add(bot, db, message.from_user.id, uid, main=True))
    await _cmd_result(message, bot, db, text)


@router.message(Command("remove_main"), StateFilter("*"))
async def cmd_remove_main(message: Message, command: CommandObject, bot: Bot, db: Database):
    uid = _parse_id(command)
    text = ("Использование: <code>/remove_main &lt;id&gt;</code>" if uid is None
            else await do_demote(bot, db, uid))
    await _cmd_result(message, bot, db, text)


# ---------- меню ----------
@router.callback_query(F.data == "menu:admin", StateFilter("*"))
async def cb_admin(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    await state.clear()
    await call.answer()
    await ui.cb_show(call, bot, db, ADMIN_TEXT, kb.admin_menu_kb())


@router.callback_query(F.data == "adm:noop")
async def cb_noop(call: CallbackQuery):
    await call.answer()


@router.callback_query(F.data == "menu:requests")
async def cb_filters(call: CallbackQuery, bot: Bot, db: Database):
    counts = {"all": await db.count_requests()}
    for st in STATUS_TITLES:
        counts[st] = await db.count_requests(st)
    await call.answer()
    await ui.cb_show(call, bot, db, "📋 <b>Заявки</b> — выберите фильтр по статусу:", kb.admin_filters_kb(counts))


@router.callback_query(F.data.startswith("adm:list:"))
async def cb_list(call: CallbackQuery, bot: Bot, db: Database):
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
    await ui.cb_show(call, bot, db, text, kb.admin_list_kb(reqs, status, page, total))


@router.callback_query(F.data.startswith("av:"))
async def cb_view(call: CallbackQuery, bot: Bot, db: Database):
    _, rid, status, page = call.data.split(":")
    if not await db.get_request(int(rid)):
        await call.answer("Заявка не найдена", show_alert=True)
        return
    await call.answer()
    await ui.adopt(call, db)
    req = await db.get_request(int(rid))
    if req["status"] in ACTIVE_STATUSES:
        await db.set_active(call.from_user.id, "support", int(rid))
    await show_card(bot, db, int(rid), call.from_user.id, f"adm:list:{status}:{page}")


@router.callback_query(F.data == "adm:stats")
async def cb_stats(call: CallbackQuery, bot: Bot, db: Database):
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
    await ui.cb_show(call, bot, db, text, kb.admin_menu_kb())


# ---------- саппорты ----------
@router.callback_query(F.data == "adm:sups")
async def cb_sups(call: CallbackQuery, bot: Bot, db: Database):
    text, markup = await _sups_view(db)
    await call.answer()
    await ui.cb_show(call, bot, db, text, markup)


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
    text, markup = await _sups_view(db, msg)
    await ui.cb_show(call, bot, db, text, markup)


_ADD_PROMPT = ("➕ <b>Новый саппорт</b>\nОтправьте Telegram ID числом. "
               "Человек должен хотя бы раз нажать /start у бота.")


@router.callback_query(F.data == "adm:addsup")
async def cb_addsup(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    await state.clear()
    await state.set_state(AdminStates.add_support)
    await call.answer()
    await ui.cb_show(call, bot, db, _ADD_PROMPT, kb.cancel_kb())


@router.message(AdminStates.add_support, F.text, ~F.text.startswith("/"))
async def on_addsup(message: Message, state: FSMContext, bot: Bot, db: Database):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    try:
        uid = int(message.text.strip())
    except ValueError:
        await ui.show(bot, db, message.chat.id, "⚠️ Нужен числовой ID.\n\n" + _ADD_PROMPT, kb.cancel_kb())
        return
    await state.clear()
    await ui.show(bot, db, message.chat.id, await do_add(bot, db, message.from_user.id, uid), kb.admin_menu_kb())


# ---------- переназначение ----------
@router.callback_query(F.data.startswith("adm:reassign:"))
async def cb_reassign(call: CallbackQuery, bot: Bot, db: Database):
    rid = int(call.data.split(":")[2])
    req = await db.get_request(rid)
    if not req or req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка закрыта", show_alert=True)
        return
    rows = [(sid, await plain_name(db, sid)) for sid in await db.support_ids()]
    await call.answer()
    await ui.cb_show(
        call, bot, db,
        f"🔁 <b>Переназначение заявки {fmt_id(rid)}</b>\nВыберите саппорта. Остальные будут отключены от заявки.",
        kb.reassign_kb(rid, rows))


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
    await log_event(db, rid, f"Заявка переназначена на {await plain_name(db, target)}")
    for sid in old:
        await safe_send(bot, sid, f"🔁 Заявка {num} переназначена на {who}.")
    await safe_send(bot, target, f"🔁 Вам назначена заявка {num}. Вы подключены, она стала активной.")
    await send_card(bot, db, rid, target)
    await send_history(bot, db, rid, target, skip_empty=True)
    await refresh_cards(bot, db, rid)
    await call.answer("Заявка переназначена")
    await ui.cb_show(call, bot, db, f"✅ Заявка {num} переназначена на {who}.", kb.admin_menu_kb())
