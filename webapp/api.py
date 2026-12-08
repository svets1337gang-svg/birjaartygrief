import asyncio
import hashlib
import hmac
import json
import logging
import time
from pathlib import Path
from urllib.parse import parse_qsl

from fastapi import FastAPI, Header, HTTPException, UploadFile, File, Form, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from aiogram.types import BufferedInputFile
from aiogram.exceptions import TelegramAPIError

import config
from constants import ACTIVE_STATUSES, fmt_id
from services import close_request, reject_request

log = logging.getLogger(__name__)
BASE = Path(__file__).parent
app = FastAPI(title="ArtyGrief Support WebApp")
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")
_subscribers = set()
_subscriber_lock = asyncio.Lock()


def validate_init_data(init_data: str):
    if not init_data or not config.BOT_TOKEN:
        return None
    try:
        values = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = values.pop("hash", None)
        if not received_hash:
            return None
        check_string = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
        secret = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
        calculated = hmac.new(secret, check_string.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated, received_hash):
            return None
        auth_date = int(values.get("auth_date", "0"))
        if auth_date <= 0 or time.time() - auth_date > 86400 or auth_date > time.time() + 60:
            return None
        user = json.loads(values.get("user", "{}"))
        return user if isinstance(user, dict) and user.get("id") else None
    except (ValueError, TypeError, json.JSONDecodeError):
        return None


async def auth(request: Request, x_telegram_init_data: str = Header(default="")):
    user = validate_init_data(x_telegram_init_data)
    if not user:
        raise HTTPException(401, "Telegram authorization failed")
    db = request.app.state.db
    uid = int(user["id"])
    if not await db.is_support(uid):
        raise HTTPException(403, "Support access required")
    return uid


async def publish(payload):
    data = json.dumps(payload, ensure_ascii=False)
    async with _subscriber_lock:
        targets = list(_subscribers)
    for queue in targets:
        try:
            queue.put_nowait(data)
        except asyncio.QueueFull:
            pass


def _person(req):
    return req["nick"] or f"Игрок {req['user_id']}"


@app.get("/")
async def index():
    return FileResponse(BASE / "static" / "index.html")


