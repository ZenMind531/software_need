"""Small-corpus hybrid retrieval. No fitting or normalization across tasks."""

import math
import re
import unicodedata
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import asdict

from .ports import Embedder, Vector
from .schemas import Evidence, Query
from .store import Record

_TOKEN = re.compile(r"[a-z0-9]+(?:[-_/][a-z0-9]+)*|[\u3400-\u9fff]+")
_RANGE = re.compile(r"(?<=\d)\s*[-~～〜–—至到]\s*(?=\d)")
_REFERENCE = re.compile(r"(?:n?fr|br)-\d+")
_INTERVAL = re.compile(r"\d+-\d+")
_REUSE = re.compile(r"复用|已(?:经)?使?用[过于作]|重复使用|重复选用|再次使用")
_MEASURE = re.compile(r"(?:多少|几)个?([字行件页次])")
_CATEGORIES = re.compile(r"(?:分为|分成|有)?哪?几类")
_QUESTION_BREAK = re.compile(
    r"请问|想知道|介绍一下|是否|能否|能不能|会不会|可不可以|可以|可用于|怎么|如何|为什么|"
    r"什么|有?哪些(?:内容|要素)?|哪种|多少|多久|有没有|有无|需要|必须|要求|规定|限制|"
    r"还是|对应|的|吗|呢|是"
)
_CONNECTIVE = re.compile(r"[能会要把将被]")
DEFAULT_THRESHOLD = 0.29


def _normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).lower()
    return _RANGE.sub("-", text).replace("用作", "用于")


def _question(text: str) -> str:
    # Normalize common question forms before removing interrogatives.
    text = _MEASURE.sub(r" \1数 ", _normalize(text))
    text = _CATEGORIES.sub(" 类别 ", text)
    text = _REUSE.sub(" 复用 ", text)
    return _QUESTION_BREAK.sub(" ", text)


def tokenize(text: str) -> list[str]:
    """Bigrams for document statistics and TF-IDF, with intact codes and ranges."""
    text = _normalize(text)
    tokens = []
    for word in _TOKEN.findall(text):
        if word.isascii():
            tokens.append(word)
            if "/" in word:
                tokens.extend(word.split("/"))
        elif len(word) == 1:
            tokens.append(word)
        else:
            tokens.extend(word[i : i + 2] for i in range(len(word) - 1))
    for unit in re.findall(r"\d\s*个?([字行件页次])", text):
        tokens.append(unit + "数")
    if _REUSE.search(text) and "复用" not in tokens:
        tokens.append("复用")
    return tokens


def _unknown_terms(gap: str) -> Iterator[str]:
    # Split modal verbs only in unmatched gaps, never inside known words like 功能.
    for part in _CONNECTIVE.split(gap):
        if len(part) >= 2:
            yield part


def _spans(word: str, vocabulary: set[str], corpus: str) -> Iterator[str]:
    """Longest matches in the active corpus, retaining unsupported attributes."""
    start = pos = 0
    while pos + 1 < len(word):
        if word[pos : pos + 2] not in vocabulary:
            pos += 1
            continue
        yield from _unknown_terms(word[start:pos])
        end = pos + 2
        while end < len(word) and word[pos : end + 1] in corpus:
            end += 1
        yield word[pos:end]
        start = pos = end
    yield from _unknown_terms(word[start:])


def _query_terms(question: str, texts: list[str], docs: list[Counter]) -> set[str]:
    vocabulary = set().union(*docs)
    corpus = "\n".join(texts)
    words = _TOKEN.findall(question)
    terms = set()
    for word in words:
        if word.isascii():
            terms.update(tokenize(word))
        elif len(words) == 1 and len(word) == 1:
            terms.add(word)
        else:
            terms.update(_spans(word, vocabulary, corpus))

    # Add only the actual query phrases to the bigram counts. No global word list.
    for term in terms:
        if not term.isascii() and len(term) != 2:
            for text, doc in zip(texts, docs):
                if count := text.count(term):
                    doc[term] = count
    return terms


def _frequencies(docs: Sequence[Counter]) -> Counter:
    return Counter(term for doc in docs for term in doc)


class TfidfEmbedder:
    def embed(self, texts: Sequence[str]) -> list[Vector]:
        docs = [Counter(tokenize(text)) for text in texts]
        df = _frequencies(docs[:-1])
        return [
            {
                term: (1 + math.log(count)) * (1 + math.log(len(docs) / (1 + df[term])))
                for term, count in doc.items()
            }
            for doc in docs
        ]


def _cosine(a: Vector, b: Vector) -> float:
    dot = sum(value * b.get(key, 0) for key, value in a.items())
    norm = math.sqrt(sum(x * x for x in a.values()) * sum(x * x for x in b.values()))
    if not math.isfinite(dot) or not math.isfinite(norm):
        raise ValueError("无效的向量")
    return max(0.0, min(1.0, dot / norm)) if norm else 0.0


def _bm25(terms: set[str], docs: list[Counter]) -> list[float]:
    n = len(docs)
    df = _frequencies(docs)
    lengths = [doc.total() for doc in docs]
    avg = sum(lengths) / n or 1
    # Keep unmatched query terms in the denominator. Cap their IDF at a singleton's.
    weights = {t: math.log((n + 1) / (max(1, df[t]) + 0.5)) for t in sorted(terms)}
    scale = 1.3 * sum(weights.values())
    k1, b = 1.2, 0.5
    scores = []
    for doc, length in zip(docs, lengths):
        penalty = k1 * (1 - b + b * length / avg)
        raw = sum(
            weight * doc[t] * (k1 + 1) / (doc[t] + penalty)
            for t, weight in weights.items()
            if doc[t]
        )
        scores.append(min(1.0, raw / scale))
    return scores


def retrieve(
    records: list[Record], query: Query, embedder: Embedder, threshold: float
) -> list[Evidence]:
    if not records:
        return []
    question = _question(query.question)
    texts = [_normalize(r.quote) for r in records]
    docs = [Counter(tokenize(text)) for text in texts]
    terms = _query_terms(question, texts, docs)
    if not terms:
        return []
    references = {term for term in terms if _REFERENCE.fullmatch(term)}
    intervals = {term for term in terms if _INTERVAL.fullmatch(term)}
    lexical = _bm25(terms, docs)
    vectors = embedder.embed([r.quote for r in records] + [query.question])
    if len(vectors) != len(records) + 1:
        raise ValueError("向量数与切片数不一致")
    matches = []
    for record, doc, bm25, vector in zip(records, docs, lexical, vectors[:-1], strict=True):
        if references and references.isdisjoint(doc):
            continue
        if intervals and intervals.isdisjoint(doc):
            continue
        matched = len(terms.intersection(doc))
        cosine = _cosine(vector, vectors[-1])
        # A single shared topic cannot establish an unrelated attribute. Independent
        # semantic similarity can still support paraphrases without lexical overlap.
        score = 0.35 * cosine
        if matched >= min(2, len(terms)):
            score += 0.40 * bm25 + 0.25 * matched / len(terms)
        if score >= threshold:
            matches.append(Evidence(**asdict(record), score=round(score, 6)))
    # Stable sort preserves numeric evidence order for ties.
    matches.sort(key=lambda hit: hit.score, reverse=True)
    return matches[: query.top_k]
