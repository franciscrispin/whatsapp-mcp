"""The YCloud store read together with the bridge archive."""

import sqlite3

import pytest

import main
import transcription
import whatsapp
import ycloud_store

ANN = "6590000001@s.whatsapp.net"
BEN = "6590000002@s.whatsapp.net"


@pytest.fixture
def stores(tmp_path, monkeypatch):
    archive = tmp_path / "messages.db"
    conn = sqlite3.connect(archive)
    conn.executescript(f"""
        CREATE TABLE chats (jid TEXT PRIMARY KEY, name TEXT, last_message_time TIMESTAMP, last_read_time TIMESTAMP);
        CREATE TABLE messages (id TEXT, chat_jid TEXT, sender TEXT, content TEXT, timestamp TIMESTAMP,
            is_from_me BOOLEAN, media_type TEXT, filename TEXT, quoted_message_id TEXT, PRIMARY KEY (id, chat_jid));
        INSERT INTO chats VALUES ('{ANN}', 'Ann (KG1)', '2026-12-04 09:00:00+08:00', NULL);
        INSERT INTO messages VALUES ('OLD1', '{ANN}', '6590000001', 'old hello', '2026-12-04 08:59:00+08:00', 0, '', '', NULL);
        INSERT INTO messages VALUES ('OLD2', '{ANN}', '6580000000', 'old reply', '2026-12-04 09:00:00+08:00', 1, '', '', NULL);
    """)
    conn.close()
    store = tmp_path / "ycloud"
    (store / "media").mkdir(parents=True)
    (store / "media" / "a.jpg").write_bytes(b"x")
    conn = sqlite3.connect(store / "ycloud.db")
    conn.executescript(f"""
        CREATE TABLE messages (id TEXT PRIMARY KEY, chat TEXT, from_me INTEGER, source TEXT, type TEXT, content TEXT,
            timestamp TEXT, status TEXT, error TEXT, reply_to TEXT, jid TEXT, wa_id TEXT, reply_wa_id TEXT);
        CREATE TABLE contacts (chat TEXT PRIMARY KEY, profile_name TEXT);
        CREATE TABLE media (message_id TEXT PRIMARY KEY, filename TEXT, path TEXT, state TEXT);
        INSERT INTO contacts VALUES ('6590000001', 'annie'), ('6590000002', 'Ben');
        INSERT INTO messages VALUES
          ('w0', '6590000001', 1, 'app', 'text', 'old reply', '2026-12-04T01:00:00Z', 'read', NULL, NULL, '{ANN}', 'OLD2', NULL),
          ('w1', '6590000001', 0, 'customer', 'text', 'new hello', '2026-12-23T17:00:00Z', NULL, NULL, 'w0', '{ANN}', 'NEW1', 'OLD2'),
          ('w2', '6590000001', 0, 'customer', 'image', NULL, '2026-12-23T17:01:00Z', NULL, NULL, NULL, '{ANN}', 'NEW2', NULL),
          ('w3', '6590000002', 1, 'app', 'text', 'hi Ben', '2026-12-23T17:02:00Z', 'failed', 'x', NULL, '{BEN}', 'NEW3', NULL),
          ('w4', '6590000002', 0, 'customer', 'reaction', '👍', '2026-12-23T17:03:00Z', NULL, NULL, 'w3', '{BEN}', 'NEW4', 'NEW3'),
          ('w5', '6590000002', 0, 'customer', 'audio', NULL, '2026-12-23T17:04:00Z', NULL, NULL, NULL, '{BEN}', 'NEW5', NULL);
        INSERT INTO media VALUES ('w2', NULL, 'media/a.jpg', 'done'), ('w5', NULL, NULL, 'failed');
    """)
    conn.close()
    monkeypatch.setattr(whatsapp, "MESSAGES_DB_PATH", str(archive))
    monkeypatch.setattr(whatsapp, "_ARCHIVE_DB_PATH", str(archive))
    monkeypatch.setattr(whatsapp, "WHATSMEOW_DB_PATH", str(tmp_path / "none.db"))
    monkeypatch.setattr(ycloud_store, "STORE_DIR", str(store))
    return store


