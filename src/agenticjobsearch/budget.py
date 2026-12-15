"""A monthly spending cap for Claude calls, kept in a small JSON ledger."""

from __future__ import annotations

import json
import threading
from datetime import date
from pathlib import Path


class BudgetExceeded(RuntimeError):
    pass


class Budget:
    """Tracks what this tool has spent on Claude this calendar month.

    `allow(estimate)` says whether one more call fits under the cap; `charge(cost)` records the
    real cost from the API's token counts. The cap is checked before every call, so a run stops
    instead of going over. Set a spend limit in the Anthropic Console too, as a backstop.
    """

    def __init__(self, path: Path, monthly_limit: float, month: str | None = None):
        self.path = Path(path)
        self.limit = monthly_limit
        self.month = month or date.today().strftime("%Y-%m")
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.run_spent = 0.0
        self._lock = threading.Lock()

    @property
    def spent(self) -> float:
        return float(self.data.get(self.month, 0.0))

    @property
    def remaining(self) -> float:
        return max(0.0, self.limit - self.spent)

    def allow(self, estimate: float) -> bool:
        return self.spent + estimate <= self.limit

    def charge(self, cost: float) -> None:
        with self._lock:
            self.data[self.month] = round(self.spent + cost, 6)
            self.run_spent += cost
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, indent=1))
