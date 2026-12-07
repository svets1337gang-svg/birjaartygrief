import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

import config
from constants import ACTIVE_STATUSES, WISH_TITLES, fmt_id
from database import Database
from keyboards import inline as kb
from services import build_player_view, edit_or_send, send_card
from states import NewRequest

log = logging.getLogger(__name__)
router = Router()

ORDER = ["server", "nick", "password", "donate", "target_nick", "bindings"]
STATE_BY_FIELD = {
    "server": NewRequest.server,
    "nick": NewRequest.nick,
    "password": NewRequest.password,
    "donate": NewRequest.donate,
    "target_nick": NewRequest.target_nick,
    "bindings": NewRequest.bindings,
}
FIELD_BY_STATE = {st.state: f for f, st in STATE_BY_FIELD.items()}
PROMPTS = {
    "server": "🌐 <b>Шаг 1/7.</b> Введите название сервера, с которого переносите донат.",
    "nick": "🎮 <b>Шаг 2/7.</b> Введите ник аккаунта на том сервере.",
    "password": "🔑 <b>Шаг 3/7.</b> Введите пароль от аккаунта.",
    "donate": "💎 <b>Шаг 4/7.</b> Какой донат на аккаунте? (привилегия, токены/валюта, срок и т.д.)",
    "target_nick": "➡️ <b>Шаг 5/7.</b> Введите ник, на который нужно перенести донат на ArtyGrief.",
    "bindings": ("🔗 <b>Шаг 6/7.</b> Есть ли привязки (почта, Telegram, VK, Discord и т.п.)?\n"
                 "Если есть — есть ли возможность их отвязать?"),
    "wish": "🎁 <b>Шаг 7/7.</b> Что переносим? Выберите кнопкой.",
}


async def _home(message: Message, is_support: bool, is_main: bool):
    await message.answer(config.GREETING, reply_markup=kb.main_menu(is_support, is_main))


@router.message(CommandStart(), StateFilter("*"))
async def cmd_start(message: Message, state: FSMContext, is_support: bool, is_main: bool):
    await state.clear()
    await _home(message, is_support, is_main)


@router.message(Command("help"), StateFilter("*"))
async def cmd_help(message: Message):
    await message.answer(config.HELP + config.GREETING, reply_markup=kb.home_kb())


@router.message(Command("cancel"), StateFilter("*"))
async def cmd_cancel(message: Message, state: FSMContext, is_support: bool, is_main: bool):
    await state.clear()
    await message.answer("Действие отменено.")
    await _home(message, is_support, is_main)


@router.callback_query(F.data == "cancel", StateFilter("*"))
async def cb_cancel(call: CallbackQuery, state: FSMContext, is_support: bool, is_main: bool):
    await state.clear()
    await call.answer("Отменено")
    await call.message.answer("Действие отменено.")
    await _home(call.message, is_support, is_main)


@router.callback_query(F.data == "menu:home", StateFilter("*"))
async def cb_home(call: CallbackQuery, state: FSMContext, is_support: bool, is_main: bool):
    await state.clear()
    await call.answer()
    await edit_or_send(call, config.GREETING, kb.main_menu(is_support, is_main))


@router.callback_query(F.data == "menu:help", StateFilter("*"))
async def cb_help(call: CallbackQuery):
    await call.answer()
    await edit_or_send(call, config.HELP + config.GREETING, kb.home_kb())


