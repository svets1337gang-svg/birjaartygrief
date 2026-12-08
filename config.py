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
    "👋 <b>Привет! Это ArtyGrief Transfer</b>\\n\\n"
    "Здесь ты можешь подать заявку на перенос доната с другого проекта на ArtyGrief.\\n\\n"
    "Что есть в боте:\\n"
    "📝 Создание заявки на перенос.\\n"
    "📂 Просмотр своих заявок.\\n"
    "💬 Общение с саппортом по заявке.\\n\\n"
    "Чтобы начать, нажми <b>«Создать заявку»</b> и заполни необходимые поля.\\n\\n"
    "<b>Приятной игры на ArtyGrief! 💛</b>"
)

HELP = (
    "<b>Как это работает</b>\n\n"
    "1. Нажмите «📝 Создать заявку» и ответьте на 7 вопросов: сервер, ник и пароль аккаунта, "
    "донат на нём, ник на ArtyGrief, привязки и пожелание по переносу (донат или токены — выбирается что-то одно).\n"
    "2. Заявка получит номер вида <b>#0001</b> и уйдёт саппортам.\n"
    "3. Саппорт возьмёт её в работу и напишет вам прямо здесь. Отвечайте обычными сообщениями, "
    "можно присылать скриншоты и файлы.\n"
    "4. Если заявок несколько, выберите нужную в «📂 Мои заявки» → «Писать в эту заявку» "
    "или отвечайте (reply) на сообщение нужной заявки.\n"
    "5. Заявку можно закрыть в любой момент в «📂 Мои заявки». В закрытую заявку писать нельзя.\n\n"
    "Команды: /start — меню, /my — мои заявки, /cancel — отменить текущее действие.\n\n"
)

WEBAPP_PORT = _int("WEBAPP_PORT", 8080)
WEBAPP_URL = os.getenv("WEBAPP_URL", "").strip().rstrip("/")
if WEBAPP_URL and not WEBAPP_URL.startswith(("https://", "http://")):
    WEBAPP_URL = "https://" + WEBAPP_URL
INACTIVITY_HOURS = _float("INACTIVITY_HOURS", WAIT_PLAYER_HOURS)

WELCOME_IMAGE_PATH = os.path.join(os.path.dirname(__file__), "assets", "welcome.jpg")
