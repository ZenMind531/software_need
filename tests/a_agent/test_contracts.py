import json
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker
from pydantic import ValidationError

from backend.modules import a_agent as a

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"
API = yaml.safe_load((CONTRACTS / "openapi.yaml").read_text(encoding="utf-8"))
SCHEMAS = API["components"]["schemas"]
MODELS = [
    a.Source,
    a.Error,
    a.IndexRequest,
    a.IndexResult,
    a.Query,
    a.Evidence,
    a.SearchResult,
    a.ModelIn,
    a.ModelOut,
    a.Event,
    a.Answer,
    a.ExtractIn,
]


def validate(name, body):
    schema = {"components": API["components"], "$ref": f"#/components/schemas/{name}"}
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(body)


@pytest.mark.parametrize(
    "path", sorted((CONTRACTS / "examples").glob("*.json")), ids=lambda p: p.name
)
def test_all_static_examples(path):
    validate(path.name.split(".")[0], json.loads(path.read_text(encoding="utf-8")))


@pytest.mark.parametrize("model", MODELS)
def test_model_against_contract(model, example):
    name = model.__name__
    schema = SCHEMAS[name]
    assert set(model.model_fields) == set(schema["properties"])
    assert {k for k, field in model.model_fields.items() if field.is_required()} == set(
        schema["required"]
    )
    extra = {
        "Source": example("IndexRequest")["sources"][0],
        "Evidence": example("SearchResult")["evidence"][0],
        "Answer": {"issue_id": "I01", "text": "以访谈为准"},
        "Event": dict(
            event_id="E01",
            task_id="T01",
            step="retrieve",
            tool="knowledge.search",
            at="2026-12-28T00:00:00Z",
            status="ok",
            elapsed_ms=0,
            request_id="R01",
            input={},
            output={},
            evidence_ids=["EV01"],
        ),
    }
    payload = extra[name] if name in extra else example(name)
    instance = model.model_validate(payload)
    body = instance.to_dict()
    validate(name, body)
    assert body == instance.model_dump() == json.loads(instance.model_dump_json())
    assert body == {**payload, **({"top_k": 5} if model is a.Query else {})}
    with pytest.raises(ValidationError):
        model.model_validate(dict(payload, unknown=True))
    for key in schema["required"]:
        with pytest.raises(ValidationError):
            model.model_validate({k: v for k, v in payload.items() if k != key})
    for key in schema["properties"]:
        with pytest.raises(ValidationError):
            model.model_validate({**payload, key: None})


@pytest.mark.parametrize(
    "changes",
    [
        {"kind": "pdf"},
        {"version": "1" * 129},
        {"title": ""},
        {"file_id": ""},
        {"simulated": 1},
        {"recorded_at": "2026-02-30T12:01:00Z"},
        {"recorded_at": "2026-02-15T12:01:00"},
        {"recorded_at": "1700000000"},
        {"text": ""},
        {"basis": None},
    ],
)
def test_source_fields(source, changes):
    with pytest.raises(ValidationError):
        a.Source.model_validate({**source(), **changes})


@pytest.mark.parametrize("value", [-0.001, 1.01, float("nan"), True, "0.5"])
def test_scores(example, value):
    with pytest.raises(ValidationError):
        a.Evidence(**dict(example("SearchResult")["evidence"][0], score=value))


def test_real_handoff_and_handlers(service, example, query):
    routes = a.handlers(service)
    assert set(routes) == {"/knowledge/index", "/knowledge/search"}
    for path, handler in routes.items():
        post = API["paths"][path]["post"]
        payload = example("IndexRequest") if path.endswith("/index") else query
        response = handler(payload, request_id="R01").to_dict()
        schema = post["responses"]["200"]["content"]["application/json"]["schema"]
        validate(schema["$ref"].split("/")[-1], response)
    extract = a.ExtractIn(
        task_id=query["task_id"], question=query["question"], evidence=response["evidence"]
    )
    validate("ExtractIn", extract.to_dict())
    assert extract.to_dict()["evidence"] == response["evidence"]
    for event in service.event_sink.events:
        validate("Event", event.to_dict())
    with pytest.raises(a.KnowledgeError) as caught:
        service.search({}, request_id="R02")
    validate("Error", caught.value.to_error().to_dict())
    assert caught.value.error.request_id == "R02"


@pytest.mark.parametrize(
    "model,payload",
    [
        (a.IndexResult, dict(index_id="I", indexed=-1, failed_ids=[])),
        (a.ExtractIn, dict(task_id="T", question="?", evidence=[])),
        (a.ModelOut, dict(request_id="R", model="M", content="", mode="real", elapsed_ms=0)),
        (a.ModelOut, dict(request_id="R", model="M", content="", mode="mock", elapsed_ms=-1)),
    ],
)
def test_extra_constraints(model, payload):
    with pytest.raises(ValidationError):
        model.model_validate(payload)


def test_no_nulls_in_nested_event_json(service, example):
    service.index(example("IndexRequest"))
    (event,) = service.event_sink.events
    event.output["nested"] = {"absent": None, "counts": [0, None, 1]}
    for body in (event.model_dump(), event.to_dict(), json.loads(event.model_dump_json())):
        assert body["output"]["nested"] == {"counts": [0, 1]}
        validate("Event", body)
