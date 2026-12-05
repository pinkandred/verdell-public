"""Product-facing conversation history. Hermes transcripts stay in the runtime."""

from __future__ import annotations

import time
from dataclasses import dataclass

from ..ids import new_id
from ..storage import Database

_SCHEMA_VERSION = 2
_MIGRATIONS = (
    (1, """
        CREATE TABLE IF NOT EXISTS app_conversations (
          id TEXT PRIMARY KEY,
          project_id TEXT NOT NULL,
          member_id TEXT NOT NULL,
          execution_id TEXT NOT NULL,
          created_at REAL NOT NULL,
          updated_at REAL NOT NULL,
          UNIQUE (project_id, member_id)
        );
        CREATE TABLE IF NOT EXISTS app_messages (
          id TEXT PRIMARY KEY,
          conversation_id TEXT NOT NULL REFERENCES app_conversations(id),
          role TEXT NOT NULL,
          content TEXT NOT NULL,
          created_at REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS app_messages_conv_idx ON app_messages(conversation_id, created_at);
    """),
    # Who said it, when it was not Verdell: a Collective member speaking as themselves in a project's conversation.
    (2, """
        ALTER TABLE app_messages ADD COLUMN author TEXT NOT NULL DEFAULT ''
    """),
)


@dataclass(frozen=True, slots=True)
class Conversation:
    id: str
    project_id: str
    member_id: str
    execution_id: str
    created_at: float
    updated_at: float


@dataclass(frozen=True, slots=True)
class Message:
    id: str
    conversation_id: str
    role: str
    content: str
    created_at: float
    author: str = ""


class ConversationStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        db.migrate("application", _SCHEMA_VERSION, _MIGRATIONS)

    def get(self, conversation_id: str) -> Conversation:
        row = self._db.read_one("SELECT * FROM app_conversations WHERE id = ?", (conversation_id,))
        if row is None:
            raise LookupError(conversation_id)
        return _conversation(row)

    def for_member(self, project_id: str, member_id: str) -> Conversation | None:
        row = self._db.read_one(
            "SELECT * FROM app_conversations WHERE project_id = ? AND member_id = ?",
            (project_id, member_id),
        )
        return _conversation(row) if row else None

    def for_project(self, project_id: str) -> list[Conversation]:
        return [_conversation(row) for row in self._db.read(
            "SELECT * FROM app_conversations WHERE project_id = ? ORDER BY updated_at DESC", (project_id,))]

    def unbound_verdell(self, member_id: str) -> list[Conversation]:
        return [_conversation(row) for row in self._db.read(
            "SELECT * FROM app_conversations WHERE member_id = ? AND project_id NOT LIKE 'prj_%' "
            "ORDER BY updated_at DESC",
            (member_id,))]

    def open(self, *, project_id: str, member_id: str, execution_id: str = "") -> Conversation:
        existing = self.for_member(project_id, member_id)
        if existing:
            if execution_id and execution_id != existing.execution_id:
                with self._db.transaction() as conn:
                    conn.execute(
                        "UPDATE app_conversations SET execution_id = ?, updated_at = ? WHERE id = ?",
                        (execution_id, time.time(), existing.id),
                    )
                return self.get(existing.id)
            return existing
        now = time.time()
        record = Conversation(id=new_id("conversation"), project_id=project_id, member_id=member_id,
                              execution_id=execution_id, created_at=now, updated_at=now)
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_conversations VALUES (?, ?, ?, ?, ?, ?)",
                         (record.id, project_id, member_id, execution_id, now, now))
        return record

    def set_execution(self, conversation_id: str, execution_id: str) -> None:
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_conversations SET execution_id = ?, updated_at = ? WHERE id = ?",
                         (execution_id, time.time(), conversation_id))

    def bind_project(self, conversation_id: str, project_id: str) -> Conversation:
        with self._db.transaction() as conn:
            conn.execute("UPDATE app_conversations SET project_id = ?, updated_at = ? WHERE id = ?",
                         (project_id, time.time(), conversation_id))
        return self.get(conversation_id)

    def add_message(self, conversation_id: str, role: str, content: str, *, author: str = "") -> Message:
        message = Message(id=new_id("message"), conversation_id=conversation_id, role=role,
                          content=content, created_at=time.time(), author=author)
        with self._db.transaction() as conn:
            conn.execute("INSERT INTO app_messages (id, conversation_id, role, content, created_at, author) "
                         "VALUES (?, ?, ?, ?, ?, ?)",
                         (message.id, conversation_id, role, content, message.created_at, author))
            conn.execute("UPDATE app_conversations SET updated_at = ? WHERE id = ?",
                         (message.created_at, conversation_id))
        return message

    def messages(self, conversation_id: str) -> list[Message]:
        return [Message(id=row["id"], conversation_id=row["conversation_id"], role=row["role"],
                        content=row["content"], created_at=row["created_at"],
                        author=row["author"] if "author" in row.keys() else "")
                for row in self._db.read(
                    "SELECT * FROM app_messages WHERE conversation_id = ? ORDER BY created_at",
                    (conversation_id,))]


def _conversation(row) -> Conversation:
    return Conversation(id=row["id"], project_id=row["project_id"], member_id=row["member_id"],
                        execution_id=row["execution_id"], created_at=row["created_at"],
                        updated_at=row["updated_at"])
