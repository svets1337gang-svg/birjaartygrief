from aiogram.filters import BaseFilter


class IsSupport(BaseFilter):
    async def __call__(self, event, is_support: bool = False) -> bool:
        return bool(is_support)


class IsMain(BaseFilter):
    async def __call__(self, event, is_main: bool = False) -> bool:
        return bool(is_main)
