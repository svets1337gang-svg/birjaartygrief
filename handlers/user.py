import logging

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

import config
import ui
from constants import ACTIVE_STATUSES, fmt_id
from database import Database
from keyboards import inline as kb
from keyboards.reply import main_reply_kb
from services import build_player_view, log_event, send_card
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
INTRO = "📝 <b>Создание заявки.</b> Отвечайте на вопросы по порядку, отменить можно кнопкой ниже.\n\n"
PROMPTS = {
    "server": "🌐 <b>Шаг 1/7 · Сервер</b>\nС какого сервера переносим донат? Напишите название сервера.",
    "nick": "🎮 <b>Шаг 2/7 · Ник аккаунта</b>\nВведите ник аккаунта на этом сервере.",
    "password": ("🔑 <b>Шаг 3/7 · Пароль</b>\nВведите пароль от этого аккаунта. "
                 "Он нужен саппорту для проверки и переноса."),
    "donate": ("💎 <b>Шаг 4/7 · Донат на аккаунте</b>\nЧто есть на аккаунте: привилегия, баланс или токены, "
               "срок действия — опишите коротко."),
    "target_nick": "➡️ <b>Шаг 5/7 · Ник на ArtyGrief</b>\nНа какой ник перенести донат на нашем сервере?",
    "bindings": ("🔗 <b>Шаг 6/7 · Привязки</b>\nЕсть ли у аккаунта привязки (почта, Telegram, VK, Discord и т. п.)? "
                 "Если есть — сможете ли вы их отвязать? Если привязок нет, напишите «нет»."),
    "wish": ("🎁 <b>Шаг 7/7 · Пожелание по переносу</b>\nКак вы хотите получить перенос на ArtyGrief — "
             "донатом или токенами? Выбрать можно только один вариант."),
}


async def _home(bot, db, chat_id, is_support, is_main, text=None, fresh=True):
    if fresh and not text:
        # Фото с приветствием и служебными inline-кнопками персонала.
        await ui.fresh_photo(
            bot,
            db,
            chat_id,
            config.WELCOME_IMAGE_PATH,
            config.GREETING,
            kb.main_menu(is_support, is_main),
        )
        # Reply-клавиатура Telegram не может быть прикреплена к фотографии.
        # Передаём её отдельным невидимым сообщением без текста-инструкции.
        await bot.send_message(
            chat_id,
            "\u2063",
            reply_markup=main_reply_kb(),
        )
        return
    fn = ui.fresh if fresh else ui.show
    await fn(bot, db, chat_id, text or config.GREETING, kb.main_menu(is_support, is_main))


# ---------- команды (панель переезжает вниз чата) ----------
@router.message(CommandStart(), StateFilter("*"))
async def cmd_start(message: Message, state: FSMContext, bot: Bot, db: Database, is_support: bool, is_main: bool):
    await state.clear()
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await _home(bot, db, message.chat.id, is_support, is_main)


@router.message(Command("help"), StateFilter("*"))
async def cmd_help(message: Message, bot: Bot, db: Database):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await ui.fresh(bot, db, message.chat.id, config.HELP + config.GREETING, kb.home_kb())


@router.message(Command("cancel"), StateFilter("*"))
async def cmd_cancel(message: Message, state: FSMContext, bot: Bot, db: Database, is_support: bool, is_main: bool):
    await state.clear()
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await _home(bot, db, message.chat.id, is_support, is_main)


@router.message(Command("my"), StateFilter("*"))
async def cmd_my(message: Message, state: FSMContext, bot: Bot, db: Database):
    await state.clear()
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    text, markup = await _my_list(db, message.from_user.id)
    await ui.fresh(bot, db, message.chat.id, text, markup)


# ---------- кнопки меню (правят ту же панель) ----------
@router.callback_query(F.data == "cancel", StateFilter("*"))
async def cb_cancel(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database, is_support: bool, is_main: bool):
    await state.clear()
    await call.answer("Отменено")
    await ui.cb_show(call, bot, db, config.GREETING, kb.main_menu(is_support, is_main))


@router.callback_query(F.data == "menu:home", StateFilter("*"))
async def cb_home(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database, is_support: bool, is_main: bool):
    await state.clear()
    await call.answer()
    await ui.cb_show(call, bot, db, config.GREETING, kb.main_menu(is_support, is_main))


@router.callback_query(F.data == "menu:help", StateFilter("*"))
async def cb_help(call: CallbackQuery, bot: Bot, db: Database):
    await call.answer()
    await ui.cb_show(call, bot, db, config.HELP + config.GREETING, kb.home_kb())


# ---------- постоянная нижняя клавиатура ----------
@router.message(F.text == "📝 Создать заявку", StateFilter("*"))
async def reply_new(message: Message, state: FSMContext, bot: Bot, db: Database):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await state.clear()
    await state.set_state(NewRequest.server)
    await ui.fresh(bot, db, message.chat.id, INTRO + PROMPTS["server"], kb.cancel_kb())


@router.message(F.text == "📂 Мои заявки", StateFilter("*"))
async def reply_my(message: Message, state: FSMContext, bot: Bot, db: Database):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await state.clear()
    text, markup = await _my_list(db, message.from_user.id)
    await ui.fresh(bot, db, message.chat.id, text, markup)


