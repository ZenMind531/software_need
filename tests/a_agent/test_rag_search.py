from datetime import datetime

import pytest

from backend.modules.a_agent import (
    KnowledgeError,
    KnowledgeService,
    MemoryEventSink,
    MockModelGateway,
    ModelIn,
    ModelOut,
)


@pytest.fixture
def rules(service, source):
    corpus = {
        "pick": "颜色图不得选择已用于主图的图片，优先选择下面或者侧面的人物图。",
        "types": "图片类别包括 yz（主图）、yc（颜色图）、ya（细节图）、yk（吊牌图）等。",
        "copy": "商品文案字数必须控制在50-65字之间，不得出现虚假夸大或绝对化违禁词。",
        "sheet": "同一批次Excel样表中存在重复面料时，必须保留每一行记录，不得自动合并或去重。",
        "files": "预览操作不写入本地文件。确认后执行重命名，仅生成副本，且重复执行不得覆盖已有文件。",
        "nfr": "非功能需求必须包含性能条件、指标、阈值、测试方法和依据。",
    }
    service.index(dict(task_id="T01", sources=[source(k, v) for k, v in corpus.items()]))
    return corpus


@pytest.mark.parametrize(
    "question,expected",
    [
        ("图片类别有哪些？", "types"),
        ("文案字数限制是多少？", "copy"),
        ("文案里能写违禁词吗？", "copy"),
        ("预览会不会写入文件？", "files"),
        ("重复面料的行要合并还是保留？", "sheet"),
        ("非功能需求需要包含哪些内容？", "nfr"),
        ("主图已经用过的图能当颜色图吗？", "pick"),
        ("吊牌图对应什么编码类别？", "types"),
        ("重命名重复执行会覆盖原文件吗？", "files"),
        ("文案字数有限制吗？", "copy"),
        ("请问图片的类别都有哪些？", "types"),
        ("非功能需求有哪些要素？", "nfr"),
        ("请问重复面料是否需要合并行？", "sheet"),
        ("预览阶段会不会写文件？", "files"),
        ("请问图片都分为哪几类？", "types"),
        ("主图能用作颜色图吗？", "pick"),
        ("商品文案最多允许多少个字？", "copy"),
    ],
)
def test_chinese_rules_rank_first(service, query, rules, question, expected):
    result = service.search(dict(query, question=question))
    assert not result.missing
    first = result.evidence[0]
    assert first.source_id == expected
    assert first.quote == rules[expected]


@pytest.mark.parametrize(
    "question",
    [
        "主图怎么定价？",
        "颜色图的退款政策？",
        "FR-02 主图",
        "文案100-150字",
        "七天无理由退货邮费谁出？",
        "仓库发货时效是多久？",
        "非功能需求的预算是多少？",
        "重复面料怎么定价？",
    ],
)
def test_chinese_rules_missing(service, query, rules, question):
    result = service.search(dict(query, question=question))
    assert result.missing and not result.evidence
    assert result.follow_up and "answer" not in result.to_dict()


def test_unknown_topics_are_derived_from_current_corpus(service, source, query):
    service.index(
        dict(
            task_id="T01",
            sources=[
                source("layouts", "展厅开放时间以预约页面为准。"),
                source("bookings", "展厅预约取消后，系统自动释放名额。"),
                source("waitlist", "候补名单仅在开放时间内更新。"),
            ],
        )
    )
    result = service.search(dict(query, question="请问取消预约会不会释放名额？"))
    assert result.evidence[0].source_id == "bookings"
    assert service.search(dict(query, question="候补名单的收费标准是什么？")).missing


