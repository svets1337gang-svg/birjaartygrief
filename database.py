import os
import time
from typing import Optional

import aiosqlite

ACTIVE_SQL = "('new','in_work','waiting_player','waiting_delivery')"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    full_name TEXT,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS supports (
    user_id INTEGER PRIMARY KEY,
    is_main INTEGER NOT NULL DEFAULT 0,
    added_by INTEGER,
    added_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    server TEXT, nick TEXT, password TEXT, donate TEXT,
    target_nick TEXT, bindings TEXT, wish TEXT,
    status TEXT NOT NULL DEFAULT 'new',
    created_at INTEGER NOT NULL,
    taken_at INTEGER,
    last_activity INTEGER NOT NULL,
    last_sender TEXT,
    last_reminded_at INTEGER,
    closed_at INTEGER,
    closed_by INTEGER,
    closed_role TEXT,
    comment TEXT
);
CREATE TABLE IF NOT EXISTS request_supports (
    request_id INTEGER NOT NULL,
    support_id INTEGER NOT NULL,
    joined_at INTEGER NOT NULL,
    PRIMARY KEY (request_id, support_id)
);
CREATE TABLE IF NOT EXISTS active_chat (
    user_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    request_id INTEGER NOT NULL,
    PRIMARY KEY (user_id, role)
);
CREATE TABLE IF NOT EXISTS msg_map (
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    request_id INTEGER NOT NULL,
    PRIMARY KEY (chat_id, message_id)
);
CREATE TABLE IF NOT EXISTS cards (
    request_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    PRIMARY KEY (request_id, chat_id)
);
CREATE TABLE IF NOT EXISTS panels (
    user_id INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id INTEGER NOT NULL,
    role TEXT NOT NULL,
    sender_id INTEGER,
    ctype TEXT,
    text TEXT,
    file_id TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_req ON messages(request_id, id);
CREATE INDEX IF NOT EXISTS idx_requests_user ON requests(user_id);
CREATE INDEX IF NOT EXISTS idx_requests_status ON requests(status);
CREATE TABLE IF NOT EXISTS support_online (
    support_id INTEGER PRIMARY KEY,
    connected_at INTEGER NOT NULL,
    last_seen INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS team_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT, sender_id INTEGER NOT NULL, text TEXT, file_id TEXT,
    file_name TEXT, reply_to INTEGER, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS team_reads (support_id INTEGER PRIMARY KEY, last_read_id INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS reply_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, body TEXT NOT NULL,
    created_by INTEGER NOT NULL, created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS typing_state (
    support_id INTEGER NOT NULL, scope TEXT NOT NULL, target_id INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL, PRIMARY KEY(support_id, scope, target_id)
);
CREATE TABLE IF NOT EXISTS request_reads (
    request_id INTEGER NOT NULL, support_id INTEGER NOT NULL, last_read_message_id INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(request_id, support_id)
);
CREATE TABLE IF NOT EXISTS request_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, request_id INTEGER NOT NULL, actor_id INTEGER NOT NULL,
    action TEXT NOT NULL, details TEXT, created_at INTEGER NOT NULL
);
"""


def now() -> int:
    return int(time.time())


class Database:
    def __init__(self, path: str, owner_id: int):
        self.path = path
        self.owner_id = owner_id
        self.conn: Optional[aiosqlite.Connection] = None

    # ---------- базовое ----------
    async def connect(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.execute("PRAGMA busy_timeout=5000")
        await self.conn.executescript(SCHEMA)
        for ddl in ("ALTER TABLE panels ADD COLUMN kind TEXT DEFAULT 'text'",
                    "ALTER TABLE panels ADD COLUMN kbd_msg INTEGER"):
            try:
                await self.conn.execute(ddl)
            except Exception:  # колонка уже есть
                pass
        await self.conn.execute("DELETE FROM support_online")
        await self.conn.commit()
        await self.ensure_owner()

    async def close(self):
        if self.conn:
            await self.conn.close()

    async def _exec(self, sql, params=()):
        cur = await self.conn.execute(sql, params)
        await self.conn.commit()
        return cur

    async def _one(self, sql, params=()):
        cur = await self.conn.execute(sql, params)
        row = await cur.fetchone()
        await cur.close()
        return row

    async def _all(self, sql, params=()):
        cur = await self.conn.execute(sql, params)
        rows = await cur.fetchall()
        await cur.close()
        return rows

    # ---------- пользователи ----------
    async def upsert_user(self, uid, username, full_name):
        await self._exec(
            """INSERT INTO users(user_id, username, full_name, created_at) VALUES(?,?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, full_name=excluded.full_name""",
            (uid, username, full_name, now()),
        )

    async def get_user(self, uid):
        return await self._one("SELECT * FROM users WHERE user_id=?", (uid,))

    # ---------- саппорты ----------
    async def ensure_owner(self):
        await self._exec(
            "INSERT OR IGNORE INTO supports(user_id, is_main, added_by, added_at) VALUES(?,1,NULL,?)",
            (self.owner_id, now()),
        )
        await self._exec("UPDATE supports SET is_main=1 WHERE user_id=?", (self.owner_id,))

    async def is_support(self, uid) -> bool:
        return await self._one("SELECT 1 FROM supports WHERE user_id=?", (uid,)) is not None

    async def is_main(self, uid) -> bool:
        if uid == self.owner_id:
            return True
        return await self._one("SELECT 1 FROM supports WHERE user_id=? AND is_main=1", (uid,)) is not None

    async def support_ids(self):
        return [r["user_id"] for r in await self._all("SELECT user_id FROM supports ORDER BY user_id")]

    async def list_supports(self):
        return await self._all("SELECT * FROM supports ORDER BY is_main DESC, user_id")

    async def add_support(self, uid, by, main=False) -> bool:
        cur = await self._exec(
            "INSERT OR IGNORE INTO supports(user_id, is_main, added_by, added_at) VALUES(?,?,?,?)",
            (uid, 1 if main else 0, by, now()),
        )
        inserted = cur.rowcount > 0
        if main and not inserted:
            await self._exec("UPDATE supports SET is_main=1 WHERE user_id=?", (uid,))
        return inserted

    async def set_main(self, uid, flag: bool):
        await self._exec("UPDATE supports SET is_main=? WHERE user_id=?", (1 if flag else 0, uid))

    async def remove_support(self, uid):
        """Удаляет саппорта и отключает его от всех открытых заявок. Возвращает id затронутых заявок."""
        rids = [r["id"] for r in await self.support_open_requests(uid)]
        for rid in rids:
            await self.disconnect_support(rid, uid)
        await self._exec("DELETE FROM supports WHERE user_id=?", (uid,))
        await self._exec("DELETE FROM active_chat WHERE user_id=? AND role='support'", (uid,))
        return rids

    # ---------- заявки ----------
    async def create_request(self, user_id, f: dict) -> int:
        t = now()
        cur = await self._exec(
            """INSERT INTO requests(user_id, server, nick, password, donate, target_nick, bindings, wish,
                                    status, created_at, last_activity, last_sender)
               VALUES(?,?,?,?,?,?,?,?, 'new', ?, ?, 'player')""",
            (user_id, f["server"], f["nick"], f["password"], f["donate"],
             f["target_nick"], f["bindings"], f["wish"], t, t),
        )
        return cur.lastrowid

    async def get_request(self, rid):
        return await self._one("SELECT * FROM requests WHERE id=?", (rid,))

    async def user_requests(self, uid, limit=20):
        return await self._all("SELECT * FROM requests WHERE user_id=? ORDER BY id DESC LIMIT ?", (uid, limit))

    async def user_open_requests(self, uid):
        return await self._all(
            f"SELECT * FROM requests WHERE user_id=? AND status IN {ACTIVE_SQL} ORDER BY id", (uid,))

    async def support_open_requests(self, sid):
        return await self._all(
            f"""SELECT r.* FROM requests r JOIN request_supports s ON s.request_id=r.id
                WHERE s.support_id=? AND r.status IN {ACTIVE_SQL} ORDER BY r.id""", (sid,))

    async def list_requests(self, status=None, limit=8, offset=0):
        if status and status != "all":
            return await self._all(
                "SELECT * FROM requests WHERE status=? ORDER BY id DESC LIMIT ? OFFSET ?", (status, limit, offset))
        return await self._all("SELECT * FROM requests ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset))

    async def count_requests(self, status=None) -> int:
        if status and status != "all":
            row = await self._one("SELECT COUNT(*) c FROM requests WHERE status=?", (status,))
        else:
            row = await self._one("SELECT COUNT(*) c FROM requests")
        return row["c"]

    async def touch(self, rid, sender: str):
        await self._exec(
            """UPDATE requests SET last_activity=?, last_sender=?, last_reminded_at=NULL,
               status=CASE WHEN status='waiting_player' AND ?='player' THEN 'in_work' ELSE status END
               WHERE id=?""",
            (now(), sender, sender, rid),
        )

    async def close_request(self, rid, status, by, role, comment) -> bool:
        cur = await self._exec(
            f"""UPDATE requests SET status=?, closed_at=?, closed_by=?, closed_role=?, comment=?
                WHERE id=? AND status IN {ACTIVE_SQL}""",
            (status, now(), by, role, comment, rid),
        )
        if cur.rowcount > 0:
            await self._exec("DELETE FROM active_chat WHERE request_id=?", (rid,))
            return True
        return False

    # ---------- подключения саппортов ----------
    async def connected_supports(self, rid):
        rows = await self._all(
            "SELECT support_id FROM request_supports WHERE request_id=? ORDER BY rowid", (rid,))
        return [r["support_id"] for r in rows]

    async def is_connected(self, rid, sid) -> bool:
        return await self._one(
            "SELECT 1 FROM request_supports WHERE request_id=? AND support_id=?", (rid, sid)) is not None

    async def connect_support(self, rid, sid) -> bool:
        t = now()
        cur = await self._exec(
            "INSERT OR IGNORE INTO request_supports(request_id, support_id, joined_at) VALUES(?,?,?)",
            (rid, sid, t))
        joined = cur.rowcount > 0
        if joined:
            await self._exec(
                f"""UPDATE requests SET taken_at=COALESCE(taken_at, ?), last_activity=?, last_reminded_at=NULL,
                    status=CASE WHEN status='new' THEN 'in_work' ELSE status END
                    WHERE id=? AND status IN {ACTIVE_SQL}""",
                (t, t, rid))
        return joined

    async def disconnect_support(self, rid, sid):
        await self._exec("DELETE FROM request_supports WHERE request_id=? AND support_id=?", (rid, sid))
        await self._exec(
            "DELETE FROM active_chat WHERE user_id=? AND role='support' AND request_id=?", (sid, rid))
        if not await self.connected_supports(rid):
            await self._exec(
                "UPDATE requests SET status='new' WHERE id=? AND status IN ('in_work','waiting_player')", (rid,))

    async def reassign(self, rid, target):
        await self._exec("DELETE FROM request_supports WHERE request_id=?", (rid,))
        await self._exec("DELETE FROM active_chat WHERE request_id=? AND role='support'", (rid,))
        await self.connect_support(rid, target)
        await self.set_active(target, "support", rid)

    # ---------- активный чат ----------
    async def set_active(self, uid, role, rid):
        await self._exec(
            """INSERT INTO active_chat(user_id, role, request_id) VALUES(?,?,?)
               ON CONFLICT(user_id, role) DO UPDATE SET request_id=excluded.request_id""",
            (uid, role, rid))

    async def get_active(self, uid, role):
        row = await self._one("SELECT request_id FROM active_chat WHERE user_id=? AND role=?", (uid, role))
        return row["request_id"] if row else None

    # ---------- привязка сообщений / карточки ----------
    async def map_message(self, chat_id, message_id, rid):
        await self._exec("INSERT OR REPLACE INTO msg_map(chat_id, message_id, request_id) VALUES(?,?,?)",
                         (chat_id, message_id, rid))

    async def get_mapped(self, chat_id, message_id):
        row = await self._one("SELECT request_id FROM msg_map WHERE chat_id=? AND message_id=?",
                              (chat_id, message_id))
        return row["request_id"] if row else None

    async def save_card(self, rid, chat_id, message_id):
        await self._exec("INSERT OR REPLACE INTO cards(request_id, chat_id, message_id) VALUES(?,?,?)",
                         (rid, chat_id, message_id))

    async def get_cards(self, rid):
        return await self._all("SELECT chat_id, message_id FROM cards WHERE request_id=?", (rid,))

    # ---------- единое «панельное» сообщение ----------
    async def get_panel(self, uid):
        row = await self._one("SELECT message_id FROM panels WHERE user_id=?", (uid,))
        return row["message_id"] if row else None

    async def get_panel_info(self, uid):
        """-> (message_id | None, kind 'photo'|'text')"""
        row = await self._one("SELECT message_id, kind FROM panels WHERE user_id=?", (uid,))
        return (row["message_id"], row["kind"] or "text") if row else (None, "text")

    async def set_panel(self, uid, message_id, kind="text"):
        await self._exec(
            """INSERT INTO panels(user_id, message_id, kind) VALUES(?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET message_id=excluded.message_id, kind=excluded.kind""",
            (uid, message_id, kind))

    async def get_kbd_msg(self, uid):
        row = await self._one("SELECT kbd_msg FROM panels WHERE user_id=?", (uid,))
        return row["kbd_msg"] if row else None

    async def set_kbd_msg(self, uid, message_id):
        await self._exec(
            """INSERT INTO panels(user_id, message_id, kind, kbd_msg) VALUES(?,0,'text',?)
               ON CONFLICT(user_id) DO UPDATE SET kbd_msg=excluded.kbd_msg""", (uid, message_id))

    async def is_card(self, chat_id, message_id) -> bool:
        return await self._one(
            "SELECT 1 FROM cards WHERE chat_id=? AND message_id=?", (chat_id, message_id)) is not None

    # ---------- история переписки ----------
    async def add_message(self, rid, role, sender_id, ctype, text, file_id=None):
        await self._exec(
            """INSERT INTO messages(request_id, role, sender_id, ctype, text, file_id, created_at)
               VALUES(?,?,?,?,?,?,?)""", (rid, role, sender_id, ctype, text, file_id, now()))

    async def last_messages(self, rid, limit=60):
        rows = await self._all(
            "SELECT * FROM messages WHERE request_id=? ORDER BY id DESC LIMIT ?", (rid, limit))
        return list(reversed(rows))

    async def count_messages(self, rid) -> int:
        row = await self._one("SELECT COUNT(*) c FROM messages WHERE request_id=?", (rid,))
        return row["c"]

    async def count_files(self, rid) -> int:
        row = await self._one(
            "SELECT COUNT(*) c FROM messages WHERE request_id=? AND file_id IS NOT NULL", (rid,))
        return row["c"]

    async def file_messages(self, rid, limit=10):
        rows = await self._all(
            "SELECT * FROM messages WHERE request_id=? AND file_id IS NOT NULL ORDER BY id DESC LIMIT ?",
            (rid, limit))
        return list(reversed(rows))

    # ---------- фоновые проверки ----------
    async def to_mark_waiting(self, older_than_ts):
        return await self._all(
            "SELECT * FROM requests WHERE status='in_work' AND last_sender='support' AND last_activity < ?",
            (older_than_ts,))

    async def set_waiting(self, rid):
        await self._exec("UPDATE requests SET status='waiting_player' WHERE id=? AND status='in_work'", (rid,))

    async def stale_requests(self, activity_before, reminded_before):
        return await self._all(
            f"""SELECT * FROM requests WHERE status IN {ACTIVE_SQL} AND last_activity < ?
                AND (last_reminded_at IS NULL OR last_reminded_at < ?)""",
            (activity_before, reminded_before))

    async def mark_reminded(self, rid):
        await self._exec("UPDATE requests SET last_reminded_at=? WHERE id=?", (now(), rid))

    # ---------- Mini App / online presence ----------
    async def set_support_online(self, sid):
        await self._exec(
            """INSERT INTO support_online(support_id, connected_at, last_seen) VALUES(?,?,?)
               ON CONFLICT(support_id) DO UPDATE SET last_seen=excluded.last_seen""",
            (sid, now(), now()))

    async def touch_support_online(self, sid):
        await self._exec("UPDATE support_online SET last_seen=? WHERE support_id=?", (now(), sid))

    async def set_support_offline(self, sid):
        await self._exec("DELETE FROM support_online WHERE support_id=?", (sid,))

    async def online_supports(self):
        return [r["support_id"] for r in await self._all("SELECT support_id FROM support_online")]

    async def request_rows_for_app(self, status=None, limit=100):
        if status == "done":
            return await self._all(
                "SELECT * FROM requests WHERE status IN ('done','rejected') ORDER BY last_activity DESC LIMIT ?", (limit,))
        if status and status != "all":
            return await self._all(
                "SELECT * FROM requests WHERE status=? ORDER BY last_activity DESC LIMIT ?", (status, limit))
        return await self._all("SELECT * FROM requests ORDER BY last_activity DESC LIMIT ?", (limit,))

    async def request_support_rows(self, rid):
        return await self._all(
            """SELECT s.support_id, u.username, u.full_name FROM request_supports s
               LEFT JOIN users u ON u.user_id=s.support_id WHERE s.request_id=? ORDER BY s.joined_at""", (rid,))

    # ---------- дополнительные возможности Mini App ----------
    async def player_history(self, uid, exclude_id=None):
        if exclude_id:
            return await self._all("SELECT * FROM requests WHERE user_id=? AND id<>? ORDER BY id DESC", (uid, exclude_id))
        return await self._all("SELECT * FROM requests WHERE user_id=? ORDER BY id DESC", (uid,))

    async def duplicate_active_request(self, uid, exclude_id=None):
        if exclude_id:
            return await self._one(f"SELECT * FROM requests WHERE user_id=? AND id<>? AND status IN {ACTIVE_SQL} ORDER BY id DESC LIMIT 1", (uid, exclude_id))
        return await self._one(f"SELECT * FROM requests WHERE user_id=? AND status IN {ACTIVE_SQL} ORDER BY id DESC LIMIT 1", (uid,))

    async def team_history(self, after_id=0, limit=100):
        return await self._all("""SELECT tm.*, u.username, u.full_name FROM team_messages tm
            LEFT JOIN users u ON u.user_id=tm.sender_id WHERE tm.id>? ORDER BY tm.id LIMIT ?""", (after_id, limit))

    async def add_team_message(self, sender_id, text, file_id=None, file_name=None, reply_to=None):
        cur = await self._exec("INSERT INTO team_messages(sender_id,text,file_id,file_name,reply_to,created_at) VALUES(?,?,?,?,?,?)",
                               (sender_id,text,file_id,file_name,reply_to,now()))
        return cur.lastrowid

    async def team_unread(self, sid):
        row = await self._one("SELECT COALESCE(MAX(id),0) m FROM team_messages")
        last = await self._one("SELECT last_read_id FROM team_reads WHERE support_id=?", (sid,))
        return max(0, row["m"] - (last["last_read_id"] if last else 0))

    async def mark_team_read(self, sid):
        row = await self._one("SELECT COALESCE(MAX(id),0) m FROM team_messages")
        await self._exec("""INSERT INTO team_reads(support_id,last_read_id) VALUES(?,?)
            ON CONFLICT(support_id) DO UPDATE SET last_read_id=excluded.last_read_id""", (sid,row["m"]))

    async def save_template(self, title, body, sid):
        await self._exec("INSERT INTO reply_templates(title,body,created_by,created_at) VALUES(?,?,?,?)", (title,body,sid,now()))

    async def templates(self):
        return await self._all("SELECT * FROM reply_templates ORDER BY id DESC")

    async def mark_request_read(self, rid, sid):
        row = await self._one("SELECT COALESCE(MAX(id),0) m FROM messages WHERE request_id=?", (rid,))
        await self._exec("""INSERT INTO request_reads(request_id,support_id,last_read_message_id) VALUES(?,?,?)
            ON CONFLICT(request_id,support_id) DO UPDATE SET last_read_message_id=excluded.last_read_message_id""", (rid,sid,row["m"]))

    async def request_unread(self, rid, sid):
        read = await self._one("SELECT last_read_message_id FROM request_reads WHERE request_id=? AND support_id=?", (rid,sid))
        last = read["last_read_message_id"] if read else 0
        row = await self._one("SELECT COUNT(*) c FROM messages WHERE request_id=? AND role='player' AND id>?", (rid,last))
        return row["c"]

    async def assign_least_loaded(self, rid):
        rows = await self._all("""SELECT s.user_id, COUNT(DISTINCT CASE WHEN r.status IN ('new','in_work','waiting_player') THEN r.id END) load
            FROM supports s LEFT JOIN request_supports rs ON rs.support_id=s.user_id
            LEFT JOIN requests r ON r.id=rs.request_id GROUP BY s.user_id ORDER BY load ASC, s.is_main ASC, s.user_id ASC""")
        if not rows: return None
        sid = rows[0]["user_id"]
        await self.connect_support(rid, sid)
        return sid

    # ---------- статистика ----------
    async def stats(self) -> dict:
        res = {"total": await self.count_requests()}
        for st in ("new", "in_work", "waiting_player", "waiting_delivery", "done", "rejected"):
            res[st] = await self.count_requests(st)
        row = await self._one(
            "SELECT AVG(closed_at - created_at) a FROM requests WHERE status='done' AND closed_at IS NOT NULL")
        res["avg_close"] = row["a"]
        row = await self._one(
            "SELECT AVG(taken_at - created_at) a FROM requests WHERE taken_at IS NOT NULL")
        res["avg_take"] = row["a"]
        row = await self._one("SELECT COUNT(*) c FROM supports")
        res["supports"] = row["c"]
        return res
