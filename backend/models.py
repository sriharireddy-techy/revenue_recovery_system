from datetime import datetime, timezone
from sqlalchemy import Column, DateTime, Float, Integer, String
from backend.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Payment(Base):
    __tablename__ = "payments"
    id = Column(Integer, primary_key=True, index=True)
    payment_id = Column(String, unique=True, index=True)
    customer_id = Column(String, index=True)
    amount = Column(Float)
    status = Column(String)
    failure_reason = Column(String, nullable=True)
    attempt_count = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=_utcnow)


class RecoveryCase(Base):
    __tablename__ = "recovery_cases"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(String, unique=True, index=True)
    payment_id = Column(String, index=True)
    payment_link_id = Column(String, nullable=True, index=True)
    payment_link_url = Column(String, nullable=True)
    customer_id = Column(String, index=True)
    state = Column(String, default="FAILED")
    recommended_action = Column(String, nullable=True)
    confidence = Column(Float, nullable=True)
    attempt_count = Column(Integer, default=0)
    last_result = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)
    updated_at = Column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    case_id = Column(String, index=True)
    event_type = Column(String)
    description = Column(String)
    decision = Column(String, nullable=True)
    result = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utcnow)
