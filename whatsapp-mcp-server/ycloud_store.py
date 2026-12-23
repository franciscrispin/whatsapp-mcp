"""Read the YCloud message store next to the bridge archive, as if they were one.

The account can also be connected to WhatsApp's official API through YCloud. A
separate receiver stores those messages in its own SQLite file. This module
attaches that file to an archive connection and shadows `messages` and `chats`
with temporary views over both, so the existing queries see one history.
Neither file is changed by reading, and other readers of the archive are not
affected.

The receiver keeps columns for this: `jid`, the chat the way the bridge names
it, and `wa_id` and `reply_wa_id`, message ids the way the bridge has them. A
message in both files is taken from the archive.
"""

import os
import sqlite3
import sys
from urllib.request import pathname2url

STORE_DIR = os.path.expanduser(os.getenv("YCLOUD_STORE_DIR", "~/.local/share/ycloud"))

# The archive writes the machine's local time with its offset. Timestamps are
# compared as text, so these have to look the same.
_LOCAL_TIME = "strftime('%Y-%m-%d %H:%M:%S', {0}, '+8 hours') || '+08:00'"
_MEDIA_TYPES = "('image', 'video', 'audio', 'document', 'sticker', 'reaction')"
_COLUMNS = "id, chat_jid, sender, content, timestamp, is_from_me, media_type, filename, quoted_message_id"

_VIEWS = f"""
CREATE TEMP VIEW messages AS
SELECT {_COLUMNS} FROM main.messages
UNION ALL
SELECT
    y.wa_id,
    y.jid,
    CASE WHEN y.from_me THEN own_number() ELSE y.chat END,
    CASE WHEN y.status = 'failed' THEN '[NOT DELIVERED] ' ELSE '' END || COALESCE(y.content, ''),
    {_LOCAL_TIME.format("y.timestamp")},
    y.from_me,
    CASE WHEN y.type IN {_MEDIA_TYPES} THEN y.type ELSE '' END,
    CASE WHEN y.type = 'reaction' THEN y.reply_wa_id
         ELSE (SELECT filename FROM ycloud.media WHERE message_id = y.id) END,
    CASE WHEN y.type = 'reaction' THEN NULL ELSE y.reply_wa_id END
FROM ycloud.messages y
WHERE NOT EXISTS (SELECT 1 FROM main.messages a WHERE a.id = y.wa_id AND a.chat_jid = y.jid);

CREATE TEMP VIEW chats AS
SELECT
    c.jid,
    COALESCE(NULLIF(c.name, ''),
             (SELECT profile_name FROM ycloud.contacts WHERE chat || '@s.whatsapp.net' = c.jid)) AS name,
    MAX(COALESCE(c.last_message_time, ''),
        COALESCE((SELECT {_LOCAL_TIME.format("MAX(timestamp)")} FROM ycloud.messages WHERE jid = c.jid), ''))
        AS last_message_time,
    c.last_read_time
FROM main.chats c
UNION ALL
SELECT
    y.jid,
    COALESCE((SELECT profile_name FROM ycloud.contacts WHERE chat = y.chat), y.chat),
    {_LOCAL_TIME.format("MAX(y.timestamp)")},
    NULL
FROM ycloud.messages y
WHERE NOT EXISTS (SELECT 1 FROM main.chats c WHERE c.jid = y.jid)
GROUP BY y.jid;
"""


def _db_path() -> str:
    return os.path.join(STORE_DIR, "ycloud.db")


def connect(archive_path: str) -> sqlite3.Connection:
    """Open the archive, with the YCloud messages joined in when there are any.

    A missing or unreadable store must never cost anyone the archive, so any
    trouble with it falls back to the archive alone.
    """
    if not os.path.isfile(_db_path()):
        return sqlite3.connect(archive_path)
    conn = sqlite3.connect(f"file:{pathname2url(os.path.abspath(archive_path))}", uri=True)
    try:
        conn.execute("ATTACH DATABASE ? AS ycloud", (f"file:{pathname2url(_db_path())}?mode=ro",))
        row = conn.execute("SELECT sender FROM main.messages WHERE is_from_me = 1 LIMIT 1").fetchone()
        own = row[0] if row else ""
        conn.create_function("own_number", 0, lambda: own, deterministic=True)
        conn.executescript(_VIEWS)
        conn.execute("SELECT 1 FROM messages LIMIT 0")
        conn.execute("SELECT 1 FROM chats LIMIT 0")
        return conn
    except sqlite3.Error as exc:
        conn.close()
        print(f"YCloud messages left out: {exc}", file=sys.stderr)
        return sqlite3.connect(archive_path)


def _query(sql: str, params: tuple) -> tuple | None:
    if not os.path.isfile(_db_path()):
        return None
    try:
        conn = sqlite3.connect(f"file:{pathname2url(_db_path())}?mode=ro", uri=True, timeout=10)
        try:
            return conn.execute(sql, params).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None


def has_message(message_id: str, chat_jid: str) -> bool:
    return _query("SELECT 1 FROM messages WHERE wa_id = ? AND jid = ?", (message_id, chat_jid)) is not None


def media_path(message_id: str, chat_jid: str) -> str | None:
    """The file the receiver already downloaded for this message, if it did."""
    row = _query(
        "SELECT d.path FROM messages m JOIN media d ON d.message_id = m.id"
        " WHERE m.wa_id = ? AND m.jid = ? AND d.state = 'done'",
        (message_id, chat_jid),
    )
    path = os.path.join(STORE_DIR, row[0]) if row and row[0] else None
    return path if path and os.path.isfile(path) else None


def stored_transcript(message_id: str, chat_jid: str, marker: str) -> str | None:
    row = _query("SELECT content FROM messages WHERE wa_id = ? AND jid = ? AND type = 'audio'", (message_id, chat_jid))
    return row[0] if row and (row[0] or "").startswith(marker) else None


def store_transcript(message_id: str, chat_jid: str, content: str, marker: str) -> bool:
    """Write a transcript onto an empty voice note, as is done in the archive."""
    try:
        conn = sqlite3.connect(_db_path(), timeout=15)
        try:
            with conn:
                changed = conn.execute(
                    "UPDATE messages SET content = ? WHERE wa_id = ? AND jid = ? AND type = 'audio'"
                    " AND (content IS NULL OR content = '' OR content LIKE ?)",
                    (content, message_id, chat_jid, f"{marker}%"),
                ).rowcount
            return changed == 1
        finally:
            conn.close()
    except sqlite3.Error:
        return False
