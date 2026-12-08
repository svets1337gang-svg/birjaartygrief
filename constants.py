ACTIVE_STATUSES = ("new", "in_work", "waiting_player", "waiting_delivery")
CLOSED_STATUSES = ("done", "rejected")

STATUS_TITLES = {
    "new": "🆕 Новая",
    "in_work": "🛠 В работе",
    "waiting_player": "⏳ Ожидает ответа игрока",
    "waiting_delivery": "📦 Ждёт выдачи",
    "done": "✅ Завершена",
    "rejected": "❌ Отклонена",
}
STATUS_ICONS = {
    "new": "🆕",
    "in_work": "🛠",
    "waiting_player": "⏳",
    "waiting_delivery": "📦",
    "done": "✅",
    "rejected": "❌",
}
WISH_TITLES = {"donate": "Донат", "tokens": "Токены", "both": "Оба"}


def fmt_id(rid: int) -> str:
    return f"#{int(rid):04d}"

BACK_TEXT = "⬅️ Назад"
