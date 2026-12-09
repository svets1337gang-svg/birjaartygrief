import html
import logging
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest

import config
import ui
from constants import ACTIVE_STATUSES, BACK_TEXT, STATUS_TITLES, WISH_TITLES, fmt_id
from database import Database
from keyboards import inline as kb

log = logging.getLogger(__name__)

try:
    TZ = ZoneInfo(config.TIMEZONE)
except Exception:  # noqa: BLE001
    TZ = timezone.utc

TYPE_LABELS = {
    "photo": "Фото", "video": "Видео", "document": "Файл", "audio": "Аудио", "voice": "Голосовое",
    "animation": "GIF", "video_note": "Кружок", "sticker": "Стикер",
}
FILE_ATTRS = ("video", "document", "audio", "voice", "animation", "video_note", "sticker")


def esc(v) -> str:
    return html.escape(str(v)) if v is not None else ""


def fmt_dt(ts) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m.%Y %H:%M") if ts else "—"


def fmt_dt_short(ts) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%d.%m %H:%M")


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


def extract_attachment(message):
    """-> (тип вложения | None, file_id | None)"""
    if message.photo:
        return "photo", message.photo[-1].file_id
    for attr in FILE_ATTRS:
        obj = getattr(message, attr, None)
        if obj is not None:
            return attr, obj.file_id
    return None, None


async def log_event(db: Database, rid: int, text: str):
    await db.add_message(rid, "system", None, "event", text)


async def log_chat(db: Database, rid: int, role: str, sender_id: int, message):
    ctype, file_id = extract_attachment(message)
    if ctype is None and message.text is None:
        ctype = str(getattr(message.content_type, "value", message.content_type))
    await db.add_message(rid, role, sender_id, ctype, message.text or message.caption, file_id)


# ---------- карточки ----------
def card_target(call):
    """Что передать в refresh_cards(also=...), чтобы обновить нажатое сообщение."""
    back = None
    mk = call.message.reply_markup
    if mk:
        for row in mk.inline_keyboard:
            for b in row:
                if b.text == BACK_TEXT and b.callback_data:
                    back = b.callback_data
    return call.message.chat.id, call.message.message_id, back


