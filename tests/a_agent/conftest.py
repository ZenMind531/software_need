import json
from pathlib import Path

import pytest

from backend.modules.a_agent import KnowledgeService

CONTRACTS = Path(__file__).resolve().parents[2] / "contracts"


@pytest.fixture
def example():
    def read(name):
        return json.loads((CONTRACTS / "examples" / f"{name}.json").read_text(encoding="utf-8"))

    return read


@pytest.fixture
def source(example):
    def make(sid="S01", text=None, **metadata):
        data = example("IndexRequest")["sources"][0]
        data.update(source_id=sid, **metadata)
        if text is not None:
            data["text"] = text
        elif "file_id" in metadata:
            del data["text"]
        return data

    return make


@pytest.fixture
def service():
    with KnowledgeService(":memory:") as instance:
        yield instance


@pytest.fixture
def query(example):
    return example("Query")
