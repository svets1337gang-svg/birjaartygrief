from aiogram import BaseMiddleware


class UserMiddleware(BaseMiddleware):
    """Работает только в личке, регистрирует пользователя и определяет роли."""

    def __init__(self, db):
        self.db = db

    async def __call__(self, handler, event, data):
        chat = data.get("event_chat")
        if chat is not None and chat.type != "private":
            return None
        user = data.get("event_from_user")
        if user is not None and not user.is_bot:
            await self.db.upsert_user(user.id, user.username, user.full_name)
            is_main = await self.db.is_main(user.id)
            data["is_main"] = is_main
            data["is_support"] = is_main or await self.db.is_support(user.id)
        return await handler(event, data)
