"""Click attribution: an impression earns reward 1 only if it's clicked within the window.

This in-memory book is the reference implementation of the rules. The live worker applies the
same rules with a Redis sorted set, and tests run both against the same event sequence.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from enum import Enum


class ClickOutcome(Enum):
    COUNTED = "counted"  # inside the window: reward 1
    LATE = "late"  # after the window closed: logged, no reward
    DUPLICATE = "duplicate"  # this impression was already clicked
    UNKNOWN = "unknown"  # no record of this impression


@dataclass
class Impression:
    id: int | str
    arm: int
    position: str  # "left" or "right"
    served_at: float
    deadline: float
    bucket: str = ""
    user_id: str = ""
    is_bot: bool = True
    clicked_at: float | None = None
    dismissed: bool = False
    closed: bool = False

    @property
    def reward(self) -> int:
        return int(self.clicked_at is not None)


class AttributionBook:
    """Pending impressions ordered by deadline, plus recently closed ones for spotting late clicks."""

    def __init__(self, window: float = 15.0, late_grace: float = 300.0):
        self.window = window
        self.late_grace = late_grace
        self._pending: list[tuple[float, int, int | str]] = []
        self._records: dict[int | str, Impression] = {}
        self._closed: list[tuple[float, int, int | str]] = []
        self._seq = 0

    def add(self, imp: Impression) -> None:
        self._records[imp.id] = imp
        heapq.heappush(self._pending, (imp.deadline, self._seq, imp.id))
        self._seq += 1

    def click(self, imp_id, t: float) -> ClickOutcome:
        imp = self._records.get(imp_id)
        if imp is None:
            return ClickOutcome.UNKNOWN
        if imp.clicked_at is not None:
            return ClickOutcome.DUPLICATE
        if imp.closed or t > imp.deadline:
            return ClickOutcome.LATE
        imp.clicked_at = t
        return ClickOutcome.COUNTED

    def dismiss(self, imp_id, t: float) -> bool:
        """Mark a dismissal. Returns True the first time, False for repeats or unknown ids."""
        imp = self._records.get(imp_id)
        if imp is None or imp.dismissed:
            return False
        imp.dismissed = True
        return True

    def get(self, imp_id) -> Impression | None:
        return self._records.get(imp_id)

    def close_due(self, now: float) -> list[Impression]:
        """Close every impression whose deadline has passed and return them with final rewards."""
        closed = []
        while self._pending and self._pending[0][0] <= now:
            deadline, seq, imp_id = heapq.heappop(self._pending)
            imp = self._records[imp_id]
            imp.closed = True
            closed.append(imp)
            heapq.heappush(self._closed, (deadline + self.late_grace, seq, imp_id))
        while self._closed and self._closed[0][0] <= now:
            _, _, imp_id = heapq.heappop(self._closed)
            self._records.pop(imp_id, None)
        return closed

    @property
    def pending_count(self) -> int:
        return len(self._pending)
