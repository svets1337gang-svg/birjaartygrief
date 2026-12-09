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
from services import close_request, connect_support_flow, esc, reject_request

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


@app.get("/api/requests/{rid}/history")
async def player_history(rid: int, request: Request, x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    req = await request.app.state.db.get_request(rid)
    if not req: raise HTTPException(404, "Request not found")
    rows = await request.app.state.db.player_history(req["user_id"], rid)
    return {"history": [{"id": r["id"], "number": fmt_id(r["id"]), "status": r["status"],
        "server": r["server"], "created_at": r["created_at"], "last_activity": r["last_activity"]} for r in rows]}

@app.get("/api/team")
async def team(request: Request, x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data); db=request.app.state.db
    online=set(await db.online_supports()); rows=await db.list_supports()
    return {"members":[{"id":r["user_id"],"name":(await db.get_user(r["user_id"]))["full_name"] if await db.get_user(r["user_id"]) else str(r["user_id"]),"online":r["user_id"] in online} for r in rows]}

@app.get("/api/team/messages")
async def team_messages(request: Request, after: int = 0, x_telegram_init_data: str = Header(default="")):
    sid=await auth(request,x_telegram_init_data); db=request.app.state.db
    rows=await db.team_history(after,100); await db.mark_team_read(sid)
    return {"messages":[dict(r) for r in rows],"unread":await db.team_unread(sid)}

@app.post("/api/team/messages")
async def team_send(request: Request, text: str = Form(default=""), reply_to: int = Form(default=None),
                    attachment: UploadFile = File(default=None), x_telegram_init_data: str = Header(default="")):
    sid=await auth(request,x_telegram_init_data); db=request.app.state.db
    if not text.strip() and not attachment: raise HTTPException(400,"Empty message")
    file_id=None; filename=None
    if attachment:
        content=await attachment.read()
        if len(content)>20*1024*1024: raise HTTPException(413,"File is larger than 20 MB")
        sent=await request.app.state.bot.send_document(sid, BufferedInputFile(content, filename=attachment.filename or "file"))
        file_id=sent.document.file_id if sent.document else None; filename=attachment.filename
    mid=await db.add_team_message(sid,text,file_id,filename,reply_to)
    rows=await db.team_history(mid-1,1)
    payload={"type":"team_message","message":dict(rows[0])}
    await publish(payload)
    return {"ok":True,"id":mid}

@app.get("/api/team/file/{message_id}")
async def team_file(message_id: int, request: Request, x_telegram_init_data: str = Header(default="")):
    await auth(request, x_telegram_init_data)
    db, bot = request.app.state.db, request.app.state.bot
    row = await db._one("SELECT * FROM team_messages WHERE id=?", (message_id,))
    if not row or not row["file_id"]: raise HTTPException(404, "File not found")
    info = await bot.get_file(row["file_id"])
    stream = await bot.download_file(info.file_path)
    return StreamingResponse(stream, media_type="application/octet-stream", headers={"Content-Disposition": f'attachment; filename="{row["file_name"] or "team-file"}"'})

@app.get("/api/templates")
async def get_templates(request: Request, x_telegram_init_data: str = Header(default="")):
    await auth(request,x_telegram_init_data)
    return {"templates":[dict(x) for x in await request.app.state.db.templates()]}

@app.post("/api/templates")
async def add_template(request: Request, title: str = Form(...), body: str = Form(...), x_telegram_init_data: str = Header(default="")):
    sid=await auth(request,x_telegram_init_data)
    if not title.strip() or not body.strip(): raise HTTPException(400,"Заполните название и текст")
    await request.app.state.db.save_template(title.strip()[:80],body.strip()[:1000],sid)
    return {"ok":True}

@app.post("/api/typing")
async def typing(request: Request, scope: str = Form("team"), target_id: int = Form(0), x_telegram_init_data: str = Header(default="")):
    sid=await auth(request,x_telegram_init_data)
    await request.app.state.db._exec("INSERT INTO typing_state(support_id,scope,target_id,updated_at) VALUES(?,?,?,?) ON CONFLICT(support_id,scope,target_id) DO UPDATE SET updated_at=excluded.updated_at",(sid,scope,target_id,int(time.time())))
    await publish({"type":"typing","scope":scope,"target_id":target_id,"support_id":sid})
    return {"ok":True}

@app.get("/api/stats")
async def app_stats(request: Request, x_telegram_init_data: str = Header(default="")):
    await auth(request,x_telegram_init_data)
    return await request.app.state.db.stats()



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
            "is_connected": sid in support_ids,
            "unread": await db.request_unread(r["id"], sid)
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
    await db.mark_request_read(rid, sid)
    history = await db.player_history(req["user_id"], rid)
    return {
        "request": {
            "id": rid, "number": fmt_id(rid), "user_id": req["user_id"], "nick": _person(req),
            "server": req["server"], "password": req["password"], "donate": req["donate"],
            "target_nick": req["target_nick"], "bindings": req["bindings"], "wish": req["wish"],
            "status": req["status"], "created_at": req["created_at"],
            "supports": [{"id": s["support_id"], "name": s["full_name"] or s["username"] or str(s["support_id"])}
                         for s in supports], "is_connected": sid in [s["support_id"] for s in supports]
        },
        "messages": [dict(m) for m in messages],
        "unread": await db.request_unread(rid, sid),
        "history": [{"id": r["id"], "number": fmt_id(r["id"]), "status": r["status"], "server": r["server"], "created_at": r["created_at"]} for r in history]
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
    if not text.strip() and not attachment:
        raise HTTPException(400, "Empty message")
    if not await db.is_connected(rid, sid):  # писать можно без кнопки «Подключиться» — подключаем автоматически
        await connect_support_flow(bot, db, rid, sid, with_history=False)
    header = f"💬 <b>Сообщение от саппорта</b> (заявка {fmt_id(rid)})"
    try:
        if attachment:
            content = await attachment.read()
            if len(content) > 20 * 1024 * 1024:
                raise HTTPException(413, "File is larger than 20 MB")
            file = BufferedInputFile(content, filename=attachment.filename or "attachment")
            cap = header + (f"\n\n{esc(text)}" if text.strip() else "")
            sent = await bot.send_document(req["user_id"], file, caption=cap[:1024])
            file_id = sent.document.file_id if sent.document else None
            ctype = "document"
            stored_text = text
        else:
            sent = await bot.send_message(req["user_id"], f"{header}\n\n{esc(text)}"[:4096])
            file_id, ctype, stored_text = None, "text", text
    except TelegramAPIError as e:
        log.warning("WebApp message delivery failed: %s", e)
        raise HTTPException(502, "Telegram could not deliver the message")
    await db.map_message(req["user_id"], sent.message_id, rid)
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
    await connect_support_flow(request.app.state.bot, db, rid, sid, with_history=False)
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


@app.post("/api/status/{rid}")
async def set_request_status(rid: int, request: Request, status: str = Form(...),
                             x_telegram_init_data: str = Header(default="")):
    sid = await auth(request, x_telegram_init_data)
    if status not in ("in_work", "waiting_player", "waiting_delivery"):
        raise HTTPException(400, "Unsupported status")
    db = request.app.state.db
    req = await db.get_request(rid)
    if not req or not await db.is_connected(rid, sid):
        raise HTTPException(403, "Connect to the request first")
    await db._exec("UPDATE requests SET status=?, last_activity=? WHERE id=?", (status, int(time.time()), rid))
    await db._exec("INSERT INTO request_audit(request_id,actor_id,action,details,created_at) VALUES(?,?,?,?,?)",
                   (rid,sid,"status",status,int(time.time())))
    await publish({"type":"request","request_id":rid})
    return {"ok":True}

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
