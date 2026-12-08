import asyncio
import logging
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, ErrorEvent, MenuButtonWebApp, WebAppInfo

import config
from database import Database
from routers import build_router
from middlewares.user import UserMiddleware
from scheduler import watcher
from webapp.api import app as webapp_app

log = logging.getLogger("bot")


async def main():
    logging.basicConfig(
        level=getattr(logging, config.LOG_LEVEL, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    if not config.BOT_TOKEN:
        log.error("BOT_TOKEN не задан. Укажите его в .env или в переменных окружения.")
        sys.exit(1)

    db = Database(config.DB_PATH, config.MAIN_SUPPORT_ID)
    await db.connect()

    bot = Bot(token=config.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp["db"] = db

    mw = UserMiddleware(db)
    dp.message.outer_middleware(mw)
    dp.callback_query.outer_middleware(mw)
    dp.include_router(build_router())

    @dp.errors()
    async def on_error(event: ErrorEvent):
        log.exception("Ошибка при обработке апдейта: %s", event.exception)
        try:
            upd = event.update
            if upd.callback_query:
                await upd.callback_query.answer("⚠️ Произошла ошибка. Попробуйте ещё раз.", show_alert=True)
            elif upd.message:
                await upd.message.answer("⚠️ Произошла ошибка. Попробуйте ещё раз или /start.")
        except Exception:  # noqa: BLE001
            pass
        return True

    await bot.delete_webhook(drop_pending_updates=False)
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="my", description="Мои заявки"),
        BotCommand(command="help", description="Помощь"),
        BotCommand(command="cancel", description="Отменить действие"),
    ])

    if config.WEBAPP_URL:
        for support_id in await db.support_ids():
            try:
                await bot.set_chat_menu_button(
                    chat_id=support_id,
                    menu_button=MenuButtonWebApp(text="Открыть панель", web_app=WebAppInfo(url=config.WEBAPP_URL))
                )
            except Exception:
                log.warning("Не удалось установить Menu Button для саппорта %s", support_id)
    else:
        log.warning("WEBAPP_URL не задан — Mini App доступен только при ручной настройке Menu Button.")

    import uvicorn
    webapp_app.state.db = db
    webapp_app.state.bot = bot
    uv_config = uvicorn.Config(webapp_app, host="0.0.0.0", port=config.WEBAPP_PORT,
                               log_level=config.LOG_LEVEL.lower(), access_log=False)
    server = uvicorn.Server(uv_config)

    async def run_api():
        await server.serve()

    tasks = [
        asyncio.create_task(watcher(bot, db), name="request-watcher"),
        asyncio.create_task(run_api(), name="webapp-api"),
        asyncio.create_task(dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types()),
                            name="telegram-polling"),
    ]
    log.info("Бот и Mini App запущены. API port=%s", config.WEBAPP_PORT)
    try:
        await asyncio.gather(*tasks)
    finally:
        server.should_exit = True
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await bot.session.close()
        await db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        log.info("Бот остановлен")
