import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.modules.a_agent import (
    FileContent,
    IndexRequest,
    KnowledgeError,
    KnowledgeService,
    MemoryFileReader,
    Query,
)


def test_stable_ids_reopen_supplement_replace_withdraw(tmp_path, source, query, example):
    path = tmp_path / "nested" / "rag.sqlite3"
    initial = IndexRequest.model_validate(example("IndexRequest"))
    with KnowledgeService(path) as service:
        assert service.index(initial).to_dict() == example("IndexResult")
        assert service.search(Query(**query)).evidence[0].evidence_id == "EV01"

    with KnowledgeService(path) as service:

        def update(*sources, withdraw=None):
            payload = dict(task_id="T01", sources=list(sources), withdraw_ids=withdraw or [])
            result = service.index(payload)
            assert result.index_id == "IDX01" and result.indexed == len(sources)

        def hit(question):
            return service.search(dict(query, question=question)).evidence[0]

        update(source(locator="更新后的位置"))
        assert hit("颜色图").locator == "更新后的位置"
        extra = source("S02", "面料采用纯棉。")
        update(extra)
        assert hit("颜色图").evidence_id == "EV01"
        assert hit("面料").evidence_id == "EV02"
        update(source(version="v2"))
        assert hit("颜色图").evidence_id == "EV03"
        assert hit("颜色图").source_version == "v2"
        update(source(text="尺码采用厘米。", version="v2"))
        assert hit("尺码").evidence_id == "EV04"
        assert service.search(query).missing
        update(extra, withdraw=["S01"])
        assert service.search(dict(query, question="尺码")).missing
        assert hit("面料").evidence_id == "EV02"
        update(source())
        assert hit("颜色图").evidence_id == "EV05"


@pytest.mark.parametrize(
    "case,expected",
    [
        ("empty", 422),
        ("duplicate", 400),
        ("overlap", 400),
        ("no_content", 422),
        ("extra", 422),
        ("missing", 422),
        ("bad_withdraw", 422),
    ],
)
def test_index_errors(service, source, case, expected):
    payload = dict(task_id="T01", sources=[source()])
    if case == "empty":
        payload["sources"] = []
    elif case == "duplicate":
        payload["sources"].append(source(version="v2"))
    elif case == "overlap":
        payload["withdraw_ids"] = ["S01"]
    elif case == "no_content":
        del payload["sources"][0]["text"]
    elif case == "extra":
        payload["sources"][0]["key"] = "private"
    elif case == "missing":
        del payload["task_id"]
    elif case == "bad_withdraw":
        payload["withdraw_ids"] = [""]
    with pytest.raises(KnowledgeError) as caught:
        service.index(payload, request_id="R01")
    assert caught.value.status_code == expected
    assert caught.value.error.request_id == "R01"
    assert caught.value.error.field
    assert service.index(dict(task_id="T02", sources=[source()])).index_id == "IDX01"


def test_file_parsing_partial_failure_and_priority(source, query):
    raw_json = '{ "文案": "保留  空格" }'
    csv = "商品,面料\r\n卫衣,纯棉\r\n衬衣,纯棉"
    reader = MemoryFileReader(
        {
            "md": FileContent(
                "## 原文\n颜色图不可复用主图。".encode(), "text/markdown; charset=utf-8"
            ),
            "csv": FileContent(csv.encode("utf-8-sig"), "text/csv"),
            "json": FileContent(raw_json, "application/json"),
            "txt": FileContent("衣长须注明。".encode(), "text/plain"),
            "bad": FileContent(b"\xff", "text/plain"),
            "image": FileContent(b"test", "image/png"),
            "broken": FileContent("{", "application/json"),
            "xls": FileContent(b"binary", "application/x-example"),
        }
    )
    files = [source(key, file_id=key) for key in [*reader.files, "absent"]]
    files.extend([source("blank", " \t\n"), source("inline", "拉链款", file_id="absent")])
    with KnowledgeService(
        ":memory:", file_reader=reader, decoders={"application/x-example": lambda _: "样表扩展"}
    ) as service:
        result = service.index(dict(task_id="T01", sources=files))
        assert result.indexed == 6
        assert result.failed_ids == ["bad", "image", "broken", "absent", "blank"]
        for question, expected in [
            ("文案", raw_json),
            ("拉链", "拉链款"),
            ("衣长", "衣长须注明。"),
            ("样表", "样表扩展"),
            ("颜色图", "## 原文\n颜色图不可复用主图。"),
        ]:
            assert service.search(dict(query, question=question)).evidence[0].quote == expected
        rows = service.search(dict(query, question="纯棉")).evidence
        assert [e.quote for e in rows] == csv.splitlines()[1:]
        assert [e.locator.split("#")[-1] for e in rows] == ["行2", "行3"]
        assert rows[0].evidence_id != rows[1].evidence_id


