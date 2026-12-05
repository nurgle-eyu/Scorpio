"""VirtualClock abstraction supporting real time and Time-Travel debugging."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _resolve_tz(tz_name: str) -> timezone | ZoneInfo:
    if tz_name.upper() == "UTC":
        return UTC
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        if tz_name in {"Asia/Shanghai", "Asia/Beijing", "CST"}:
            return timezone(timedelta(hours=8))
        return UTC


class VirtualClock:
    """Clock supporting real wall-clock time, offsets, and deterministic frozen times."""

    def __init__(
        self,
        tz_name: str = "Asia/Shanghai",
        *,
        fixed_time: datetime | None = None,
        offset_seconds: float = 0.0,
    ) -> None:
        self._tz = _resolve_tz(tz_name)
        self._fixed_time: datetime | None = (
            self._normalize(fixed_time) if fixed_time is not None else None
        )
        self._offset = timedelta(seconds=offset_seconds)
        self._session_offsets: dict[str, timedelta] = {}
        self._session_fixed: dict[str, datetime] = {}

    def _normalize(self, dt: datetime) -> datetime:
        if dt.tzinfo is None:
            return dt.replace(tzinfo=self._tz)
        return dt.astimezone(self._tz)

    def now(self, session_key: str | None = None) -> datetime:
        """Return current aware datetime for global or specific session."""
        if session_key and session_key in self._session_fixed:
            base = self._session_fixed[session_key]
        elif self._fixed_time is not None:
            base = self._fixed_time
        else:
            base = datetime.now(self._tz)

        extra = (
            self._session_offsets.get(session_key, timedelta(0))
            if session_key
            else timedelta(0)
        )
        return base + self._offset + extra

    def now_iso(self, session_key: str | None = None) -> str:
        """Return ISO-8601 timestamp with local timezone offset."""
        return self.now(session_key).isoformat(timespec="seconds")

    def advance(self, seconds: float, *, session_key: str | None = None) -> datetime:
        """Fast-forward time by the given number of seconds."""
        delta = timedelta(seconds=seconds)
        if session_key is not None:
            self._session_offsets[session_key] = (
                self._session_offsets.get(session_key, timedelta(0)) + delta
            )
        else:
            self._offset += delta
        return self.now(session_key)

    def set_time(self, target: datetime, *, session_key: str | None = None) -> datetime:
        """Pin clock to a specific datetime (resets offset for that scope)."""
        normalized = self._normalize(target)
        if session_key is not None:
            self._session_fixed[session_key] = normalized
            self._session_offsets[session_key] = timedelta(0)
        else:
            self._fixed_time = normalized
            self._offset = timedelta(0)
        return self.now(session_key)

    def reset(self, *, session_key: str | None = None) -> None:
        """Reset virtual time overrides back to wall clock."""
        if session_key is not None:
            self._session_fixed.pop(session_key, None)
            self._session_offsets.pop(session_key, None)
        else:
            self._fixed_time = None
            self._offset = timedelta(0)
            self._session_fixed.clear()
            self._session_offsets.clear()

    @staticmethod
    def elapsed_seconds(previous_iso: str | None, current: datetime) -> float:
        """Compute non-negative elapsed seconds since a previous ISO timestamp."""
        if not previous_iso:
            return 0.0
        prev = datetime.fromisoformat(previous_iso)
        if prev.tzinfo is None:
            prev = prev.replace(tzinfo=current.tzinfo or UTC)
        delta = (current - prev).total_seconds()
        return max(0.0, delta)

    @staticmethod
    def format_elapsed_zh(elapsed_sec: float) -> str:
        """Render a concise human-readable Chinese elapsed-time description."""
        if elapsed_sec < 60:
            return "刚刚"
        minutes = int(elapsed_sec // 60)
        if minutes < 60:
            return f"{minutes} 分钟前"
        hours = int(elapsed_sec // 3600)
        if hours < 24:
            return f"{hours} 小时前"
        days = int(elapsed_sec // 86400)
        return f"{days} 天前"