# ---------- создание заявки ----------
@router.callback_query(F.data == "menu:new", StateFilter("*"))
async def cb_new(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(NewRequest.server)
    await call.answer()
    await call.message.answer(
        "📝 <b>Создание заявки.</b> Отвечайте на вопросы по порядку. Отменить можно в любой момент.\n\n"
        + PROMPTS["server"], reply_markup=kb.cancel_kb())


@router.message(StateFilter(*FIELD_BY_STATE.keys()), F.text, ~F.text.startswith("/"))
async def on_step(message: Message, state: FSMContext):
    field = FIELD_BY_STATE[await state.get_state()]
    value = message.text.strip()
    lo, hi = config.FIELD_LIMITS[field]
    if not (lo <= len(value) <= hi):
        await message.answer(
            f"⚠️ Длина ответа должна быть от {lo} до {hi} символов (сейчас {len(value)}). Попробуйте ещё раз.",
            reply_markup=kb.cancel_kb())
        return
    await state.update_data(**{field: value})
    idx = ORDER.index(field)
    if idx + 1 < len(ORDER):
        nxt = ORDER[idx + 1]
        await state.set_state(STATE_BY_FIELD[nxt])
        await message.answer(PROMPTS[nxt], reply_markup=kb.cancel_kb())
    else:
        await state.set_state(NewRequest.wish)
        await message.answer(PROMPTS["wish"], reply_markup=kb.wish_kb())


@router.message(StateFilter(NewRequest.wish))
async def wish_not_button(message: Message):
    await message.answer("Выберите вариант кнопкой ниже или /cancel.", reply_markup=kb.wish_kb())


@router.message(StateFilter(*FIELD_BY_STATE.keys()))
async def step_not_text(message: Message):
    await message.answer("Пожалуйста, отправьте ответ обычным текстом или /cancel.", reply_markup=kb.cancel_kb())


@router.callback_query(NewRequest.wish, F.data.startswith("wish:"))
async def on_wish(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    wish = call.data.split(":", 1)[1]
    if wish not in WISH_TITLES:
        await call.answer("Неизвестный вариант", show_alert=True)
        return
    data = await state.get_data()
    if not all(k in data for k in ORDER):
        await state.clear()
        await call.answer("Форма устарела, начните заново", show_alert=True)
        return
    data["wish"] = wish
    rid = await db.create_request(call.from_user.id, data)
    await state.clear()
    await db.set_active(call.from_user.id, "player", rid)
    await call.answer("Заявка создана")
    await edit_or_send(
        call,
        f"✅ <b>Заявка {fmt_id(rid)} создана!</b>\n"
        "Саппорты уже получили уведомление. Как только кто-то подключится — вы получите сообщение. "
        "Пока можете писать сюда дополнительную информацию и присылать файлы.",
        kb.after_create_kb(rid))
    for sid in await db.support_ids():
        await send_card(bot, db, rid, sid)


# ---------- мои заявки ----------
async def _my_list(db: Database, uid: int):
    reqs = await db.user_requests(uid)
    if not reqs:
        return "У вас пока нет заявок.", kb.my_requests_kb([])
    return "📂 <b>Ваши заявки</b> (последние 20):", kb.my_requests_kb(reqs)


@router.message(Command("my"), StateFilter("*"))
async def cmd_my(message: Message, state: FSMContext, db: Database):
    await state.clear()
    text, markup = await _my_list(db, message.from_user.id)
    await message.answer(text, reply_markup=markup)


@router.callback_query(F.data == "menu:my", StateFilter("*"))
async def cb_my(call: CallbackQuery, state: FSMContext, db: Database):
    await state.clear()
    await call.answer()
    text, markup = await _my_list(db, call.from_user.id)
    await edit_or_send(call, text, markup)


@router.callback_query(F.data.startswith("my:"))
async def cb_my_view(call: CallbackQuery, db: Database):
    rid = int(call.data.split(":")[1])
    req = await db.get_request(rid)
    if not req or req["user_id"] != call.from_user.id:
        await call.answer("Заявка не найдена", show_alert=True)
        return
    await call.answer()
    await edit_or_send(call, await build_player_view(db, req), kb.player_request_kb(req))


@router.callback_query(F.data.startswith("chat:"))
async def cb_chat(call: CallbackQuery, db: Database):
    rid = int(call.data.split(":")[1])
    req = await db.get_request(rid)
    if not req or req["user_id"] != call.from_user.id:
        await call.answer("Заявка не найдена", show_alert=True)
        return
    if req["status"] not in ACTIVE_STATUSES:
        await call.answer("Заявка закрыта", show_alert=True)
        return
    await db.set_active(call.from_user.id, "player", rid)
    await call.answer(f"Теперь ваши сообщения идут в заявку {fmt_id(rid)}", show_alert=True)
