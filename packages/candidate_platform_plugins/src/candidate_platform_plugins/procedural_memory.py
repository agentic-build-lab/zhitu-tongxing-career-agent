"""SQLite procedural memory adapted from LangHire's MIT implementation."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
import hashlib
import sqlite3
import threading


CATEGORIES = frozenset(
    {
        "navigation",
        "form_strategy",
        "element_interaction",
        "failure_recovery",
        "site_structure",
        "qa_pattern",
    }
)
PLATFORM_DOMAINS = {
    "zhipin.com": "boss_jobs",
    "liepin.com": "liepin",
    "lagou.com": "lagou",
    "51job.com": "51job",
    "zhaopin.com": "zhaopin",
}


def _utc_text() -> str:
    return datetime.now(timezone.utc).isoformat()


class PlatformProceduralMemoryStore:
    """Per-domain memories with deduplication, reinforcement and confidence decay."""

    def __init__(self, database_path: Path) -> None:
        self.database_path = database_path
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._initialize()

    def _connection(self) -> sqlite3.Connection:
        connection = getattr(self._local, "connection", None)
        if connection is None:
            connection = sqlite3.connect(self.database_path, timeout=10)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA journal_mode=WAL")
            self._local.connection = connection
        return connection

    def close(self) -> None:
        connection = getattr(self._local, "connection", None)
        if connection is not None:
            connection.close()
            self._local.connection = None

    def _initialize(self) -> None:
        connection = self._connection()
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS platform_memories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                website_domain TEXT NOT NULL,
                platform_id TEXT,
                plugin_name TEXT NOT NULL DEFAULT '',
                plugin_version TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL,
                content TEXT NOT NULL,
                content_hash TEXT NOT NULL UNIQUE,
                success INTEGER NOT NULL DEFAULT 1,
                confidence REAL NOT NULL DEFAULT 0.8,
                job_url TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                access_count INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS platform_memories_domain_idx
                ON platform_memories(website_domain);
            CREATE INDEX IF NOT EXISTS platform_memories_platform_idx
                ON platform_memories(platform_id);
            CREATE INDEX IF NOT EXISTS platform_memories_confidence_idx
                ON platform_memories(confidence DESC);
            """
        )
        connection.commit()

    @staticmethod
    def extract_domain(url: str) -> str:
        host = (urlparse(url).hostname or "").lower().rstrip(".")
        return host[4:] if host.startswith("www.") else host

    @staticmethod
    def detect_platform(domain: str) -> str:
        normalized = domain.lower().rstrip(".")
        for root_domain, platform_id in PLATFORM_DOMAINS.items():
            if normalized == root_domain or normalized.endswith(f".{root_domain}"):
                return platform_id
        return ""

    @staticmethod
    def _hash(content: str, domain: str, category: str) -> str:
        normalized = f"{domain}|{category}|{content.casefold().strip()}"
        return hashlib.sha256(normalized.encode("utf-8")).hexdigest()

    def add(
        self,
        *,
        content: str,
        job_url: str,
        category: str,
        success: bool,
        plugin_name: str,
        plugin_version: str,
        confidence: float | None = None,
    ) -> dict[str, object]:
        normalized_content = " ".join(content.split())
        if not normalized_content:
            raise ValueError("平台经验内容不能为空")
        if len(normalized_content) > 2_000:
            raise ValueError("单条平台经验不能超过2000字")
        if category not in CATEGORIES:
            raise ValueError(f"不支持的平台经验分类：{category}")
        domain = self.extract_domain(job_url)
        if not domain:
            raise ValueError("岗位网址没有有效域名")
        platform_id = self.detect_platform(domain)
        content_hash = self._hash(normalized_content, domain, category)
        initial_confidence = (
            max(0.0, min(float(confidence), 1.0))
            if confidence is not None
            else (0.85 if success else 0.5)
        )
        now = _utc_text()
        connection = self._connection()
        existing = connection.execute(
            "SELECT id, confidence FROM platform_memories WHERE content_hash = ?",
            (content_hash,),
        ).fetchone()
        if existing is not None:
            reinforced = min(1.0, float(existing["confidence"]) + (0.05 if success else 0.01))
            connection.execute(
                """
                UPDATE platform_memories
                SET confidence = ?, access_count = access_count + 1,
                    success = CASE WHEN ? = 1 THEN 1 ELSE success END,
                    updated_at = ?
                WHERE id = ?
                """,
                (reinforced, int(success), now, existing["id"]),
            )
            connection.commit()
            return {"id": existing["id"], "created": False, "confidence": reinforced}
        cursor = connection.execute(
            """
            INSERT INTO platform_memories (
                website_domain, platform_id, plugin_name, plugin_version,
                category, content, content_hash, success, confidence, job_url,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                domain,
                platform_id,
                plugin_name.strip(),
                plugin_version.strip(),
                category,
                normalized_content,
                content_hash,
                int(success),
                initial_confidence,
                job_url.strip(),
                now,
                now,
            ),
        )
        connection.commit()
        return {"id": cursor.lastrowid, "created": True, "confidence": initial_confidence}

    def for_job(self, job_url: str, *, limit: int = 20) -> list[dict[str, object]]:
        domain = self.extract_domain(job_url)
        if not domain:
            return []
        platform_id = self.detect_platform(domain)
        bounded_limit = max(1, min(int(limit), 100))
        connection = self._connection()
        if platform_id:
            rows = connection.execute(
                """
                SELECT * FROM platform_memories
                WHERE (success = 1 OR category = 'failure_recovery')
                  AND (website_domain = ? OR platform_id = ?)
                ORDER BY
                    CASE WHEN website_domain = ? THEN 0 ELSE 1 END,
                    success DESC,
                    confidence DESC, access_count DESC
                LIMIT ?
                """,
                (domain, platform_id, domain, bounded_limit),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT * FROM platform_memories
                WHERE (success = 1 OR category = 'failure_recovery')
                  AND website_domain = ?
                ORDER BY success DESC, confidence DESC, access_count DESC
                LIMIT ?
                """,
                (domain, bounded_limit),
            ).fetchall()
        ids = [int(row["id"]) for row in rows]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            connection.execute(
                f"UPDATE platform_memories SET access_count = access_count + 1 "
                f"WHERE id IN ({placeholders})",
                ids,
            )
            connection.commit()
        return [dict(row) for row in rows]

    def render_context(self, job_url: str, *, limit: int = 12) -> str:
        memories = self.for_job(job_url, limit=limit)
        return "\n".join(
            f"- [{item['category']}] {item['content']}（可信度 {float(item['confidence']):.2f}）"
            for item in memories
        )

    def decay_confidence(
        self,
        *,
        older_than_days: int = 30,
        factor: float = 0.95,
    ) -> int:
        if older_than_days < 1 or not 0.0 < factor < 1.0:
            raise ValueError("衰减参数无效")
        cutoff = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat()
        connection = self._connection()
        cursor = connection.execute(
            """
            UPDATE platform_memories
            SET confidence = MAX(0.1, confidence * ?), updated_at = ?
            WHERE updated_at < ?
            """,
            (factor, _utc_text(), cutoff),
        )
        connection.commit()
        return cursor.rowcount
