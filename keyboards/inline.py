import math

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from aiogram.utils.keyboard import InlineKeyboardBuilder

import config
from constants import ACTIVE_STATUSES, BACK_TEXT, STATUS_ICONS, STATUS_TITLES, fmt_id


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _short(s, n=18) -> str:
    s = (s or "").replace("\n", " ")
    return s if len(s) <= n else s[: n - 1] + "…"


def _req_label(r) -> str:
    return f"{STATUS_ICONS.get(r['status'], '')} {fmt_id(r['id'])} · {_short(r['server'])}"


def main_menu(is_support=False, is_main=False) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(btn("📝 Создать заявку", "menu:new"))
    b.row(btn("📂 Мои заявки", "menu:my"), btn("❓ Помощь", "menu:help"))
    if is_support:
        if config.WEBAPP_URL:
            b.row(InlineKeyboardButton(text="🖥 Открыть панель", web_app=WebAppInfo(url=config.WEBAPP_URL)))
        else:
            b.row(btn("🛠 Панель саппорта", "menu:support"))
    if is_main:
        b.row(btn("👑 Админ-панель", "menu:admin"))
    return b.as_markup()


def home_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardBuilder().row(btn("🏠 В меню", "menu:home")).as_markup()


def cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardBuilder().row(btn("❌ Отмена", "cancel")).as_markup()


def skip_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(btn("⏭ Пропустить", "close_skip"), btn("❌ Отмена", "cancel"))
    return b.as_markup()


def wish_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(btn("Донат", "wish:donate"), btn("Токены", "wish:tokens"))
    b.row(btn("❌ Отмена", "cancel"))
    return b.as_markup()


def after_create_kb(rid) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(btn("📄 Открыть заявку", f"my:{rid}"))
    b.row(btn("🏠 В меню", "menu:home"))
    return b.as_markup()


def my_requests_kb(reqs) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for r in reqs:
        b.row(btn(_req_label(r), f"my:{r['id']}"))
    b.row(btn("📝 Создать заявку", "menu:new"), btn("🏠 В меню", "menu:home"))
    return b.as_markup()


def player_request_kb(req) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    if req["status"] in ACTIVE_STATUSES:
        b.row(btn("💬 Писать в эту заявку", f"chat:{req['id']}"))
        b.row(btn("✅ Закрыть заявку", f"pclose:{req['id']}"))
    b.row(btn("⬅️ К списку", "menu:my"))
    return b.as_markup()


def card_kb(req, connected: bool, is_main: bool, back=None):
    rid = req["id"]
    b = InlineKeyboardBuilder()
    if req["status"] in ACTIVE_STATUSES:
        if connected:
            b.row(btn("🔌 Отключиться", f"leave:{rid}"), btn("💬 Сделать активной", f"act:{rid}"))
            b.row(btn("✅ Закрыть", f"sclose:{rid}"), btn("❌ Отклонить", f"rej:{rid}"))
        else:
            b.row(btn("🔗 Подключиться", f"join:{rid}"), btn("❌ Отклонить", f"rej:{rid}"))
    b.row(btn("📜 История", f"hist:{rid}"))
    if is_main and req["status"] in ACTIVE_STATUSES:
        b.row(btn("🔁 Переназначить", f"adm:reassign:{rid}"), btn("⛔ Принуд. закрыть", f"fclose:{rid}"))
    if back:
        b.row(btn(BACK_TEXT, back))
    return b.as_markup()


def history_kb(rid, files: int) -> InlineKeyboardMarkup:
    return InlineKeyboardBuilder().row(btn(f"📎 Показать файлы ({files})", f"hfiles:{rid}")).as_markup()


def join_kb(rid) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(btn("🔗 Подключиться", f"join:{rid}"), btn("📄 Открыть", f"sv:{rid}:p"))
    return b.as_markup()


def support_panel_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(btn("📂 Мои заявки в работе", "smy"))
    b.row(btn("🆕 Новые заявки", "snew"))
    b.row(btn("🏠 В меню", "menu:home"))
    return b.as_markup()


def support_list_kb(reqs, key="smy", back="menu:support") -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for r in reqs:
        b.row(btn(_req_label(r), f"sv:{r['id']}:{key}"))
    b.row(btn(BACK_TEXT, back))
    return b.as_markup()


def admin_menu_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(btn("📋 Все заявки", "menu:requests"))
    b.row(btn("👥 Саппорты", "adm:sups"), btn("📊 Статистика", "adm:stats"))
    b.row(btn("➕ Добавить саппорта", "adm:addsup"))
    b.row(btn("🏠 В меню", "menu:home"))
    return b.as_markup()


def admin_filters_kb(counts: dict) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(btn(f"Все ({counts.get('all', 0)})", "adm:list:all:0"))
    for st in ("new", "in_work", "waiting_player", "done", "rejected"):
        b.row(btn(f"{STATUS_TITLES[st]} ({counts.get(st, 0)})", f"adm:list:{st}:0"))
    b.row(btn("⬅️ Назад", "menu:admin"))
    return b.as_markup()


def admin_list_kb(reqs, status: str, page: int, total: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    for r in reqs:
        b.row(btn(_req_label(r), f"av:{r['id']}:{status}:{page}"))
    pages = max(1, math.ceil(total / config.PAGE_SIZE))
    nav = []
    if page > 0:
        nav.append(btn("◀️", f"adm:list:{status}:{page - 1}"))
    nav.append(btn(f"{page + 1}/{pages}", "adm:noop"))
    if page + 1 < pages:
        nav.append(btn("▶️", f"adm:list:{status}:{page + 1}"))
    b.row(*nav)
    b.row(btn("⬅️ Фильтры", "menu:requests"))
    return b.as_markup()


def supports_kb(rows, owner_id: int) -> InlineKeyboardMarkup:
    """rows: список (user_id, label, is_main)"""
    b = InlineKeyboardBuilder()
    for uid, label, is_main in rows:
        label = _short(("⭐ " if is_main else "") + label, 24)
        if uid == owner_id:
            b.row(btn(label + " 🔒", "adm:noop"))
            continue
        b.row(
            btn(label, "adm:noop"),
            btn("🔻 Не главный" if is_main else "⭐ Главным", f"adm:{'demote' if is_main else 'promote'}:{uid}"),
            btn("🗑", f"adm:rm:{uid}"),
        )
    b.row(btn("➕ Добавить", "adm:addsup"), btn("⬅️ Назад", "menu:admin"))
    return b.as_markup()


def reassign_kb(rid, rows) -> InlineKeyboardMarkup:
    """rows: список (user_id, label)"""
    b = InlineKeyboardBuilder()
    for uid, label in rows:
        b.row(btn(_short(label, 32), f"adm:to:{rid}:{uid}"))
    b.row(btn("⬅️ Отмена", "menu:admin"))
    return b.as_markup()