@pytest.mark.parametrize("written", ["50-65", "50 ~ 65", "50 到 65", "５０～６５", "50至65"])
@pytest.mark.parametrize("asked", ["50-65", "50~65", "50到65"])
def test_range_equivalence(service, query, source, written, asked):
    text = f"文案字数须在 {written} 字之间"
    service.index(
        dict(task_id="T01", sources=[source("other", "文案仅允许20-40字。"), source("copy", text)])
    )
    result = service.search(dict(query, question=f"文案必须是{asked}字吗？"))
    assert not result.missing
    assert [(e.source_id, e.quote) for e in result.evidence] == [("copy", text)]
    for invalid in ["100~150", "50 到 66", "49-65"]:
        assert service.search(dict(query, question=f"文案必须是{invalid}字吗？")).missing


def test_identifier_and_interval_must_match_same_source(service, source, query):
    service.index(
        dict(
            task_id="T01",
            sources=[
                source("one", "FR-01 文案字数为 50 至 65 字。"),
                source("two", "FR-02 文案字数为 100 到 150 字。"),
            ],
        )
    )
    result = service.search(dict(query, question="FR-01 文案必须是50~65字吗？"))
    assert [hit.source_id for hit in result.evidence] == ["one"]
    assert service.search(dict(query, question="FR-02 文案必须是50~65字吗？")).missing


def test_example_and_weak_matches(service, example, query, source):
    service.index(example("IndexRequest"))
    found = service.search(query)
    assert not found.missing and "answer" not in found.to_dict()
    expected = example("SearchResult")["evidence"][0]
    assert found.evidence[0].to_dict() == {**expected, "score": found.evidence[0].score}
    for question in ["主图怎么定价？", "颜色图的退款政策？", "跨境物流需要几天？", "   ", "???"]:
        result = service.search(dict(query, question=question))
        assert result.missing and result.evidence == []
        assert "answer" not in result.model_dump()
        assert "补充" in result.follow_up
    service.index(
        dict(
            task_id="T01",
            sources=[
                source("S02", "颜色图背景要透明。"),
                source("S03", "主图分辨率大于800像素。"),
                source("S04", "颜色图不能复用主图。"),
                source("S05", "文案限50-65字。"),
            ],
        )
    )
    hits = service.search(query).evidence
    assert [e.source_id for e in hits] == ["S04", "S01"]


def test_top_k_stable_score_order(service, query, source):
    sources = [source(str(i), "面料为纯棉。" + "备注。" * i) for i in range(10)]
    service.index(dict(task_id="T01", sources=sources))
    question = dict(query, question="面料")
    hits = service.search(dict(question, top_k=50)).evidence
    assert len(hits) == 10
    assert hits[0].source_id == "0"
    assert service.search(question).evidence == hits[:5]
    assert service.search(dict(question, top_k=2)).evidence == hits[:2]
    assert service.search(dict(question, top_k=1)).evidence == hits[:1]
    assert all(0 <= item.score <= 1 for item in hits)
    assert hits == sorted(hits, key=lambda item: item.score, reverse=True)


@pytest.mark.parametrize(
    "term,sid",
    [
        ("yz/yc", "tag"),
        ("yc", "tag"),
        ("YZ", "tag"),
        ("FR-01", "req"),
        ("fr-01", "req"),
        ("50-65字", "copy"),
        ("文案字数要求", "copy"),
        ("面料", "cloth"),
    ],
)
def test_tokens_and_identifiers(service, source, query, term, sid):
    service.index(
        dict(
            task_id="T01",
            sources=[
                source("tag", "图片分类为 yz/yc。"),
                source("req", "FR-01 颜色图规则。"),
                source("copy", "商品文案限制为50-65字。"),
                source("cloth", "面料为棉。"),
            ],
        )
    )
    assert service.search(dict(query, question=term)).evidence[0].source_id == sid
    assert service.search(dict(query, question="FR-02")).missing


