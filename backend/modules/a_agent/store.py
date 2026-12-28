import sqlite3
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import Lock

from .chunker import Chunk
from .errors import KnowledgeError

DEFAULT_PATH = Path(__file__).parent / "var" / "a_agent_rag.sqlite3"

_SCHEMA = """
BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS indexes (
    seq INTEGER PRIMARY KEY,
    index_id TEXT GENERATED ALWAYS AS (printf('IDX%02d', seq)) STORED UNIQUE,
    task_id TEXT NOT NULL UNIQUE,
    next_ev INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS sources (
    task_id TEXT NOT NULL REFERENCES indexes(task_id),
    source_id TEXT NOT NULL,
    version TEXT NOT NULL,
    digest BLOB NOT NULL,
    PRIMARY KEY (task_id, source_id)
);
CREATE TABLE IF NOT EXISTS chunks (
    task_id TEXT NOT NULL,
    source_id TEXT NOT NULL,
    ev INTEGER NOT NULL,
    locator TEXT NOT NULL,
    quote TEXT NOT NULL,
    PRIMARY KEY (task_id, ev),
    FOREIGN KEY (task_id, source_id) REFERENCES sources ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS by_source ON chunks(task_id, source_id, ev);
COMMIT;
"""


@dataclass(frozen=True)
class Material:
    source_id: str
    version: str
    text: str
    chunks: list[Chunk]


@dataclass(frozen=True)
class Record:
    evidence_id: str
    source_id: str
    source_version: str
    locator: str
    quote: str


class SQLiteStore:
    def __init__(self, path: str | Path):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        try:
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.executescript(_SCHEMA)
        except sqlite3.Error:
            self._db.close()
            raise

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def update(
        self, task_id: str, materials: list[Material], withdraw: list[str]
    ) -> tuple[str, list[str]]:
        with self._lock, self._db as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "INSERT INTO indexes(task_id) VALUES (?) ON CONFLICT(task_id) DO NOTHING",
                (task_id,),
            )
            index_id, next_ev = db.execute(
                "SELECT index_id, next_ev FROM indexes WHERE task_id=?", (task_id,)
            ).fetchone()
            db.executemany(
                "DELETE FROM sources WHERE task_id=? AND source_id=?",
                [(task_id, sid) for sid in withdraw],
            )
            evidence_ids = []
            for item in materials:
                numbers, next_ev = self._upsert(task_id, item, next_ev)
                evidence_ids.extend(f"EV{number:02d}" for number in numbers)
            db.execute("UPDATE indexes SET next_ev=? WHERE task_id=?", (next_ev, task_id))
            return index_id, evidence_ids

    def _upsert(self, task_id: str, item: Material, next_ev: int) -> tuple[list[int], int]:
        db = self._db
        key = (task_id, item.source_id)
        fingerprint = (item.version, sha256(item.text.encode()).digest())
        previous = db.execute(
            "SELECT version, digest FROM sources WHERE task_id=? AND source_id=?", key
        ).fetchone()
        if previous == fingerprint:
            old = db.execute(
                "SELECT ev, quote FROM chunks WHERE task_id=? AND source_id=? ORDER BY ev", key
            ).fetchall()
            # Metadata can change independently. Never attach an old ID to a new quote.
            if [quote for _, quote in old] == [chunk.quote for chunk in item.chunks]:
                db.executemany(
                    "UPDATE chunks SET locator=? WHERE task_id=? AND ev=?",
                    [(chunk.locator, task_id, ev) for (ev, _), chunk in zip(old, item.chunks)],
                )
                return [ev for ev, _ in old], next_ev

        db.execute("DELETE FROM sources WHERE task_id=? AND source_id=?", key)
        db.execute(
            "INSERT INTO sources(task_id, source_id, version, digest) VALUES (?,?,?,?)",
            (*key, *fingerprint),
        )
        numbers = list(range(next_ev, next_ev + len(item.chunks)))
        db.executemany(
            "INSERT INTO chunks(task_id, source_id, ev, locator, quote) VALUES (?,?,?,?,?)",
            [(*key, ev, chunk.locator, chunk.quote) for ev, chunk in zip(numbers, item.chunks)],
        )
        return numbers, next_ev + len(numbers)

    def snapshot(self, task_id: str, index_id: str, request_id: str) -> list[Record]:
        with self._lock, self._db as db:
            db.execute("BEGIN")
            task = db.execute("SELECT index_id FROM indexes WHERE task_id=?", (task_id,)).fetchone()
            if task is None:
                raise KnowledgeError(
                    404, "TASK_NOT_FOUND", "任务没有本地索引", request_id, "task_id"
                )
            if task[0] != index_id:
                if not db.execute("SELECT 1 FROM indexes WHERE index_id=?", (index_id,)).fetchone():
                    raise KnowledgeError(
                        404, "INDEX_NOT_FOUND", "索引不存在", request_id, "index_id"
                    )
                raise KnowledgeError(
                    400, "INDEX_MISMATCH", "索引不属于此任务", request_id, "index_id"
                )
            rows = db.execute(
                """SELECT printf('EV%02d', ev), source_id, version, locator, quote
                   FROM chunks JOIN sources USING (task_id, source_id)
                   JOIN indexes USING (task_id)
                   WHERE task_id=? AND index_id=? ORDER BY ev""",
                (task_id, index_id),
            )
            return [Record(*row) for row in rows]
