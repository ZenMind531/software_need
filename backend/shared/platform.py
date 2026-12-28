"""B 的单机 SQLite 存储。A、D 通过 load/save 更新任务。"""
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, model_validator

ROOT = Path(__file__).resolve().parents[2]
STEPS = ('ingest','index','retrieve','extract','analyze','plan','review','verify')
Text = Annotated[str, Field(min_length=1)]
Id = Annotated[str, Field(min_length=1, max_length=128)]


def uid(prefix):
    return prefix + uuid4().hex


def now():
    return datetime.now(timezone.utc).isoformat()


class Problem(Exception):
    def __init__(self, status, message, request_id=None):
        super().__init__(message)
        self.status = status
        self.request_id = request_id or uid('Q')


class Schema(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, allow_inf_nan=False)

    @model_validator(mode='before')
    @classmethod
    def no_null(cls, data):
        if isinstance(data, dict) and None in data.values():
            raise ValueError('请省略空字段')
        return data


class Source(Schema):
    source_id: Id
    kind: Literal['brief','interview','sheet','image','log','other']
    title: Text
    locator: Text
    version: Id
    owner: Text
    permission: Text
    recorded_at: AwareDatetime
    simulated: Annotated[bool, Field(strict=True)]
    text: Text | None = None
    file_id: Id | None = None
    basis: Text | None = None

    @model_validator(mode='after')
    def content(self):
        if not (self.text or self.file_id):
            raise ValueError('缺少材料')
        return self


class TaskCreate(Schema):
    title: Text
    question: Text
    sources: list[Source] = Field(min_length=1)

    @model_validator(mode='after')
    def unique(self):
        if len({s.source_id for s in self.sources}) != len(self.sources):
            raise ValueError('来源编号重复')
        return self


class State(Schema):
    task_id: Id
    revision: int = Field(ge=0, strict=True)
    status: Literal['ready','running','needs_evidence','needs_answer','needs_review','failed','complete']
    next_step: Literal[*STEPS] | None = None
    pending: Text | None = None
    version: Id | None = None
    issue_id: Id | None = None


class Event(Schema):
    task_id: Id
    event_id: Id = Field(default_factory=lambda: uid('EVT'))
    request_id: Id = Field(default_factory=lambda: uid('Q'))
    step: Literal[*STEPS]
    tool: Text
    at: AwareDatetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    status: Literal['ok','error','paused']
    elapsed_ms: int = Field(ge=0)
    input: dict
    output: dict
    branch: Text | None = None
    model: Text | None = None
    endpoint: Text | None = None
    agent: Text | None = None
    evidence_ids: list[Id] | None = None


@contextmanager
def db():
    path = Path(os.getenv('REQ_DB') or ROOT/'var/platform.sqlite')
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=10)
    try:
        with con:
            yield con
    finally:
        con.close()


def init():
    with db() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, rev INTEGER, body TEXT);
        CREATE TABLE IF NOT EXISTS events(id TEXT PRIMARY KEY, task TEXT, body TEXT);
        CREATE INDEX IF NOT EXISTS by_task ON events(task);
        CREATE TABLE IF NOT EXISTS files(id TEXT PRIMARY KEY, name TEXT, mime TEXT, data BLOB);
        CREATE TABLE IF NOT EXISTS receipts(batch TEXT, rownum INTEGER, copy TEXT, id TEXT,
                                            PRIMARY KEY(batch,rownum));
        """)


def load(task_id):
    with db() as c:
        row = c.execute('SELECT body FROM tasks WHERE id=?',(task_id,)).fetchone()
    if not row:
        raise Problem(404,'找不到任务')
    return json.loads(row[0])


def save(task, expected_revision):
    state = State.model_validate(task['state'])
    TaskCreate.model_validate(task['input'])
    if state.revision != expected_revision:
        raise Problem(409,'修订号不一致')
    updated = {**task, 'state': {**task['state'], 'revision': expected_revision+1}}
    with db() as c:
        result = c.execute('UPDATE tasks SET rev=rev+1,body=? WHERE id=? AND rev=?',
                           (json.dumps(updated),state.task_id,expected_revision))
        if not result.rowcount:
            raise Problem(409,'任务已更新，请刷新后确认')
    return updated


def redact(value):
    if isinstance(value, dict):
        return {k: '***' if re.search(r'password|token|secret|api.?key|authorization|cookie|phone|email|owner|reviewer|姓名|地址',k,re.I)
                else redact(v) for k,v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value]
    if isinstance(value, str):
        for name in ('MODEL_KEY','INTERNAL_TOKEN'):
            if os.getenv(name):
                value = value.replace(os.environ[name],'***')
        return re.sub(r'(?i)bearer\s+\S+|sk-[\w-]+|[\w.+-]+@[\w.-]+|\d{17}[\dX]|1[3-9]\d{9}|(?:密码|姓名|地址|api.?key|token)\s*[:=：]\s*[^，,\s]+','***',value)
    return value


def append_event(event):
    data = Event.model_validate(event).model_dump(mode='json',exclude_none=True)
    load(data['task_id'])
    with db() as c:
        c.execute('INSERT INTO events VALUES(?,?,?)',
                  (data['event_id'],data['task_id'],json.dumps(redact(data))))


def read_file(file_id):
    with db() as c:
        row = c.execute('SELECT name,mime,data FROM files WHERE id=?',(file_id,)).fetchone()
    if not row:
        raise Problem(404,'找不到文件')
    return row
