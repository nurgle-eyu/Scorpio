"""Per-run spending limit for the Phase 1 real-model evaluator (USD)."""

import asyncio
import os
import sqlite3
from collections.abc import Awaitable, Callable
from contextlib import closing
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import TypeVar

T = TypeVar("T")


class RealEvalBudget:
    """Share one instance across all providers, background calls and retries in a run."""

    def __init__(self, run_directory: Path) -> None:
        if os.getenv("COMPANION_REAL_EVAL") != "1":
            raise ValueError("Real evaluation requires COMPANION_REAL_EVAL=1.")
        try:
            limit = Decimal(os.getenv("COMPANION_REAL_EVAL_MAX_USD", ""))
        except InvalidOperation:
            raise ValueError("Set a positive COMPANION_REAL_EVAL_MAX_USD.") from None
        if not limit.is_finite() or limit <= 0:
            raise ValueError("Set a finite positive COMPANION_REAL_EVAL_MAX_USD.")
        self._limit = limit
        self._ledger = run_directory / "budget.sqlite"

    def _reserve(self, maximum_usd: Decimal) -> None:
        # SQLite serializes reservations across workers and retains them after a crash.
        with closing(sqlite3.connect(self._ledger)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS budget (cap TEXT, remaining TEXT)")
            row = db.execute("SELECT cap, remaining FROM budget").fetchone()
            if row is None:
                remaining = self._limit
                db.execute("INSERT INTO budget VALUES (?, ?)", (str(self._limit), str(remaining)))
            else:
                cap, remaining = map(Decimal, row)
                if cap != self._limit:
                    raise ValueError("The budget of an existing evaluation run is fixed.")
            if maximum_usd > remaining:
                raise ValueError("Real evaluation budget exhausted.")
            db.execute("UPDATE budget SET remaining = ?", (str(remaining - maximum_usd),))

    async def dispatch(self, maximum_usd: Decimal, send: Callable[[], Awaitable[T]]) -> T:
        """Reserve the full quoted upper bound before dispatch, even if the response is lost."""
        if not maximum_usd.is_finite() or maximum_usd <= 0:
            raise ValueError("A positive finite upper cost bound is required before dispatch.")
        await asyncio.to_thread(self._reserve, maximum_usd)
        return await send()