def test_long_text_exact_substrings_and_locators(service, source, query):
    text = "  访谈，保留  空格！\r\n" + "面料确认为棉。" * 86 + "\n" + "拉链" * 202
    result = service.index(dict(task_id="T01", sources=[source(text=text, locator="访谈 1")]))
    assert result.indexed == 1
    chunks = service.store.snapshot("T01", "IDX01", "R")
    assert len(chunks) > 3
    assert "".join(c.quote for c in chunks) == "".join(text.splitlines())
    for i, chunk in enumerate(chunks, 1):
        assert chunk.quote in text and len(chunk.quote) <= 320
        assert chunk.locator == f"访谈 1#段{i}"
        assert chunk.source_id == "S01" and chunk.source_version == "v1"
        assert chunk.evidence_id == f"EV{i:02d}"
    assert all(hit.quote in text for hit in service.search(dict(query, question="面料")).evidence)


@pytest.mark.parametrize(
    "changes,code",
    [
        ({"top_k": 0}, 422),
        ({"top_k": 51}, 422),
        ({"top_k": True}, 422),
        ({"top_k": "2"}, 422),
        ({"top_k": 1.5}, 422),
        ({"question": ""}, 422),
        ({"task_id": "T" * 129}, 422),
        ({"task_id": None}, 422),
        ({"index_id": "IDX02"}, 400),
        ({"task_id": "T02"}, 400),
        ({"index_id": "IDX99"}, 404),
        ({"task_id": "T99"}, 404),
    ],
)
def test_isolation_and_validation(service, query, source, changes, code):
    service.index(dict(task_id="T01", sources=[source()]))
    other = service.index(dict(task_id="T02", sources=[source(text="面料。")]))
    assert service.search(dict(query, task_id="T02", index_id=other.index_id)).missing
    with pytest.raises(KnowledgeError) as caught:
        service.search(dict(query, **changes), request_id="R01")
    assert caught.value.status_code == code
    assert caught.value.error.request_id == "R01"
    assert caught.value.error.retryable is False


def test_task_lookup_and_failure(example):
    def lookup(task):
        if task == "T02":
            raise TimeoutError()
        return False

    with KnowledgeService(":memory:", task_exists=lookup) as service:
        for task, status in [("T01", 404), ("T02", 503)]:
            with pytest.raises(KnowledgeError) as caught:
                service.index(dict(example("IndexRequest"), task_id=task))
            assert caught.value.status_code == status
            assert caught.value.error.retryable == (status == 503)


class Gateway:
    def __init__(self, content):
        self.calls = []
        self.content = content

    def invoke(self, request):
        self.calls.append(request)
        if self.content is None:
            raise TimeoutError("private")
        return ModelOut(
            request_id="RM", model="local", mode="mock", elapsed_ms=4, content=self.content
        )


@pytest.mark.parametrize("content", ["颜色图不得选择已用于主图的图片", "无依据的答案", ""])
def test_model_grounding_and_gap_skip(example, query, content):
    gateway = Gateway(content)
    with KnowledgeService(":memory:", model_gateway=gateway) as service:
        service.index(example("IndexRequest"))
        gap = service.search(dict(query, question="海外邮费"))
        assert gap.missing and not gateway.calls and "answer" not in gap.to_dict()
        assert service.event_sink.events[-1].branch == "missing"
        result = service.search(query)
        (request,) = gateway.calls
        assert isinstance(request, ModelIn) and request.agent == "A"
        assert request.evidence == result.evidence and query["question"] in request.prompt
        assert result.answer in result.evidence[0].quote
        assert service.event_sink.events[-1].branch == "mock"


