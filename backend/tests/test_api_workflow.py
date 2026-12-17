import hashlib
import hmac
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from backend import action_tools, recovery_service
from backend.database import Base
from backend.main import app, get_db
from backend.schemas import AIDecision


@pytest.fixture()
def client(monkeypatch):
    # Ensure tests run offline in simulation mode unless explicitly mocked.
    monkeypatch.delenv("RAZORPAY_KEY_ID", raising=False)
    monkeypatch.delenv("RAZORPAY_KEY_SECRET", raising=False)
    monkeypatch.delenv("RAZORPAY_WEBHOOK_SECRET", raising=False)

    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=engine,
    )
    Base.metadata.create_all(bind=engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def test_missing_resources_return_404(client):
    assert client.get("/payments/nonexistent").status_code == 404
    assert client.get("/recovery/cases/nonexistent").status_code == 404


def test_payment_failed_is_idempotent_for_open_case(client):
    payload = {
        "payment_id": "pay_001",
        "customer_id": "cust_001",
        "amount": 500,
        "failure_reason": "network_timeout",
        "attempt_count": 1,
    }
    first = client.post("/payment/failed", json=payload)
    assert first.status_code == 200
    first_data = first.json()
    assert first_data["state"] == "RECOVERY_PLANNED"
    assert first_data["recommended_action"] == "CREATE_PAYMENT_LINK"

    second = client.post("/payment/failed", json=payload)
    assert second.status_code == 200
    assert second.json()["case_id"] == first_data["case_id"]
    assert len(client.get("/recovery/cases").json()) == 1


def test_full_recovery_lifecycle_and_webhook_closure(client, monkeypatch):
    monkeypatch.setattr(
        recovery_service,
        "analyze_payment",
        lambda payment, history: AIDecision(
            failure_type="temporary_failure",
            action="CREATE_PAYMENT_LINK",
            confidence=0.92,
            reason="Transient network timeout; safe to send payment link.",
        ),
    )

    ingest = client.post(
        "/payment/failed",
        json={
            "payment_id": "pay_002",
            "customer_id": "cust_002",
            "amount": 1200,
            "failure_reason": "network_timeout",
            "attempt_count": 1,
        },
    )
    case_id = ingest.json()["case_id"]

    analyzed = client.post(f"/recovery/{case_id}/analyze")
    assert analyzed.status_code == 200
    analyzed_data = analyzed.json()
    assert analyzed_data["final_action"] == "CREATE_PAYMENT_LINK"
    assert analyzed_data["state"] == "ACTION_PENDING"
    assert analyzed_data["action_result"]["mode"] == "simulation"

    webhook = client.post(
        "/webhooks/payment",
        json={"payment_id": "pay_002", "status": "captured"},
    )
    assert webhook.status_code == 200
    assert webhook.json()["state"] == "CLOSED"
    assert webhook.json()["last_result"] == "RECOVERED"

    # Closed cases cannot be re-analyzed
    reanalyze = client.post(f"/recovery/{case_id}/analyze")
    assert reanalyze.status_code == 409

    logs = client.get(f"/audit/{case_id}").json()
    event_types = [log["event_type"] for log in logs]
    assert event_types == ["PAYMENT_FAILED", "AI_DECISION", "WEBHOOK_RECEIVED"]


def test_human_review_escalation_and_resolution(client, monkeypatch):
    # AI proposes CREATE_PAYMENT_LINK, but policy overrides due to high amount (>10000)
    monkeypatch.setattr(
        recovery_service,
        "analyze_payment",
        lambda payment, history: AIDecision(
            failure_type="temporary_failure",
            action="CREATE_PAYMENT_LINK",
            confidence=0.95,
            reason="Temporary error.",
        ),
    )

    ingest = client.post(
        "/payment/failed",
        json={
            "payment_id": "pay_003",
            "customer_id": "cust_003",
            "amount": 25000,
            "failure_reason": "network_timeout",
            "attempt_count": 1,
        },
    )
    case_id = ingest.json()["case_id"]

    analyzed = client.post(f"/recovery/{case_id}/analyze")
    assert analyzed.status_code == 200
    assert analyzed.json()["final_action"] == "HUMAN_REVIEW"
    assert analyzed.json()["state"] == "HUMAN_REVIEW"

    reviewed = client.post(
        f"/recovery/{case_id}/review",
        json={
            "decision": "CREATE_PAYMENT_LINK",
            "notes": "Verified with merchant account manager.",
        },
    )
    assert reviewed.status_code == 200
    assert reviewed.json()["state"] == "ACTION_PENDING"
    assert reviewed.json()["action_result"]["status"] == "created"


def test_razorpay_payment_link_persistence_and_signed_webhook(client, monkeypatch):
    class FakePaymentLinkResource:
        def create(self, payload):
            assert payload["amount"] == 120000
            assert payload["currency"] == "INR"
            assert payload["reference_id"] == "pay_rzp_001"
            return {
                "id": "plink_rzp_123",
                "short_url": "https://rzp.io/i/test123",
                "status": "created",
            }

    class FakeRazorpayClient:
        payment_link = FakePaymentLinkResource()

    monkeypatch.setattr(
        action_tools,
        "_get_razorpay_client",
        lambda: (FakeRazorpayClient(), "rzp_test_12345"),
    )
    monkeypatch.setattr(
        recovery_service,
        "analyze_payment",
        lambda payment, history: AIDecision(
            failure_type="temporary_failure",
            action="CREATE_PAYMENT_LINK",
            confidence=0.95,
            reason="Temporary timeout.",
        ),
    )
    monkeypatch.setenv("RAZORPAY_WEBHOOK_SECRET", "test_webhook_secret")

    ingest = client.post(
        "/payment/failed",
        json={
            "payment_id": "pay_rzp_001",
            "customer_id": "cust_rzp_001",
            "amount": 1200,
            "failure_reason": "network_timeout",
            "attempt_count": 1,
        },
    )
    case_id = ingest.json()["case_id"]

    analyzed = client.post(f"/recovery/{case_id}/analyze")
    assert analyzed.status_code == 200
    action_result = analyzed.json()["action_result"]
    assert action_result["mode"] == "razorpay_test"
    assert action_result["payment_link_id"] == "plink_rzp_123"
    assert action_result["payment_link_url"] == "https://rzp.io/i/test123"

    case_row = client.get(f"/recovery/cases/{case_id}").json()
    assert case_row["payment_link_id"] == "plink_rzp_123"
    assert case_row["payment_link_url"] == "https://rzp.io/i/test123"

    webhook_body = json.dumps(
        {
            "event": "payment_link.paid",
            "payload": {
                "payment_link": {
                    "entity": {
                        "id": "plink_rzp_123",
                        "reference_id": "pay_rzp_001",
                    }
                }
            },
        }
    )

    bad_sig = client.post(
        "/webhooks/razorpay",
        content=webhook_body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": "wrong_signature",
        },
    )
    assert bad_sig.status_code == 400

    valid_sig = hmac.new(
        b"test_webhook_secret",
        webhook_body.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()
    good_webhook = client.post(
        "/webhooks/razorpay",
        content=webhook_body,
        headers={
            "Content-Type": "application/json",
            "X-Razorpay-Signature": valid_sig,
        },
    )
    assert good_webhook.status_code == 200
    assert good_webhook.json()["state"] == "CLOSED"
    assert good_webhook.json()["last_result"] == "RECOVERED"