def test_one_history_across_both(stores):
    rows = whatsapp.list_messages(chat_jid=ANN, include_context=False, sort_by="oldest")
    assert [r["id"] for r in rows] == ["OLD1", "OLD2", "NEW1", "NEW2"]  # OLD2 is in both, shown once
    assert rows[2]["timestamp"] == "2026-12-24T01:00:00+08:00"
    assert rows[2]["quoted_message_id"] == "OLD2"
    assert rows[2]["sender_name"] == rows[2]["chat_name"] == "Ann (KG1)"  # our saved name wins


def test_context_crosses_from_new_to_old(stores):
    context = whatsapp.get_message_context("NEW1", 2, 2)
    assert [m.id for m in context.before] == ["OLD2", "OLD1"]
    assert [m.id for m in context.after] == ["NEW2"]


def test_chats(stores):
    chats = whatsapp.list_chats()
    assert [(c["jid"], c["name"], c["unread"]) for c in chats] == [(BEN, "Ben", True), (ANN, "Ann (KG1)", True)]
    assert whatsapp.get_chat(ANN)["last_message_time"] == "2026-12-24T01:01:00+08:00"
    assert whatsapp.get_direct_chat_by_contact("6590000002")["jid"] == BEN
    assert [c["jid"] for c in whatsapp.get_contact_chats(BEN)] == [BEN]
    assert whatsapp.get_last_interaction(ANN)["id"] == "NEW2"
    assert [c["jid"] for c in whatsapp.search_contacts("ben")] == [BEN]


def test_failed_message_and_reaction(stores):
    rows = whatsapp.list_messages(chat_jid=BEN, include_context=False, sort_by="oldest")
    assert rows[0]["content"] == "[NOT DELIVERED] hi Ben"
    assert (rows[0]["is_from_me"], rows[0]["sender_phone"]) == (1, "6580000000")
    assert (rows[1]["reaction_to_message_id"], rows[1]["quoted_message_id"]) == ("NEW3", None)


def test_media_comes_from_the_store(stores, monkeypatch):
    monkeypatch.setattr(whatsapp.requests, "post", lambda *a, **k: pytest.fail("asked the bridge"))
    assert whatsapp.download_media("NEW2", ANN) == str(stores / "media" / "a.jpg")


def test_transcript_is_kept_on_the_message(stores, monkeypatch):
    monkeypatch.setattr(main, "whatsapp_download_media", lambda *a: "/x.ogg")
    monkeypatch.setattr(transcription, "is_audio", lambda p: True)
    monkeypatch.setattr(transcription, "provider_name", lambda: "whisper_cpp")
    monkeypatch.setattr(transcription, "configured_model", lambda p: "m.bin")
    monkeypatch.setattr(transcription, "transcribe_file", lambda *a, **k: "see you")
    assert main.transcribe_audio("NEW5", BEN)["message"] == "Transcribed"
    assert main.transcribe_audio("NEW5", BEN)["message"] == "Transcript already stored"
    assert "see you" in whatsapp.list_messages(chat_jid=BEN, include_context=False)[0]["content"]


@pytest.mark.parametrize("damage", ["missing", "garbage", "old schema"])
def test_archive_still_reads_without_the_store(stores, damage):
    db = stores / "ycloud.db"
    db.unlink()
    if damage == "garbage":
        db.write_bytes(b"not a database" * 100)
    elif damage == "old schema":
        conn = sqlite3.connect(db)
        conn.execute("CREATE TABLE messages (id TEXT)")
        conn.close()
    rows = whatsapp.list_messages(chat_jid=ANN, include_context=False)
    assert [r["id"] for r in rows] == ["OLD2", "OLD1"]


def test_other_archives_are_not_joined(stores, monkeypatch):
    monkeypatch.setattr(whatsapp, "_ARCHIVE_DB_PATH", "/elsewhere.db")
    assert len(whatsapp.list_messages(chat_jid=ANN, include_context=False)) == 2