@router.message(F.text == "❓ Помощь", StateFilter("*"))
async def reply_help(message: Message, state: FSMContext, bot: Bot, db: Database):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await state.clear()
    await ui.fresh(bot, db, message.chat.id, config.HELP + config.GREETING, kb.home_kb())


# ---------- создание заявки ----------
@router.callback_query(F.data == "menu:new", StateFilter("*"))
async def cb_new(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    await state.clear()
    await state.set_state(NewRequest.server)
    await call.answer()
    await ui.cb_show(call, bot, db, INTRO + PROMPTS["server"], kb.cancel_kb())


@router.message(StateFilter(*FIELD_BY_STATE.keys()), F.text, ~F.text.startswith("/"))
async def on_step(message: Message, state: FSMContext, bot: Bot, db: Database):
    chat_id = message.chat.id
    await ui.delete_safe(bot, chat_id, message.message_id)
    field = FIELD_BY_STATE[await state.get_state()]
    value = message.text.strip()
    lo, hi = config.FIELD_LIMITS[field]
    if not (lo <= len(value) <= hi):
        await ui.show(
            bot, db, chat_id,
            f"⚠️ Длина ответа должна быть от {lo} до {hi} символов (сейчас {len(value)}). "
            f"Попробуйте ещё раз.\n\n{PROMPTS[field]}", kb.cancel_kb())
        return
    await state.update_data(**{field: value})
    idx = ORDER.index(field)
    if idx + 1 < len(ORDER):
        nxt = ORDER[idx + 1]
        await state.set_state(STATE_BY_FIELD[nxt])
        await ui.show(bot, db, chat_id, PROMPTS[nxt], kb.cancel_kb())
    else:
        await state.set_state(NewRequest.wish)
        await ui.show(bot, db, chat_id, PROMPTS["wish"], kb.wish_kb())


@router.message(StateFilter(NewRequest.wish))
async def wish_not_button(message: Message, bot: Bot, db: Database):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    await ui.show(bot, db, message.chat.id, "⚠️ Выберите вариант кнопкой.\n\n" + PROMPTS["wish"], kb.wish_kb())


@router.message(StateFilter(*FIELD_BY_STATE.keys()))
async def step_not_text(message: Message, state: FSMContext, bot: Bot, db: Database):
    await ui.delete_safe(bot, message.chat.id, message.message_id)
    field = FIELD_BY_STATE[await state.get_state()]
    await ui.show(bot, db, message.chat.id, "⚠️ Ответьте обычным текстом.\n\n" + PROMPTS[field], kb.cancel_kb())


@router.callback_query(NewRequest.wish, F.data.startswith("wish:"))
async def on_wish(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    wish = call.data.split(":", 1)[1]
    if wish not in ("donate", "tokens"):
        await call.answer("Неизвестный вариант", show_alert=True)
        return
    data = await state.get_data()
    if not all(k in data for k in ORDER):
        await state.clear()
        await call.answer("Форма устарела, начните заново", show_alert=True)
        return
    data["wish"] = wish
    duplicate = await db.duplicate_active_request(call.from_user.id)
    if duplicate:
        await call.answer(f"У вас уже есть активная заявка #{duplicate['id']:04d}. Сначала завершите её.", show_alert=True)
        return
    rid = await db.create_request(call.from_user.id, data)
    assigned_support = await db.assign_least_loaded(rid)
    await state.clear()
    await db.set_active(call.from_user.id, "player", rid)
    await log_event(db, rid, "Заявка создана игроком")
    await call.answer("Заявка создана")
    await ui.cb_show(
        call, bot, db,
        f"✅ <b>Заявка {fmt_id(rid)} создана и отправлена саппортам.</b>\n\n"
        "Как только саппорт возьмёт её в работу, бот сообщит вам. Все сообщения по заявке приходят сюда: "
        "отвечайте обычными сообщениями, при необходимости присылайте скриншоты и файлы.",
        kb.after_create_kb(rid))
    for sid in await db.support_ids():
        await send_card(bot, db, rid, sid)
    try:
        from webapp.api import publish
        await publish({"type": "request", "request_id": rid})
    except Exception:
        pass


# ---------- мои заявки ----------
async def _my_list(db: Database, uid: int):
    reqs = await db.user_requests(uid)
    if not reqs:
        return "📂 У вас пока нет заявок.", kb.my_requests_kb([])
    return "📂 <b>Ваши заявки</b> (последние 20):", kb.my_requests_kb(reqs)


@router.callback_query(F.data == "menu:my", StateFilter("*"))
async def cb_my(call: CallbackQuery, state: FSMContext, bot: Bot, db: Database):
    await state.clear()
    await call.answer()
    text, markup = await _my_list(db, call.from_user.id)
    await ui.cb_show(call, bot, db, text, markup)


@router.callback_query(F.data.startswith("my:"))
async def cb_my_view(call: CallbackQuery, bot: Bot, db: Database):
    rid = int(call.data.split(":")[1])
    req = await db.get_request(rid)
    if not req or req["user_id"] != call.from_user.id:
        await call.answer("Заявка не найдена", show_alert=True)
        return
    await call.answer()
    await ui.cb_show(call, bot, db, await build_player_view(db, req), kb.player_request_kb(req))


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
