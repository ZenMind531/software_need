import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from .errors import KnowledgeError, unavailable
from .ports import FileReader
from .schemas import Source

Decoder = Callable[[bytes | str], str]
TEXT_TYPES = {
    "text/plain",
    "text/markdown",
    "text/x-markdown",
    "text/csv",
    "application/csv",
    "text/tab-separated-values",
    "application/json",
    "text/json",
}


@dataclass(frozen=True)
class Document:
    text: str
    tabular: bool


def parse(
    source: Source, reader: FileReader, decoders: Mapping[str, Decoder], *, request_id: str
) -> Document | None:
    tabular = source.kind == "sheet"
    text = source.text
    if text is None:
        # Abort before the write transaction if the file service is unreachable.
        try:
            file = reader.read(source.file_id)
        except (KeyError, FileNotFoundError, ValueError, NotImplementedError):
            return None
        except KnowledgeError as exc:
            if exc.status_code == 503:
                raise unavailable(request_id, "文件服务") from None
            return None
        except OSError:
            # Includes TimeoutError, ConnectionError and socket resolution failures.
            raise unavailable(request_id, "文件服务") from None

        # Unsupported formats and decoder failures are local to this material.
        try:
            mime = file.media_type.partition(";")[0].strip().lower()
            if mime in decoders:
                text = decoders[mime](file.content)
            elif mime in TEXT_TYPES:
                data = file.content
                text = data.decode("utf-8-sig") if isinstance(data, bytes) else data
                if mime.endswith("json"):
                    json.loads(text)  # Validate without reformatting the original.
            else:
                return None
            tabular |= mime.endswith(("csv", "tab-separated-values"))
        except Exception:
            return None
    if not isinstance(text, str) or not text.strip():
        return None
    return Document(text, tabular)
