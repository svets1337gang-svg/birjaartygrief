import html
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

import config
from constants import ACTIVE_STATUSES, STATUS_TITLES, WISH_TITLES, fmt_id
from database import Database
from keyboards import inline as kb

log = logging.getLogger(__name__)

try:
    TZ = ZoneInfo(config.TIMEZONE)
except Exception:  # noqa: BLE001
    TZ = timezone.utc


def esc(v) -> str:
    return html.escape(str(v)) if v is not None else ""


def fmt_dt(ts) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m.%Y %H:%M") if ts else "—"


def fmt_duration(sec) -> str:
    if sec is None:
        return "—"
    sec = int(sec)
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    parts = []
    if d:
        parts.append(f"{d} д")
    if h:
        parts.append(f"{h} ч")
    if m or not parts:
        parts.append(f"{m} мин")
    return " ".join(parts)


async def person(db: Database, uid: int) -> str:
    """@username / ссылка на профиль + id (HTML)."""
    u = await db.get_user(uid)
    if u and u["username"]:
        name = f"@{esc(u['username'])}"
    elif u and u["full_name"]:
        name = f'<a href="tg://user?id={uid}">{esc(u["full_name"])}</a>'
    else:
        return f"<code>{uid}</code>"
    return f"{name} (<code>{uid}</code>)"


async def plain_name(db: Database, uid: int) -> str:
    u = await db.get_user(uid)
    if u and u["username"]:
        return f"@{u['username']} ({uid})"
    if u and u["full_name"]:
        return f"{u['full_name']} ({uid})"
    return str(uid)


async def safe_send(bot: Bot, chat_id: int, text: str, reply_markup=None):
    try:
        return await bot.send_message(chat_id, text, reply_markup=reply_markup)
    except TelegramAPIError as e:
        log.warning("Не удалось отправить сообщение %s: %s", chat_id, e)
        return None


async def edit_or_send(call, text: str, markup=None):
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" in str(e):
            return
        await call.message.answer(text, reply_markup=markup)


# ---------- карточки ----------
async def build_card(db: Database, req, viewer_id: int):
    rid = req["id"]
    lines = [
        f"📋 <b>Заявка {fmt_id(rid)}</b> — {STATUS_TITLES.get(req['status'], req['status'])}",
        f"📅 Создана: {fmt_dt(req['created_at'])}",
        f"👤 Игрок: {await person(db, req['user_id'])}",
        "",
        f"🌐 Сервер: {esc(req['server'])}",
        f"🎮 Ник аккаунта: <code>{esc(req['nick'])}</code>",
        f"🔑 Пароль: <code>{esc(req['password'])}</code>",
        f"💎 Донат: {esc(req['donate'])}",
        f"➡️ Ник на ArtyGrief: <code>{esc(req['target_nick'])}</code>",
        f"🔗 Привязки: {esc(req['bindings'])}",
        f"🎁 Перенос: {esc(WISH_TITLES.get(req['wish'], req['wish']))}",
    ]
    sup = await db.connected_supports(rid)
    if sup:
        names = []
        for i, sid in enumerate(sup):
            n = await person(db, sid)
            if i == 0 and len(sup) > 1:
                n += " ⭐основной"
            names.append(n)
        lines += ["", "👥 Заявку обрабатывает: " + ", ".join(names)]
    if req["status"] == "done":
        who = "игроком" if req["closed_role"] == "player" else "саппортом"
        lines += ["", f"🔒 Закрыта {fmt_dt(req['closed_at'])} {who} {await person(db, req['closed_by'])}"]
        if req["comment"]:
            lines.append(f"💬 Итог: {esc(req['comment'])}")
    elif req["status"] == "rejected":
        lines += ["", f"❌ Отклонена {fmt_dt(req['closed_at'])} саппортом {await person(db, req['closed_by'])}"]
        if req["comment"]:
            lines.append(f"💬 Причина: {esc(req['comment'])}")
    markup = card_markup(req, viewer_id in sup, await db.is_main(viewer_id))
    return "\n".join(lines), markup


def card_markup(req, connected, is_main):
    return kb.card_kb(req, connected, is_main)


async def build_player_view(db: Database, req) -> str:
    lines = [
        f"📋 <b>Заявка {fmt_id(req['id'])}</b> — {STATUS_TITLES.get(req['status'], req['status'])}",
        f"📅 Создана: {fmt_dt(req['created_at'])}",
        "",
        f"🌐 Сервер: {esc(req['server'])}",
        f"🎮 Ник аккаунта: {esc(req['nick'])}",
        f"💎 Донат: {esc(req['donate'])}",
        f"➡️ Ник на ArtyGrief: {esc(req['target_nick'])}",
        f"🔗 Привязки: {esc(req['bindings'])}",
        f"🎁 Перенос: {esc(WISH_TITLES.get(req['wish'], req['wish']))}",
    ]
    if req["status"] in ACTIVE_STATUSES:
        sup = await db.connected_supports(req["id"])
        lines += ["", "👨‍💻 Саппорт подключён" if sup else "⌛ Ждём подключения саппорта"]
    elif req["comment"]:
        label = "Причина отклонения" if req["status"] == "rejected" else "Итог"
        lines += ["", f"💬 {label}: {esc(req['comment'])}"]
    return "\n".join(lines)


