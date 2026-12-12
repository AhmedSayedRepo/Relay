"""Which phone app version the phones should update to, and from when.

The portal and the three phone apps share one version ("version" in
frontend/package.json). After a deploy the server announces that version,
but only once ``delay`` has passed since this server started, so the phones
start updating themselves about five minutes after the deploy. A phone that
finds no newer file on the release page yet just asks again later.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

_VERSION = re.compile(r"^\d{1,4}\.\d{1,4}\.\d{1,4}$")


def read_version(path: Path) -> str | None:
    """The x.y.z version in a package.json; None when missing or unreadable."""
    try:
        value = json.loads(path.read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return value if isinstance(value, str) and _VERSION.match(value) else None


@dataclass(frozen=True)
class AppUpdate:
    version: str | None
    deployed_at: datetime
    delay: timedelta

    def announce(self, now: datetime | None = None) -> dict[str, object]:
        """What the phones get: the version once the delay has passed."""
        current = now or datetime.now(UTC)
        ready_at = self.deployed_at + self.delay
        ready = self.version is not None and current >= ready_at
        wait = 0 if ready else max(0, int((ready_at - current).total_seconds()))
        return {
            "version": self.version if ready else None,
            "retry_after_seconds": wait,
        }