def test_events_allowlist_and_mock(source, query):
    sink = MemoryEventSink()
    gateway = MockModelGateway()
    assert gateway.invoke(ModelIn(task_id="T", agent="A", prompt="?")).mode == "mock"
    secret = "api_key=private_key token=private_token password=pwd 13800138000 test@example.com"
    with KnowledgeService(":memory:", model_gateway=gateway, event_sink=sink) as service:
        service.index(
            dict(
                task_id="T01",
                sources=[
                    source(
                        text="颜色图不能复用主图。" + secret,
                        owner="私密姓名",
                        title=secret,
                        locator=secret,
                    )
                ],
            ),
            request_id="R1",
            event_id="E1",
        )
        answer = service.search(query, request_id="R2", event_id="E2")
        assert answer.answer == answer.evidence[0].quote
        service.search(
            dict(query, question=secret), request_id="13800138000", event_id="test@example.com"
        )
        with pytest.raises(KnowledgeError):
            service.search(dict(query, index_id="token=private_token"))
    index, search, sensitive, error = sink.events
    assert index.evidence_ids == search.evidence_ids == ["EV01"]
    assert index.step == "index" and index.tool == "knowledge.index"
    assert search.step == "retrieve" and search.tool == "knowledge.search"
    assert search.event_id == "E2" and search.request_id == "R2"
    assert search.status == "ok" and search.branch == "mock"
    assert sensitive.request_id == sensitive.event_id == "[REDACTED]"
    assert error.status == "error"
    for event in sink.events:
        assert datetime.fromisoformat(event.at).utcoffset() is not None
        assert event.elapsed_ms >= 0 and event.input and event.output
        for token in [*secret.split(), "private_key", "private_token", "pwd", "私密姓名", "颜色图"]:
            assert token not in event.model_dump_json()


class Semantic:
    def embed(self, texts):
        return [{0: 1.0} for text in texts]


class Unavailable:
    def embed(self, texts):
        raise TimeoutError("private")


def test_injected_vectors_threshold_and_failures(example, query):
    with KnowledgeService(":memory:", embedder=Semantic()) as service:
        service.index(example("IndexRequest"))
        assert not service.search(dict(query, question="商品配色示意")).missing
    with KnowledgeService(":memory:", threshold=0.99) as service:
        service.index(example("IndexRequest"))
        assert service.search(query).missing
    for ports in [{"embedder": Unavailable()}, {"model_gateway": Gateway(None)}]:
        with KnowledgeService(":memory:", **ports) as service:
            service.index(example("IndexRequest"))
            with pytest.raises(KnowledgeError) as caught:
                service.search(query, request_id="R01")
            assert caught.value.status_code == 503 and caught.value.error.retryable
            assert "private" not in caught.value.error.model_dump_json()
            assert service.event_sink.events[-1].status == "error"


def test_partial_topics_numbers_and_single_character(service, source, query):
    service.index(
        dict(
            task_id="T01",
            sources=[
                source("A", "主图"),
                source("B", "颜色图"),
                source("C", "文案50-65字。"),
                source("D", "FR-01 主图"),
                source("E", "棉质外套。"),
            ],
        )
    )
    for question in ["主图怎么定价？", "颜色图怎么定价？", "FR-02 主图", "文案100-150字"]:
        assert service.search(dict(query, question=question)).missing
    assert service.search(dict(query, question="棉")).evidence[0].source_id == "E"


@pytest.mark.parametrize(
    "answer,accepted", [("可复用主图。", False), ("颜色图不可复用主图。", True)]
)
def test_model_cannot_strip_negation(source, query, answer, accepted):
    text = "颜色图不可复用主图。首选侧面。"
    with KnowledgeService(":memory:", model_gateway=Gateway(answer)) as service:
        service.index(dict(task_id="T01", sources=[source(text=text)]))
        assert service.search(query).answer == (answer if accepted else text)


def test_invalid_payload_is_logged_without_input(service, query):
    with pytest.raises(KnowledgeError) as caught:
        service.search(dict(query, task_id="TASK-01", top_k="invalid"), request_id="R01")
    assert caught.value.status_code == 422
    (event,) = service.event_sink.events
    assert event.task_id == "TASK-01" and event.status == "error" and event.input == {}
    assert "invalid" not in event.model_dump_json()


def test_log_failure_after_commit_does_not_request_a_retry(example, query, caplog):
    class BrokenSink:
        def append_event(self, event):
            raise TimeoutError("private")

    with KnowledgeService(":memory:", event_sink=BrokenSink()) as service:
        assert service.index(example("IndexRequest")).indexed == 1
        assert not service.search(query).missing
    assert "事件写入失败" in caplog.text and "private" not in caplog.text
