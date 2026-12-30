from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ai_signal.models import CuratedEntry, DailyDigest


class StateStore:
    """Git-friendly JSON persistence for dedup ledger, resolver caches, backlog pool, and digests."""

    def __init__(self, state_dir: Path) -> None:
        self.state_dir = state_dir
        self.digests_dir = state_dir / "digests"
        self.seen_path = state_dir / "seen_items.json"
        self.backlog_path = state_dir / "backlog_pool.json"
        self.resolver_cache_path = state_dir / "resolver_cache.json"
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self.digests_dir.mkdir(parents=True, exist_ok=True)

    # --- Seen / Published Ledger ---
    def load_seen(self) -> dict[str, dict[str, Any]]:
        if not self.seen_path.exists():
            return {}
        return json.loads(self.seen_path.read_text(encoding="utf-8"))

    def save_seen(self, seen: dict[str, dict[str, Any]]) -> None:
        self._write_json(self.seen_path, seen)

    def mark_published(self, entries: list[CuratedEntry], digest_date: str) -> None:
        seen = self.load_seen()
        for entry in entries:
            seen[entry.item_id] = {
                "title": entry.original_title,
                "url": entry.url,
                "published_digest_date": digest_date,
                "composite_score": entry.composite_score,
                "status": "published",
            }
        self.save_seen(seen)

    def mark_rejected(self, item_id: str, title: str, reason: str, digest_date: str) -> None:
        self.mark_rejected_batch([(item_id, title, reason)], digest_date)

    def mark_rejected_batch(
        self, records: list[tuple[str, str, str]], digest_date: str
    ) -> None:
        if not records:
            return
        seen = self.load_seen()
        changed = False
        for item_id, title, reason in records:
            if item_id in seen and seen[item_id].get("status") == "published":
                continue
            seen[item_id] = {
                "title": title,
                "checked_date": digest_date,
                "status": "rejected",
                "reason": reason[:200],
            }
            changed = True
        if changed:
            self.save_seen(seen)

    # --- Rolling High-Signal Backlog Pool ---
    def load_backlog(self, max_age_days: int = 21) -> list[CuratedEntry]:
        if not self.backlog_path.exists():
            return []
        raw = json.loads(self.backlog_path.read_text(encoding="utf-8"))
        cutoff = datetime.now(UTC) - timedelta(days=max_age_days)
        entries: list[CuratedEntry] = []
        for row in raw:
            entry = CuratedEntry.model_validate(row)
            pub = entry.published_at
            if pub.tzinfo is None:
                pub = pub.replace(tzinfo=UTC)
            if pub >= cutoff:
                entries.append(entry)
        return entries

    def save_backlog(self, entries: list[CuratedEntry]) -> None:
        deduped: dict[str, CuratedEntry] = {}
        for entry in entries:
            prev = deduped.get(entry.item_id)
            if prev is None or entry.composite_score > prev.composite_score:
                deduped[entry.item_id] = entry
        ordered = sorted(
            deduped.values(),
            key=lambda e: (e.composite_score, e.published_at),
            reverse=True,
        )[:80]
        self._write_json(
            self.backlog_path,
            [e.model_dump(mode="json") for e in ordered],
        )

    # --- Resolver Cache (YouTube @handle -> channel_id, Apple Podcast ID -> feed_url) ---
    def load_resolver_cache(self) -> dict[str, dict[str, str]]:
        if not self.resolver_cache_path.exists():
            return {"youtube_handles": {}, "apple_podcasts": {}}
        data = json.loads(self.resolver_cache_path.read_text(encoding="utf-8"))
        data.setdefault("youtube_handles", {})
        data.setdefault("apple_podcasts", {})
        return data

    def save_resolver_cache(self, cache: dict[str, dict[str, str]]) -> None:
        self._write_json(self.resolver_cache_path, cache)

    # --- Daily Digests ---
    def save_digest(self, digest: DailyDigest) -> Path:
        path = self.digests_dir / f"{digest.date}.json"
        self._write_json(path, digest.model_dump(mode="json"))
        return path

    def load_all_digests(self) -> list[DailyDigest]:
        digests: list[DailyDigest] = []
        for path in sorted(self.digests_dir.glob("*.json"), reverse=True):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                digests.append(DailyDigest.model_validate(data))
            except Exception:
                continue
        return digests

    def next_issue_number(self, target_date: str) -> int:
        digests = self.load_all_digests()
        for d in digests:
            if d.date == target_date:
                return d.issue_number
        if not digests:
            return 1
        return max(d.issue_number for d in digests) + 1

    @staticmethod
    def _write_json(path: Path, payload: Any) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
