from aiogram import Router

from handlers import admin, chat, close, support, user


def build_router() -> Router:
    root = Router()
    # порядок важен: chat (общий обработчик и fallback) — последним
    root.include_routers(user.router, close.router, support.router, admin.router, chat.router)
    return root
