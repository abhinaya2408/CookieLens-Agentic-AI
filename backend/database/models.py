"""SQLAlchemy ORM models preserving exact original CookieLens MySQL schema."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, DateTime, Integer, String, UniqueConstraint
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from backend.database.base import Base

# Match Hibernate's MySQL types (BIGINT AUTO_INCREMENT, DATETIME(6)) while
# staying compatible with SQLite in isolated automated tests.
BigIntPK = BigInteger().with_variant(Integer(), "sqlite")
MicrosecondDateTime = DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


class ScanHistory(Base):
    """ORM model mapped to the existing MySQL `scan_history` table.

    Mirrors `com.cookielens.entity.ScanHistory`:
    - Table: `scan_history`
    - Unique constraint: `uk_website_url` on `website_url`
    - Columns: `id`, `website_url`, `total_cookies`, `low_risk_cookies`,
      `medium_risk_cookies`, `high_risk_cookies`, `scanned_at`
    """

    __tablename__ = "scan_history"
    __table_args__ = (
        UniqueConstraint("website_url", name="uk_website_url"),
    )

    id: Mapped[int] = mapped_column(
        "id",
        BigIntPK,
        primary_key=True,
        autoincrement=True,
        nullable=False,
    )
    website_url: Mapped[str] = mapped_column(
        "website_url",
        String(255),
        nullable=False,
    )
    total_cookies: Mapped[int] = mapped_column(
        "total_cookies",
        Integer,
        nullable=False,
    )
    low_risk_cookies: Mapped[int] = mapped_column(
        "low_risk_cookies",
        Integer,
        nullable=False,
    )
    medium_risk_cookies: Mapped[int] = mapped_column(
        "medium_risk_cookies",
        Integer,
        nullable=False,
    )
    high_risk_cookies: Mapped[int] = mapped_column(
        "high_risk_cookies",
        Integer,
        nullable=False,
    )
    scanned_at: Mapped[datetime | None] = mapped_column(
        "scanned_at",
        MicrosecondDateTime,
        nullable=True,
    )

    def __init__(
        self,
        website_url: str,
        total_cookies: int = 0,
        low_risk_cookies: int = 0,
        medium_risk_cookies: int = 0,
        high_risk_cookies: int = 0,
        scanned_at: datetime | None = None,
    ) -> None:
        self.website_url = website_url
        self.total_cookies = total_cookies
        self.low_risk_cookies = low_risk_cookies
        self.medium_risk_cookies = medium_risk_cookies
        self.high_risk_cookies = high_risk_cookies
        # Match Java `LocalDateTime.now()` behavior (naive local timestamp).
        self.scanned_at = scanned_at if scanned_at is not None else datetime.now()

    def update_scan(
        self,
        total_cookies: int,
        low_risk_cookies: int,
        medium_risk_cookies: int,
        high_risk_cookies: int,
    ) -> None:
        """Update risk counts and refresh `scanned_at`, matching Java `updateScan`."""
        self.total_cookies = total_cookies
        self.low_risk_cookies = low_risk_cookies
        self.medium_risk_cookies = medium_risk_cookies
        self.high_risk_cookies = high_risk_cookies
        self.scanned_at = datetime.now()

    def to_api_dict(self) -> dict[str, Any]:
        """Serialize in Spring Boot camelCase JSON format for API parity."""
        return {
            "id": self.id,
            "websiteUrl": self.website_url,
            "totalCookies": self.total_cookies,
            "lowRiskCookies": self.low_risk_cookies,
            "mediumRiskCookies": self.medium_risk_cookies,
            "highRiskCookies": self.high_risk_cookies,
            "scannedAt": self.scanned_at.isoformat() if self.scanned_at is not None else None,
        }

    def __repr__(self) -> str:
        return (
            f"ScanHistory(id={self.id!r}, website_url={self.website_url!r}, "
            f"total_cookies={self.total_cookies!r}, scanned_at={self.scanned_at!r})"
        )
