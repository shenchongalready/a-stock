"""In-memory state for one provider news-ingest dedup batch."""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable


def normalize_exact_title(value: str) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", value or ""))


def normalize_similarity_title(value: str) -> str:
    return re.sub(r"[\s\W_]+", "", value or "").lower()


def title_similarity(left: str, right: str) -> float:
    left_norm = normalize_similarity_title(left)
    right_norm = normalize_similarity_title(right)
    if not left_norm or not right_norm:
        return 0.0
    left_grams = {left_norm[index : index + 2] for index in range(max(len(left_norm) - 1, 1))}
    right_grams = {right_norm[index : index + 2] for index in range(max(len(right_norm) - 1, 1))}
    intersection = left_grams & right_grams
    union = left_grams | right_grams
    return len(intersection) / len(union) if union else 0.0


def _utc_datetime(value: Any) -> datetime | None:
    parsed = value
    if isinstance(parsed, str):
        try:
            parsed = datetime.fromisoformat(parsed.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(parsed, datetime):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@dataclass
class NewsBatchDedupContext:
    """Snapshot plus accepted rows, preserving sequential first-wins semantics."""

    existing_by_url_hash: dict[str, dict[str, Any]]
    exact_title_counts: Counter[str]
    exact_title_by_row_id: dict[int, str]
    similarity_rows: list[tuple[int, str]]
    prepared_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def existing_for_url(self, url_hash: str) -> dict[str, Any] | None:
        row = self.existing_by_url_hash.get(url_hash)
        return dict(row) if row is not None else None

    def has_exact_title(self, title: str) -> bool:
        normalized = normalize_exact_title(title)
        return bool(normalized and self.exact_title_counts.get(normalized, 0) > 0)

    def has_similar_title(self, title: str, *, threshold: float) -> bool:
        return any(title_similarity(title, candidate) >= threshold for _, candidate in self.similarity_rows)

    def remember_saved(
        self,
        *,
        url_hash: str,
        row: dict[str, Any],
        prior_row: dict[str, Any] | None,
    ) -> None:
        """Apply one successful insert/revision to the rolling batch snapshot."""
        row_copy = dict(row)
        self.existing_by_url_hash[url_hash] = row_copy
        row_id = int(row_copy["id"])

        if prior_row is not None and prior_row.get("id") is not None:
            prior_id = int(prior_row["id"])
            old_exact = self.exact_title_by_row_id.pop(prior_id, None)
            if old_exact is not None:
                self.exact_title_counts[old_exact] -= 1
                if self.exact_title_counts[old_exact] <= 0:
                    del self.exact_title_counts[old_exact]

        normalized = normalize_exact_title(str(row_copy.get("title") or ""))
        anchor = _utc_datetime(row_copy.get("published_at")) or _utc_datetime(row_copy.get("created_at"))
        if normalized and anchor is not None and anchor > self.prepared_at - timedelta(hours=72):
            self.exact_title_counts[normalized] += 1
            self.exact_title_by_row_id[row_id] = normalized

        prior_id = int(prior_row["id"]) if prior_row and prior_row.get("id") is not None else None
        pool_ids = {candidate_id for candidate_id, _ in self.similarity_rows}
        if prior_id is not None:
            if prior_id in pool_ids:
                self.similarity_rows = [
                    (candidate_id, str(row_copy.get("title") or ""))
                    if candidate_id == prior_id
                    else (candidate_id, candidate_title)
                    for candidate_id, candidate_title in self.similarity_rows
                ]
            return

        self.similarity_rows.append((row_id, str(row_copy.get("title") or "")))
        self.similarity_rows.sort(key=lambda pair: pair[0], reverse=True)
        del self.similarity_rows[200:]


def build_batch_context(
    match_rows: list[dict[str, Any]],
    similarity_rows: list[dict[str, Any]],
) -> NewsBatchDedupContext:
    existing_by_url_hash: dict[str, dict[str, Any]] = {}
    exact_counts: Counter[str] = Counter()
    exact_by_id: dict[int, str] = {}
    for source_row in match_rows:
        row = dict(source_row)
        match_kind = row.pop("_match_kind", None)
        normalized = str(row.pop("_normalized_title", "") or "")
        if match_kind == "url" and row.get("url_hash"):
            existing_by_url_hash[str(row["url_hash"])] = row
        if match_kind == "title" and normalized and row.get("id") is not None:
            exact_counts[normalized] += 1
            exact_by_id[int(row["id"])] = normalized
    return NewsBatchDedupContext(
        existing_by_url_hash=existing_by_url_hash,
        exact_title_counts=exact_counts,
        exact_title_by_row_id=exact_by_id,
        similarity_rows=[
            (int(row["id"]), str(row.get("title") or ""))
            for row in similarity_rows
            if row.get("id") is not None
        ],
    )


def prepare_batch_context(
    items: list[Any],
    *,
    dedup_similarity: bool,
    ready: Callable[[], bool],
    fetch_rows: Callable[..., list[dict[str, Any]]],
    url_hash: Callable[[str | None, str], str],
) -> NewsBatchDedupContext:
    """Load one provider batch with at most two bounded dedup reads."""
    if not items:
        return build_batch_context([], [])
    if not ready():
        raise RuntimeError("PostgreSQL news tables are not ready; batch dedup unavailable")
    url_hashes = list(dict.fromkeys(url_hash(item.url, item.title) for item in items))
    normalized_titles = list(
        dict.fromkeys(normalized for item in items if (normalized := normalize_exact_title(item.title)))
    )
    match_rows = fetch_rows(
        """
        SELECT a.*, 'url'::text AS _match_kind, NULL::text AS _normalized_title
        FROM news_articles a
        WHERE a.url_hash = ANY(CAST(:url_hashes AS text[]))
        UNION ALL
        SELECT a.*, 'title'::text AS _match_kind,
               regexp_replace(normalize(COALESCE(a.title, ''), NFKC), '[[:space:]]+', '', 'g')
                   AS _normalized_title
        FROM news_articles a
        WHERE COALESCE(a.source_status, 'ACTIVE') <> 'RETRACTED'
          AND COALESCE(a.published_at, a.created_at) > now() - INTERVAL '72 hours'
          AND regexp_replace(
                normalize(COALESCE(a.title, ''), NFKC),
                '[[:space:]]+',
                '',
                'g'
              ) = ANY(CAST(:normalized_titles AS text[]))
        """,
        {"url_hashes": url_hashes, "normalized_titles": normalized_titles},
    )
    similarity_rows = (
        fetch_rows(
            """
            SELECT id, title
            FROM news_articles
            WHERE COALESCE(source_status, 'ACTIVE') <> 'RETRACTED'
            ORDER BY id DESC
            LIMIT 200
            """
        )
        if dedup_similarity
        else []
    )
    return build_batch_context(match_rows, similarity_rows)


__all__ = [
    "NewsBatchDedupContext",
    "build_batch_context",
    "normalize_exact_title",
    "normalize_similarity_title",
    "prepare_batch_context",
    "title_similarity",
]
