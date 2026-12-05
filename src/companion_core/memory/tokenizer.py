"""Chinese Jieba tokenizer with dynamic custom dictionary for SQLite FTS5."""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

import jieba

# Suppress verbose default stdout logging from jieba initialization.
jieba.setLogLevel(logging.WARNING)

_PUNCT_OR_SPACE_RE = re.compile(r"^[\W_]+$", re.UNICODE)
_STOPWORDS = frozenset(
    {
        "的",
        "了",
        "吗",
        "呢",
        "吧",
        "啊",
        "呀",
        "哦",
        "嗯",
        "我",
        "你",
        "他",
        "她",
        "它",
        "们",
        "是",
        "在",
        "有",
        "和",
        "与",
        "就",
        "都",
        "也",
        "很",
        "还",
        "个",
        "这",
        "那",
        "什么",
        "怎么",
        "一下",
        "那个",
        "这个",
    }
)


_BASE_FREQ: dict[str, int] | None = None
_BASE_TOTAL: int = 0


def _clone_base_tokenizer() -> jieba.Tokenizer:
    """Create an isolated jieba.Tokenizer by cloning the once-loaded base frequency dict."""
    global _BASE_FREQ, _BASE_TOTAL
    if _BASE_FREQ is None:
        base = jieba.Tokenizer()
        base.initialize()
        _BASE_FREQ = dict(base.FREQ)
        _BASE_TOTAL = base.total
    tok = jieba.Tokenizer()
    tok.FREQ = dict(_BASE_FREQ)
    tok.total = _BASE_TOTAL
    tok.initialized = True
    return tok


class ChineseTokenizer:
    """Segments Chinese/English mixed text for FTS5 indexing and query matching."""

    def __init__(self, custom_terms: Iterable[str] = ()) -> None:
        self._tokenizer = _clone_base_tokenizer()
        self._custom_terms: set[str] = set()
        if custom_terms:
            self.add_terms(custom_terms)

    def add_terms(self, terms: Iterable[str]) -> None:
        """Register custom nicknames, character names, and memes into this tokenizer."""
        for term in terms:
            cleaned = term.strip()
            if len(cleaned) >= 2:
                self._custom_terms.add(cleaned)
                self._tokenizer.add_word(cleaned, freq=100000)

    @property
    def custom_terms(self) -> set[str]:
        return set(self._custom_terms)

    def segment_for_index(self, text: str) -> str:
        """Segment document text into whitespace-delimited tokens suitable for FTS5 unicode61."""
        tokens: list[str] = []
        seen_raw_positions: list[str] = []
        for token in self._tokenizer.cut_for_search(text):
            cleaned = token.strip().lower()
            if not cleaned or _PUNCT_OR_SPACE_RE.match(cleaned):
                continue
            seen_raw_positions.append(cleaned)

        # Ensure registered custom terms appear verbatim even if cut_for_search split them.
        lower_text = text.lower()
        for custom in self._custom_terms:
            c_low = custom.lower()
            if c_low in lower_text and c_low not in seen_raw_positions:
                tokens.append(c_low)

        tokens.extend(seen_raw_positions)
        return " ".join(tokens)

    def tokenize_query(self, query: str) -> list[str]:
        """Extract clean search tokens from a user query."""
        raw_tokens: list[str] = []
        lower_query = query.lower()
        for custom in self._custom_terms:
            c_low = custom.lower()
            if c_low in lower_query:
                raw_tokens.append(c_low)

        for token in self._tokenizer.lcut(query):
            cleaned = token.strip().lower()
            if not cleaned or _PUNCT_OR_SPACE_RE.match(cleaned):
                continue
            raw_tokens.append(cleaned)

        deduped: list[str] = []
        seen: set[str] = set()
        for tok in raw_tokens:
            if tok not in seen:
                seen.add(tok)
                deduped.append(tok)

        filtered = [t for t in deduped if t not in _STOPWORDS]
        return filtered if filtered else deduped

    def build_fts_query(self, query: str) -> str:
        """Build a syntax-safe SQLite FTS5 MATCH expression."""
        tokens = self.tokenize_query(query)
        if not tokens:
            return ""
        escaped = ['"' + tok.replace('"', '""') + '"' for tok in tokens[:24]]
        return " OR ".join(escaped)