async def build_card(db: Database, req, viewer_id: int, back=None):
    rid = req["id"]
    lines = [
        f"📋 <b>Заявка {fmt_id(rid)}</b> — {STATUS_TITLES.get(req['status'], req['status'])}",
        f"📅 Создана: {fmt_dt(req['created_at'])}",
        f"👤 Игрок: {await person(db, req['user_id'])}",
        "",
        f"🌐 Сервер: {esc(req['server'])}",
        f"🎮 Ник аккаунта: <code>{esc(req['nick'])}</code>",
        f"🔑 Пароль: <code>{esc(req['password'])}</code>",
        f"💎 Донат на аккаунте: {esc(req['donate'])}",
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
    if req["status"] in ACTIVE_STATUSES and viewer_id not in sup:
        lines += ["", "✍️ Просто напишите сообщение — вы автоматически подключитесь к заявке."]
    markup = kb.card_kb(req, viewer_id in sup, await db.is_main(viewer_id), back)
    return "\n".join(lines), markup


async def build_player_view(db: Database, req) -> str:
    lines = [
        f"📋 <b>Заявка {fmt_id(req['id'])}</b> — {STATUS_TITLES.get(req['status'], req['status'])}",
        f"📅 Создана: {fmt_dt(req['created_at'])}",
        "",
        f"🌐 Сервер: {esc(req['server'])}",
        f"🎮 Ник аккаунта: {esc(req['nick'])}",
        f"💎 Донат на аккаунте: {esc(req['donate'])}",
        f"➡️ Ник на ArtyGrief: {esc(req['target_nick'])}",
        f"🔗 Привязки: {esc(req['bindings'])}",
        f"🎁 Перенос: {esc(WISH_TITLES.get(req['wish'], req['wish']))}",
    ]
    if req["status"] in ACTIVE_STATUSES:
        sup = await db.connected_supports(req["id"])
        lines += ["", "👨‍💻 Саппорт подключён, пишите в чат" if sup else "⌛ Ждём, пока саппорт возьмёт заявку в работу"]
    elif req["comment"]:
        label = "Причина отклонения" if req["status"] == "rejected" else "Итог"
        lines += ["", f"💬 {label}: {esc(req['comment'])}"]
    return "\n".join(lines)


async def notify_new_request(bot: Bot, db: Database, rid: int):
    """Саппортам — только короткое уведомление: создана заявка и её номер."""
    hub_publish = None
    try:
        from webapp.api import publish as hub_publish
    except Exception:  # noqa: BLE001
        pass
    if hub_publish:
        try:
            await hub_publish({"type": "request", "request_id": rid})
        except Exception:  # noqa: BLE001
            log.exception("Не удалось уведомить Mini App о новой заявке")
    for sid in await db.support_ids():
        await safe_send(bot, sid, f"🆕 Создана новая заявка {fmt_id(rid)}")


async def connect_support_flow(bot: Bot, db: Database, rid: int, uid: int, with_history: bool = True) -> bool:
    """Подключает саппорта к заявке (кнопка, первое сообщение, Mini App). True — подключился только что."""
    before = await db.connected_supports(rid)
    if not await db.connect_support(rid, uid):
        await db.set_active(uid, "support", rid)
        return False
    await db.set_active(uid, "support", rid)
    req = await db.get_request(rid)
    num = fmt_id(rid)
    await log_event(db, rid, f"Саппорт {await plain_name(db, uid)} подключился")
    if before:
        await notify_supports(
            bot, db, rid, f"➕ Саппорт {await person(db, uid)} подключился к заявке {num}.", exclude=(uid,))
    else:
        await safe_send(bot, req["user_id"],
                        f"👨‍💻 Ваша заявка {num} принята в работу. Саппорт напишет вам в этом чате.")
    await refresh_cards(bot, db, rid)
    if with_history:
        await send_history(bot, db, rid, uid, skip_empty=True)
    return True


async def send_card(bot: Bot, db: Database, rid: int, chat_id: int):
    """Отдельное сообщение-уведомление с карточкой (обновляется при изменениях)."""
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


async def show_card(bot: Bot, db: Database, rid: int, chat_id: int, back=None):
    """Карточка внутри единой панели (без нового сообщения)."""
    req = await db.get_request(rid)
    if not req:
        return
    text, markup = await build_card(db, req, chat_id, back)
    await ui.show(bot, db, chat_id, text, markup, photo=False)


async def refresh_cards(bot: Bot, db: Database, rid: int, also=None):
    """Обновляет карточки заявки. also=(chat_id, message_id, back) — ещё и нажатое сообщение."""
    req = await db.get_request(rid)
    if not req:
        return
    targets = {(c["chat_id"], c["message_id"]): None for c in await db.get_cards(rid)}
    if also:
        targets[(also[0], also[1])] = also[2]
    for (chat_id, message_id), back in targets.items():
        try:
            text, markup = await build_card(db, req, chat_id, back)
            await bot.edit_message_text(text, chat_id=chat_id, message_id=message_id, reply_markup=markup)
        except TelegramBadRequest as e:
            if "not modified" not in str(e):
                log.debug("Карточка не обновлена: %s", e)
        except TelegramAPIError as e:
            log.warning("Карточка не обновлена: %s", e)


# ---------- история ----------
async def build_history(db: Database, rid: int, limit: int = 60):
    rows = await db.last_messages(rid, limit)
    total = await db.count_messages(rid)
    lines = []
    for r in rows:
        ts = f"<i>{fmt_dt_short(r['created_at'])}</i>"
        if r["role"] == "system":
            lines.append(f"{ts} ⚙️ {esc(r['text'])}")
            continue
        if r["role"] == "player":
            who = "👤 <b>Игрок</b>"
        else:
            who = f"🛠 <b>Саппорт</b> {esc(await plain_name(db, r['sender_id']))}"
        body = ""
        if r["ctype"] and r["ctype"] != "text":
            body = "📎 " + TYPE_LABELS.get(r["ctype"], "Вложение")
        text = (r["text"] or "")[:400]
        if text:
            body = f"{body}: {esc(text)}" if body else esc(text)
        lines.append(f"{ts} {who}: {body}")
    out, size = [], 0
    for line in reversed(lines):
        if size + len(line) + 1 > 3500:
            break
        out.append(line)
        size += len(line) + 1
    out.reverse()
    head = f"📜 <b>История заявки {fmt_id(rid)}</b> (последние {len(out)} из {total})"
    return head + "\n\n" + "\n".join(out), await db.count_files(rid)


async def send_history(bot: Bot, db: Database, rid: int, chat_id: int, skip_empty: bool = False):
    if await db.count_messages(rid) == 0:
        if not skip_empty:
            await safe_send(bot, chat_id, f"📜 История заявки {fmt_id(rid)} пока пуста — сообщений не было.")
        return
    text, files = await build_history(db, rid)
    msg = await safe_send(bot, chat_id, text, kb.history_kb(rid, files) if files else None)
    if msg:
        await db.map_message(chat_id, msg.message_id, rid)


async def send_files(bot: Bot, db: Database, rid: int, chat_id: int):
    num = fmt_id(rid)
    for r in await db.file_messages(rid, 10):
        who = "от игрока" if r["role"] == "player" else "от саппорта"
        caption = f"📎 {num} · {who} · {fmt_dt_short(r['created_at'])}"
        if r["text"]:
            caption += f"\n{esc(r['text'])[:700]}"
        method = getattr(bot, f"send_{r['ctype']}", None)
        if method is None:
            continue
        try:
            if r["ctype"] in ("video_note", "sticker"):
                await safe_send(bot, chat_id, caption)
                await method(chat_id, r["file_id"])
            else:
                await method(chat_id, r["file_id"], caption=caption)
        except TelegramAPIError as e:
            log.warning("Файл истории не отправлен: %s", e)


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
    ev = "Заявка закрыта игроком" if role == "player" else f"Заявка закрыта саппортом {await plain_name(db, closer_id)}"
    await log_event(db, rid, ev + (f". Итог: {comment}" if comment else ""))
    if role == "player":
        text = f"🔒 Заявка {num} закрыта игроком {who}.{tail}"
        exclude = ()
    else:
        await safe_send(
            bot, req["user_id"],
            f"✅ Заявка {num} закрыта саппортом.{tail}\nЕсли нужно — создайте новую заявку: /start")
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
    await log_event(db, rid, f"Заявка отклонена саппортом {await plain_name(db, by)}. Причина: {reason}")
    await safe_send(
        bot, req["user_id"],
        f"❌ Заявка {num} отклонена.\n💬 Причина: {esc(reason)}\n\nМожно создать новую заявку: /start")
    who = await person(db, by)
    await notify_supports(
        bot, db, rid, f"❌ Заявка {num} отклонена саппортом {who}.\n💬 Причина: {esc(reason)}", exclude=(by,))
    await refresh_cards(bot, db, rid)
    return True