async def send_card(bot: Bot, db: Database, rid: int, chat_id: int):
    req = await db.get_request(rid)
    if not req:
        return None
    try:
        text, markup = await build_card(db, req, chat_id)
        msg = await bot.send_message(chat_id, text, reply_markup=markup)
    except TelegramAPIError as e:
        log.warning("Карточка %s не отправлена %s: %s", rid, chat_id, e)
        return None
    await db.save_card(rid, chat_id, msg.message_id)
    await db.map_message(chat_id, msg.message_id, rid)
    return msg


async def refresh_cards(bot: Bot, db: Database, rid: int, also=None):
    """Обновляет карточки заявки у всех саппортов. also=(chat_id, message_id) — доп. сообщение."""
    req = await db.get_request(rid)
    if not req:
        return
    targets = {(c["chat_id"], c["message_id"]) for c in await db.get_cards(rid)}
    if also:
        targets.add(tuple(also))
    for chat_id, message_id in targets:
        try:
            text, markup = await build_card(db, req, chat_id)
            await bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, reply_markup=markup)
        except TelegramBadRequest as e:
            if "not modified" not in str(e):
                log.debug("Карточка не обновлена: %s", e)
        except TelegramAPIError as e:
            log.warning("Карточка не обновлена: %s", e)


# ---------- рассылки ----------
async def support_recipients(db: Database, rid: int, exclude=()):
    ids = await db.connected_supports(rid)
    if not ids:
        ids = await db.support_ids()
    return [i for i in ids if i not in exclude]


async def notify_supports(bot: Bot, db: Database, rid: int, text: str, exclude=(), markup=None):
    for sid in await support_recipients(db, rid, exclude):
        await safe_send(bot, sid, text, markup)


CAPTIONABLE = {"photo", "video", "document", "audio", "voice", "animation"}


async def relay_message(bot: Bot, message, chat_id: int, header: str, reply_markup=None) -> list:
    """Пересылает сообщение (текст/файлы) с подписью. Возвращает id отправленных сообщений."""
    ids = []
    try:
        if message.text is not None:
            body = f"{header}\n\n{esc(message.text)}"
            if len(body) <= 4096:
                m = await bot.send_message(chat_id, body, reply_markup=reply_markup)
                return [m.message_id]
            m = await bot.send_message(chat_id, header, reply_markup=reply_markup)
            ids.append(m.message_id)
            c = await bot.copy_message(chat_id, message.chat.id, message.message_id)
            ids.append(c.message_id)
            return ids
        if str(message.content_type) in CAPTIONABLE or getattr(message.content_type, "value", "") in CAPTIONABLE:
            cap = header + (f"\n\n{esc(message.caption)}" if message.caption else "")
            if len(cap) <= 1024:
                c = await bot.copy_message(
                    chat_id, message.chat.id, message.message_id,
                    caption=cap, parse_mode=ParseMode.HTML, reply_markup=reply_markup)
                return [c.message_id]
        m = await bot.send_message(chat_id, header, reply_markup=reply_markup)
        ids.append(m.message_id)
        c = await bot.copy_message(chat_id, message.chat.id, message.message_id)
        ids.append(c.message_id)
    except TelegramAPIError as e:
        log.warning("Не удалось доставить сообщение %s: %s", chat_id, e)
    return ids


# ---------- закрытие / отклонение ----------
async def close_request(bot: Bot, db: Database, rid: int, closer_id: int, role: str, comment=None) -> bool:
    """role: player | support | admin"""
    if not await db.close_request(rid, "done", closer_id, role, comment):
        return False
    req = await db.get_request(rid)
    num = fmt_id(rid)
    who = await person(db, closer_id)
    tail = f"\n💬 Итог: {esc(comment)}" if comment else ""
    if role == "player":
        await safe_send(bot, req["user_id"], f"✅ Вы закрыли заявку {num}.{tail}", kb.home_kb())
        text = f"🔒 Заявка {num} закрыта игроком {who}.{tail}"
        exclude = ()
    else:
        await safe_send(
            bot, req["user_id"],
            f"✅ Заявка {num} закрыта саппортом.{tail}\nЕсли нужно — создайте новую заявку.", kb.home_kb())
        text = f"🔒 Заявка {num} закрыта саппортом {who}.{tail}"
        exclude = (closer_id,)
    await notify_supports(bot, db, rid, text, exclude=exclude)
    await refresh_cards(bot, db, rid)
    return True


async def reject_request(bot: Bot, db: Database, rid: int, by: int, reason: str) -> bool:
    if not await db.close_request(rid, "rejected", by, "support", reason):
        return False
    req = await db.get_request(rid)
    num = fmt_id(rid)
    await safe_send(
        bot, req["user_id"],
        f"❌ Заявка {num} отклонена.\n💬 Причина: {esc(reason)}\n\nВы можете создать новую заявку.",
        kb.home_kb())
    who = await person(db, by)
    await notify_supports(
        bot, db, rid, f"❌ Заявка {num} отклонена саппортом {who}.\n💬 Причина: {esc(reason)}", exclude=(by,))
    await refresh_cards(bot, db, rid)
    return True