@app.get("/api/requests")
async def requests_list(request: Request, status: str = "all", user_id: int = None,
                        x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    db = request.app.state.db
    rows = await db.request_rows_for_app(status, 150)
    result = []
    for r in rows:
        support_rows = await db.request_support_rows(r["id"])
        support_names = [s["full_name"] or s["username"] or str(s["support_id"]) for s in support_rows]
        support_ids = [s["support_id"] for s in support_rows]
        result.append({
            "id": r["id"], "number": fmt_id(r["id"]), "nick": _person(r),
            "server": r["server"], "status": r["status"], "last_activity": r["last_activity"],
            "last_sender": r["last_sender"], "supports": support_names,
            "is_connected": sid in support_ids
        })
    return {"requests": result}


@app.get("/api/requests/{rid}")
async def request_detail(rid: int, request: Request,
                         x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    db = request.app.state.db
    req = await db.get_request(rid)
    if not req:
        raise HTTPException(404, "Request not found")
    supports = await db.request_support_rows(rid)
    messages = await db.last_messages(rid, 100)
    return {
        "request": {
            "id": rid, "number": fmt_id(rid), "user_id": req["user_id"], "nick": _person(req),
            "server": req["server"], "password": req["password"], "donate": req["donate"],
            "target_nick": req["target_nick"], "bindings": req["bindings"], "wish": req["wish"],
            "status": req["status"], "created_at": req["created_at"],
            "supports": [{"id": s["support_id"], "name": s["full_name"] or s["username"] or str(s["support_id"])}
                         for s in supports], "is_connected": sid in [s["support_id"] for s in supports]
        },
        "messages": [dict(m) for m in messages]
    }


@app.post("/api/send_message")
async def send_message(request: Request, rid: int = Form(...), text: str = Form(default=""),
                       attachment: UploadFile = File(default=None),
                       x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    db, bot = request.app.state.db, request.app.state.bot
    req = await db.get_request(rid)
    if not req or req["status"] not in ACTIVE_STATUSES:
        raise HTTPException(404, "Active request not found")
    if not await db.is_connected(rid, sid):
        raise HTTPException(403, "Connect to the request first")
    if not text.strip() and not attachment:
        raise HTTPException(400, "Empty message")
    try:
        if attachment:
            content = await attachment.read()
            if len(content) > 20 * 1024 * 1024:
                raise HTTPException(413, "File is larger than 20 MB")
            file = BufferedInputFile(content, filename=attachment.filename or "attachment")
            sent = await bot.send_document(req["user_id"], file, caption=text[:1024] or None)
            file_id = sent.document.file_id if sent.document else None
            ctype = "document"
            stored_text = text
        else:
            sent = await bot.send_message(req["user_id"], text[:4096])
            file_id, ctype, stored_text = None, "text", text
    except TelegramAPIError as e:
        log.warning("WebApp message delivery failed: %s", e)
        raise HTTPException(502, "Telegram could not deliver the message")
    await db.add_message(rid, "support", sid, ctype, stored_text, file_id)
    await db.touch(rid, "support")
    row = dict((await db.last_messages(rid, 1))[-1])
    await publish({"type": "message", "request_id": rid, "message": row})
    return {"ok": True}


@app.post("/api/connect/{rid}")
async def connect(rid: int, request: Request, x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    db = request.app.state.db
    req = await db.get_request(rid)
    if not req or req["status"] not in ACTIVE_STATUSES:
        raise HTTPException(404, "Active request not found")
    await db.connect_support(rid, sid)
    await db.set_active(sid, "support", rid)
    await publish({"type": "request", "request_id": rid})
    return {"ok": True}


@app.post("/api/disconnect/{rid}")
async def disconnect(rid: int, request: Request, x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    db = request.app.state.db
    if not await db.is_connected(rid, sid):
        raise HTTPException(400, "Not connected")
    await db.disconnect_support(rid, sid)
    await publish({"type": "request", "request_id": rid})
    return {"ok": True}


@app.post("/api/close/{rid}")
async def close(rid: int, request: Request, x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    db = request.app.state.db
    if not await db.is_connected(rid, sid):
        raise HTTPException(403, "Only connected support can close")
    ok = await close_request(request.app.state.bot, db, rid, sid, "support", "Закрыто из Mini App")
    if not ok:
        raise HTTPException(409, "Already closed")
    await publish({"type": "request", "request_id": rid})
    return {"ok": True}


@app.post("/api/reject/{rid}")
async def reject(rid: int, request: Request, reason: str = Form(...),
                 x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    db = request.app.state.db
    req = await db.get_request(rid)
    if not req or req["status"] != "new":
        raise HTTPException(409, "Only new requests can be rejected")
    if len(reason.strip()) < 2:
        raise HTTPException(400, "Enter a reason")
    ok = await reject_request(request.app.state.bot, db, rid, sid, reason.strip()[:500])
    if not ok:
        raise HTTPException(409, "Could not reject request")
    await publish({"type": "request", "request_id": rid})
    return {"ok": True}


@app.get("/api/file/{message_id}")
async def get_file(message_id: int, request: Request,
                   x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    db, bot = request.app.state.db, request.app.state.bot
    row = await db._one("SELECT * FROM messages WHERE id=?", (message_id,))
    if not row or not row["file_id"]:
        raise HTTPException(404, "File not found")
    req = await db.get_request(row["request_id"])
    if not req:
        raise HTTPException(404, "Request not found")
    file_info = await bot.get_file(row["file_id"])
    stream = await bot.download_file(file_info.file_path)
    return StreamingResponse(stream, media_type="application/octet-stream")


@app.get("/api/events")
async def events(request: Request, x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    db = request.app.state.db
    await db.set_support_online(sid)
    queue = asyncio.Queue(maxsize=100)
    async with _subscriber_lock:
        _subscribers.add(queue)

    async def event_stream():
        try:
            yield "event: ready\ndata: {}\n\n"
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=20)
                    await db.touch_support_online(sid)
                    yield f"data: {data}\n\n"
                except asyncio.TimeoutError:
                    await db.touch_support_online(sid)
                    yield ": keep-alive\n\n"
        finally:
            async with _subscriber_lock:
                _subscribers.discard(queue)
            await db.set_support_offline(sid)
    return StreamingResponse(event_stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
