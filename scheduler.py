import asyncio
import logging
import time

from aiogram import Bot

import config
from constants import STATUS_TITLES, fmt_id
from database import Database
from keyboards import inline as kb
from services import esc, fmt_duration, person, refresh_cards, safe_send

log = logging.getLogger(__name__)


async def run_checks(bot: Bot, db: Database):
    now = time.time()

    # 1) саппорт написал, игрок молчит -> «ожидает ответа игрока»
    for req in await db.to_mark_waiting(now - config.WAIT_PLAYER_HOURS * 3600):
        await db.set_waiting(req["id"])
        await safe_send(
            bot, req["user_id"],
            f"⏳ Саппорт ждёт вашего ответа по заявке {fmt_id(req['id'])}. Просто напишите сообщение сюда.")
        await refresh_cards(bot, db, req["id"])

    # 2) «зависшие» заявки -> напоминание всем саппортам
    border = now - config.STALE_HOURS * 3600
    for req in await db.stale_requests(border, border):
        rid = req["id"]
        text = (
            f"⏰ Заявка {fmt_id(rid)} без активности уже {fmt_duration(now - req['last_activity'])}.\n"
            f"Статус: {STATUS_TITLES.get(req['status'])}\n"
            f"Игрок: {await person(db, req['user_id'])}\n"
            f"Сервер: {esc(req['server'])}"
        )
        for sid in await db.support_ids():
            await safe_send(bot, sid, text, kb.join_kb(rid))
        await db.mark_reminded(rid)


async def watcher(bot: Bot, db: Database):
    while True:
        try:
            await run_checks(bot, db)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.exception("Ошибка фоновой проверки заявок")
        await asyncio.sleep(config.CHECK_INTERVAL_SECONDS)
