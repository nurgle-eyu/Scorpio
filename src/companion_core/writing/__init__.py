"""Creative Writing Studio engines: rewriter, word diff, canon sync, and consistency."""

from companion_core.writing.canon_sync import (
    CanonEntryProposal,
    CanonSyncApplyResult,
    CanonSyncEngine,
    CanonSyncProposalResult,
    heuristic_extract_canon_proposals,
    merge_canon_markdown,
)
from companion_core.writing.consistency import (
    CanonConsistencyChecker,
    ConsistencyIssue,
    ConsistencyReport,
    scan_canon_contradictions,
)
from companion_core.writing.rewriter import (
    CriticIssue,
    CriticReviewReport,
    DiffStats,
    RewriteResult,
    WordDiffSegment,
    WritingRewriter,
    compute_word_diff,
    tokenize_for_diff,
)

__all__ = [
    "CanonConsistencyChecker",
    "CanonEntryProposal",
    "CanonSyncApplyResult",
    "CanonSyncEngine",
    "CanonSyncProposalResult",
    "ConsistencyIssue",
    "ConsistencyReport",
    "CriticIssue",
    "CriticReviewReport",
    "DiffStats",
    "RewriteResult",
    "WordDiffSegment",
    "WritingRewriter",
    "compute_word_diff",
    "heuristic_extract_canon_proposals",
    "merge_canon_markdown",
    "scan_canon_contradictions",
    "tokenize_for_diff",
]
