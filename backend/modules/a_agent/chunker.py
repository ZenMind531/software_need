import re
from collections.abc import Iterator
from dataclasses import dataclass

from .parser import Document

MAX_CHARS = 320
_BOUNDARY = re.compile(r"[。！？!?；;]|(?<=\.)\s")


@dataclass(frozen=True)
class Chunk:
    locator: str
    quote: str


def _pieces(line: str) -> Iterator[str]:
    start = 0
    while len(line) - start > MAX_CHARS:
        end = start + MAX_CHARS
        # Prefer a complete sentence. A very long sentence still makes progress.
        stops = list(_BOUNDARY.finditer(line, start, end))
        if stops:
            end = stops[-1].end()
        yield line[start:end]
        start = end
    yield line[start:]


def split(document: Document, locator: str) -> list[Chunk]:
    text = document.text
    if not document.tabular and len(text) <= MAX_CHARS:
        return [Chunk(locator, text)]

    chunks = []
    for row, line in enumerate(text.splitlines(), 1):
        for part, quote in enumerate(_pieces(line), 1):
            if not quote.strip():
                continue
            if document.tabular:
                suffix = f"行{row}" + (f"段{part}" if len(line) > MAX_CHARS else "")
            else:
                suffix = f"段{len(chunks) + 1}"
            chunks.append(Chunk(f"{locator}#{suffix}", quote))
    if len(chunks) == 1:
        return [Chunk(locator, chunks[0].quote)]
    return chunks
