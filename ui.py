"""Эффект «чистого чата»: меню и формы живут в ОДНОМ сообщении-панели.
Панель — это фото-баннер с подписью (картинка видна на каждом экране). Экраны с длинным текстом
(карточки заявок) показываются обычным текстом."""
import logging
import os

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.types import FSInputFile

import config
from database import Database

log = logging.getLogger(__name__)

CAPTION_LIMIT = 1000  # лимит подписи к фото в Telegram — 1024 символа
_photo_file_id = None  # после первой отправки используем file_id (быстрее, без повторной загрузки)


def _can_photo(text: str, photo: bool) -> bool:
    return photo and len(text) <= CAPTION_LIMIT and (_photo_file_id or os.path.exists(config.WELCOME_IMAGE_PATH))


async def delete_safe(bot: Bot, chat_id: int, message_id: int):
    try:
        await bot.delete_message(chat_id, message_id)
    except TelegramAPIError:
        pass


async def _send(bot: Bot, chat_id: int, text: str, markup, as_photo: bool):
    """-> (message_id, kind)"""
    global _photo_file_id
    if as_photo:
        for source in ([_photo_file_id] if _photo_file_id else []) + [FSInputFile(config.WELCOME_IMAGE_PATH)]:
            try:
                msg = await bot.send_photo(chat_id, source, caption=text, reply_markup=markup)
                if msg.photo:
                    _photo_file_id = msg.photo[-1].file_id
                return msg.message_id, "photo"
            except TelegramAPIError as e:
                log.warning("Фото-панель не отправлена (%s), пробую дальше", e)
                _photo_file_id = None
    msg = await bot.send_message(chat_id, text, reply_markup=markup)
    return msg.message_id, "text"


async def show(bot: Bot, db: Database, chat_id: int, text: str, markup=None, photo: bool = True) -> int:
    """Правит существующую панель на месте. Если тип панели (фото/текст) не совпадает — заменяет её."""
    panel, kind = await db.get_panel_info(chat_id)
    as_photo = _can_photo(text, photo)
    if panel and kind == ("photo" if as_photo else "text"):
        try:
            if as_photo:
                await bot.edit_message_caption(chat_id=chat_id, message_id=panel, caption=text, reply_markup=markup)
            else:
                await bot.edit_message_text(text, chat_id=chat_id, message_id=panel, reply_markup=markup)
            return panel
        except TelegramBadRequest as e:
            if "not modified" in str(e):
                return panel
        except TelegramAPIError as e:
            log.debug("Панель не отредактирована: %s", e)
    mid, new_kind = await _send(bot, chat_id, text, markup, as_photo)
    await db.set_panel(chat_id, mid, new_kind)
    if panel and panel != mid:
        await delete_safe(bot, chat_id, panel)
    return mid


async def fresh(bot: Bot, db: Database, chat_id: int, text: str, markup=None, photo: bool = True) -> int:
    """Новая панель внизу чата, старая удаляется (для команд /start, /my и т.п.)."""
    old, _ = await db.get_panel_info(chat_id)
    mid, kind = await _send(bot, chat_id, text, markup, _can_photo(text, photo))
    await db.set_panel(chat_id, mid, kind)
    if old and old != mid:
        await delete_safe(bot, chat_id, old)
    return mid


async def adopt(call, db: Database):
    """Если панели нет, а кнопка нажата не на карточке — это сообщение становится панелью.
    Также синхронизирует тип панели (фото/текст) по реальному сообщению."""
    chat_id, mid = call.message.chat.id, call.message.message_id
    kind = "photo" if call.message.photo else "text"
    panel, stored = await db.get_panel_info(chat_id)
    if not panel and not await db.is_card(chat_id, mid):
        await db.set_panel(chat_id, mid, kind)
    elif panel == mid and stored != kind:
        await db.set_panel(chat_id, mid, kind)


async def cb_show(call, bot: Bot, db: Database, text: str, markup=None, photo: bool = True) -> int:
    """Показ из нажатия кнопки: правит единую панель."""
    await adopt(call, db)
    return await show(bot, db, call.message.chat.id, text, markup, photo)


async def ensure_reply_kb(bot: Bot, db: Database, chat_id: int, markup, text: str):
    """Нижняя (reply) клавиатура должна «жить» на каком-то сообщении, иначе клиент её уберёт.
    Отправляем один раз на пользователя короткое понятное сообщение, а не пустое."""
    if await db.get_kbd_msg(chat_id):
        return
    msg = await bot.send_message(chat_id, text, reply_markup=markup)
    await db.set_kbd_msg(chat_id, msg.message_id)
