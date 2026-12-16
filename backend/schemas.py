from typing import Literal

from pydantic import BaseModel, Field


class AIDecision(BaseModel):
    failure_type: Literal[
        "temporary_failure",
        "payment_method_problem",
        "unknown",
    ]
    action: Literal[
        "CREATE_PAYMENT_LINK",
        "UPDATE_PAYMENT_METHOD",
        "HUMAN_REVIEW",
        "STOP",
    ]
    confidence: float = Field(ge=0.0, le=1.0)
    reason: str


class PaymentFailure(BaseModel):
    payment_id: str = Field(min_length=1)
    customer_id: str = Field(min_length=1)
    amount: float = Field(gt=0)
    failure_reason: str = Field(min_length=1)
    attempt_count: int = Field(ge=0)


class HumanReviewDecision(BaseModel):
    decision: Literal[
        "CREATE_PAYMENT_LINK",
        "UPDATE_PAYMENT_METHOD",
        "STOP",
    ]
    notes: str | None = None


class PaymentWebhookEvent(BaseModel):
    payment_id: str = Field(min_length=1)
    status: Literal["captured", "failed"]
    failure_reason: str | None = None