def test_failed_replacement_preserves_old_version_and_empty_index(service, source, query):
    bad = source(file_id="no-file", version="v2")
    result = service.index(dict(task_id="T01", sources=[bad]))
    assert result.indexed == 0 and result.failed_ids == ["S01"]
    assert service.search(query).missing
    service.index(dict(task_id="T01", sources=[source()]))
    service.index(dict(task_id="T01", sources=[bad]))
    assert service.search(query).evidence[0].source_version == "v1"
    service.index(dict(task_id="T01", sources=[source("bad", " ")], withdraw_ids=["S01"]))
    assert service.search(query).missing


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError("private"),
        ConnectionError("private"),
        OSError("private"),
        KnowledgeError(503, "UPSTREAM", "private", "upstream-request"),
    ],
)
def test_reader_unavailable_aborts_batch(source, query, error):
    class FailingReader:
        def read(self, file_id):
            raise error

    with KnowledgeService(":memory:", file_reader=FailingReader()) as service:
        service.index(dict(task_id="T01", sources=[source()]))
        batch = dict(
            task_id="T01",
            withdraw_ids=["S01"],
            sources=[source("new", "纯棉面料"), source("remote", file_id="F1")],
        )
        with pytest.raises(KnowledgeError) as caught:
            service.index(batch, request_id="R02")
        assert caught.value.status_code == 503
        body = caught.value.to_error()
        assert body.code == "UNAVAILABLE" and body.retryable is True and body.request_id == "R02"
        event = service.event_sink.events[-1]
        assert event.status == "error" and event.output == {"error": "UNAVAILABLE"}
        assert "private" not in event.model_dump_json() + body.model_dump_json()
        assert service.search(query).evidence[0].evidence_id == "EV01"
        assert service.search(dict(query, question="面料")).missing
        service.index(dict(task_id="T01", sources=[source("after", "尺码")]))
        assert service.search(dict(query, question="尺码")).evidence[0].evidence_id == "EV02"


@pytest.mark.parametrize("error", [KeyError("missing"), FileNotFoundError("missing")])
def test_reader_missing_is_partial_success(source, error):
    class MissingReader:
        def read(self, file_id):
            raise error

    with KnowledgeService(":memory:", file_reader=MissingReader()) as service:
        result = service.index(
            dict(task_id="T01", sources=[source(), source("missing", file_id="F1")])
        )
        assert result.indexed == 1 and result.failed_ids == ["missing"]


def test_mid_transaction_sql_failure_rolls_back_withdraw_replace_and_ids(tmp_path, source, query):
    path = tmp_path / "rag.db"
    with KnowledgeService(path) as service:
        service.index(dict(task_id="T01", sources=[source(), source("S02", "面料为棉。")]))
        db = sqlite3.connect(path)
        try:
            db.execute("""CREATE TRIGGER fail_insert BEFORE INSERT ON chunks
                          WHEN NEW.source_id='bad' BEGIN SELECT RAISE(ABORT, 'test'); END""")
            with pytest.raises(KnowledgeError) as caught:
                service.index(
                    dict(
                        task_id="T01",
                        withdraw_ids=["S01"],
                        sources=[source("S02", "尺码", version="v2"), source("bad")],
                    )
                )
            assert caught.value.status_code == 503 and caught.value.error.retryable
            assert service.event_sink.events[-1].status == "error"
            assert service.search(query).evidence[0].evidence_id == "EV01"
            old = service.search(dict(query, question="面料")).evidence[0]
            assert old.evidence_id == "EV02" and old.source_version == "v1"
            service.index(dict(task_id="T01", sources=[source("S03", "尺码")]))
            assert service.search(dict(query, question="尺码")).evidence[0].evidence_id == "EV03"
        finally:
            db.close()


def test_concurrent_writers_do_not_reuse_numbers(tmp_path, source, query):
    path = tmp_path / "rag.db"
    with KnowledgeService(path) as first, KnowledgeService(path) as second:

        def put(i):
            service = first if i % 2 else second
            return service.index(dict(task_id="T01", sources=[source(str(i), "面料")])).index_id

        with ThreadPoolExecutor(max_workers=4) as pool:
            assert set(pool.map(put, range(12))) == {"IDX01"}
        hits = first.search(dict(query, question="面料", top_k=50)).evidence
        assert [e.evidence_id for e in hits] == [f"EV{i:02d}" for i in range(1, 13)]
