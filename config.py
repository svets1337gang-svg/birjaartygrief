import os

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
MAIN_SUPPORT_ID = _int("MAIN_SUPPORT_ID", 8993569140)
DB_PATH = os.getenv("DB_PATH", "data/bot.db")

# Через сколько часов молчания игрока заявка получает статус «ожидает ответа игрока»
WAIT_PLAYER_HOURS = _float("WAIT_PLAYER_HOURS", 24)
# Через сколько часов без активности заявка считается «зависшей»
STALE_HOURS = _float("STALE_HOURS", 24)
CHECK_INTERVAL_SECONDS = _int("CHECK_INTERVAL_SECONDS", 300)

TIMEZONE = os.getenv("TIMEZONE", "Europe/Moscow")
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()
PAGE_SIZE = 8

# (мин, макс) длина полей формы
FIELD_LIMITS = {
    "server": (2, 64),
    "nick": (2, 32),
    "password": (1, 64),
    "donate": (2, 300),
    "target_nick": (2, 32),
    "bindings": (2, 500),
}

GREETING = (
    "Здравствуйте, я бот для переноса донатов с других серверов Minecraft на сервер ArtyGrief.\n"
    "Работает так: вы отдаёте нам свой аккаунт — мы вам на нашем.\n"
    "Сервера: любые большие копии (от 1.000 онлайна)."
)

HELP = (
    "<b>Как это работает</b>\n\n"
    "1. Нажмите «📝 Создать заявку» и ответьте на вопросы бота: сервер, ник и пароль аккаунта, "
    "донат на нём, ник для переноса на ArtyGrief, привязки и пожелания (донат / токены / оба).\n"
    "2. Заявка получит номер вида <b>#0001</b> и уйдёт саппортам.\n"
    "3. Саппорт подключится к заявке и напишет вам прямо в этом чате. "
    "Отвечайте обычными сообщениями, можно отправлять скриншоты и чеки.\n"
    "4. Если у вас несколько заявок — сделайте нужную активной в «📂 Мои заявки» "
    "или отвечайте (reply) на сообщение нужной заявки.\n"
    "5. Закрыть заявку можно в любой момент в «📂 Мои заявки». После закрытия писать в неё нельзя.\n\n"
    "Команды: /start — меню, /my — мои заявки, /cancel — отменить текущее действие.\n\n"
)
