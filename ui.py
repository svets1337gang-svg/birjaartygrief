"""Эффект «чистого чата»: меню и формы живут в ОДНОМ сообщении-панели, которое редактируется."""
import logging

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

from database import Database

log = logging.getLogger(__name__)


async def delete_safe(bot: Bot, chat_id: int, message_id: int):
    try:
        await bot.delete_message(chat_id, message_id)
    except TelegramAPIError:
        pass


async def show(bot: Bot, db: Database, chat_id: int, text: str, markup=None) -> int:
    """Правит существующую панель; если её нет или она удалена — отправляет новую."""
    panel = await db.get_panel(chat_id)
    if panel:
        # Домашняя панель может быть фотографией с подписью, остальные экраны — текстом.
        try:
            await bot.edit_message_caption(
                chat_id=chat_id, message_id=panel, caption=text, reply_markup=markup
            )
            return panel
        except TelegramBadRequest as e:
            if "not modified" in str(e):
                return panel
        except TelegramAPIError as e:
            log.debug("Подпись панели не отредактирована: %s", e)
        try:
            await bot.edit_message_text(text, chat_id=chat_id, message_id=panel, reply_markup=markup)
            return panel
        except TelegramBadRequest as e:
            if "not modified" in str(e):
                return panel
        except TelegramAPIError as e:
            log.debug("Панель не отредактирована: %s", e)
    msg = await bot.send_message(chat_id, text, reply_markup=markup)
    await db.set_panel(chat_id, msg.message_id)
    return msg.message_id


async def fresh(bot: Bot, db: Database, chat_id: int, text: str, markup=None) -> int:
    """Новая панель внизу чата, старая удаляется (для команд /start, /my и т.п.)."""
    old = await db.get_panel(chat_id)
    msg = await bot.send_message(chat_id, text, reply_markup=markup)
    await db.set_panel(chat_id, msg.message_id)
    if old:
        await delete_safe(bot, chat_id, old)
    return msg.message_id


async def adopt(call, db: Database):
    """Если панели ещё нет, а кнопка нажата не на карточке заявки — это сообщение становится панелью."""
    chat_id = call.message.chat.id
    if await db.get_panel(chat_id) is None and not await db.is_card(chat_id, call.message.message_id):
        await db.set_panel(chat_id, call.message.message_id)


async def cb_show(call, bot: Bot, db: Database, text: str, markup=None) -> int:
    """Показ из нажатия кнопки: правит единую панель."""
    await adopt(call, db)
    return await show(bot, db, call.message.chat.id, text, markup)


async def fresh_photo(bot: Bot, db: Database, chat_id: int, photo_path: str,
                      caption: str, markup=None) -> int:
    """Создаёт приветственную фотопанель и удаляет предыдущую панель."""
    from aiogram.types import FSInputFile

    old = await db.get_panel(chat_id)
    msg = await bot.send_photo(
        chat_id, FSInputFile(photo_path), caption=caption, reply_markup=markup
    )
    await db.set_panel(chat_id, msg.message_id)
    if old:
        await delete_safe(bot, chat_id, old)
    return msg.message_id
