"""Atomic checkpoint state persistence for discovered advertisers."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterable, List, Optional

VALID_STATUSES = ("pending", "done", "already_off", "skipped", "error")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


@dataclass
class AdvertiserEntry:
    name: str
    status: str = "pending"
    last_checked: Optional[str] = None
    notes: str = ""
    advertiser_id: Optional[str] = None
    url: Optional[str] = None

    def __post_init__(self) -> None:
        if self.status not in VALID_STATUSES:
            raise ValueError(f"Invalid status {self.status!r}; expected one of {VALID_STATUSES}")


@dataclass
class OptOutState:
    version: int = 1
    updated_at: str = field(default_factory=utc_now_iso)
    advertisers: Dict[str, AdvertiserEntry] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "OptOutState":
        if not path.exists():
            return cls()
        raw = json.loads(path.read_text(encoding="utf-8"))
        entries: Dict[str, AdvertiserEntry] = {}
        for key, item in raw.get("advertisers", {}).items():
            entries[key] = AdvertiserEntry(
                name=item.get("name", key),
                status=item.get("status", "pending"),
                last_checked=item.get("last_checked"),
                notes=item.get("notes", ""),
                advertiser_id=item.get("advertiser_id"),
                url=item.get("url"),
            )
        return cls(
            version=raw.get("version", 1),
            updated_at=raw.get("updated_at", utc_now_iso()),
            advertisers=entries,
        )

    def save(self, path: Path) -> None:
        """Atomically write state.json via temp file + os.replace."""
        self.updated_at = utc_now_iso()
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": self.version,
            "updated_at": self.updated_at,
            "advertisers": {k: asdict(v) for k, v in self.advertisers.items()},
        }
        fd, tmp_name = tempfile.mkstemp(
            prefix=".state_", suffix=".tmp", dir=str(path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, indent=2, ensure_ascii=False)
                handle.write("\n")
            os.replace(tmp_name, path)
        except Exception:
            if os.path.exists(tmp_name):
                os.unlink(tmp_name)
            raise

    def upsert_discovered(self, names: Iterable[str]) -> int:
        """Add newly discovered advertiser names without overwriting existing progress."""
        added = 0
        for raw_name in names:
            name = " ".join(raw_name.split()).strip()
            if not name:
                continue
            if name not in self.advertisers:
                self.advertisers[name] = AdvertiserEntry(name=name, status="pending")
                added += 1
        return added

    def upsert_discovered_links(
        self, items: Iterable[dict]
    ) -> int:
        """Add advertisers discovered with numeric IDs and direct URLs."""
        added = 0
        for item in items:
            adv_id = str(item.get("id", "")).strip()
            name = " ".join(str(item.get("name", "")).split()).strip()
            url = str(item.get("url", "")).strip()
            key = adv_id or name
            if not key:
                continue
            if key not in self.advertisers:
                self.advertisers[key] = AdvertiserEntry(
                    name=name or key,
                    status="pending",
                    advertiser_id=adv_id or None,
                    url=url or None,
                )
                added += 1
            else:
                # Backfill id/url if missing without touching status.
                existing = self.advertisers[key]
                if adv_id and not existing.advertiser_id:
                    existing.advertiser_id = adv_id
                if url and not existing.url:
                    existing.url = url
        return added

    def mark(
        self, name_or_key: str, status: str, notes: str = "", key: Optional[str] = None
    ) -> None:
        lookup = key or name_or_key
        entry = self.advertisers.get(lookup)
        if entry is None:
            entry = AdvertiserEntry(name=name_or_key)
            self.advertisers[lookup] = entry
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid status {status!r}; expected one of {VALID_STATUSES}")
        entry.status = status
        entry.last_checked = utc_now_iso()
        entry.notes = notes

    def pending(self, name_filter: Optional[str] = None) -> List[AdvertiserEntry]:
        needle = name_filter.lower() if name_filter else None
        items = [
            entry
            for entry in self.advertisers.values()
            if entry.status == "pending"
            and (needle is None or needle in entry.name.lower())
        ]
        return items

    def reset_errors(self) -> int:
        count = 0
        for entry in self.advertisers.values():
            if entry.status == "error":
                entry.status = "pending"
                entry.notes = "reset for retry"
                count += 1
        return count

    def counts(self) -> Dict[str, int]:
        totals = {s: 0 for s in VALID_STATUSES}
        for entry in self.advertisers.values():
            totals[entry.status] = totals.get(entry.status, 0) + 1
        totals["total"] = len(self.advertisers)
        return totals
