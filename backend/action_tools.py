import os
import uuid

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _get_razorpay_client():
    """Return an authenticated Razorpay client when API keys are configured."""
    key_id = os.getenv("RAZORPAY_KEY_ID", "").strip()
    key_secret = os.getenv("RAZORPAY_KEY_SECRET", "").strip()

    if (
        not key_id
        or not key_secret
        or "your_key" in key_id.lower()
        or "your_test_key" in key_secret.lower()
    ):
        return None, ""

    try:
        import razorpay
    except ImportError as exc:
        raise RuntimeError(
            "razorpay package is not installed. Run 'pip install -r requirements.txt'."
        ) from exc

    return razorpay.Client(auth=(key_id, key_secret)), key_id


def verify_razorpay_webhook_signature(
    raw_body: str,
    signature: str,
    webhook_secret: str,
) -> bool:
    """Verify Razorpay X-Razorpay-Signature against raw request body."""
    import razorpay
    from razorpay.errors import SignatureVerificationError

    client = razorpay.Client(auth=("", ""))
    try:
        client.utility.verify_webhook_signature(
            raw_body,
            signature,
            webhook_secret,
        )
        return True
    except SignatureVerificationError:
        return False


def create_payment_link(payment_id: str, amount: float) -> dict:
    """Create a Razorpay payment link when keys are configured, else simulate."""
    client, key_id = _get_razorpay_client()
    if client is not None:
        payload = {
            "amount": int(round(amount * 100)),  # Razorpay expects paise
            "currency": "INR",
            "reference_id": payment_id,
            "description": f"Payment recovery for {payment_id}",
            "notes": {"payment_id": payment_id},
        }
        response = client.payment_link.create(payload)
        mode = "razorpay_test" if key_id.startswith("rzp_test_") else "razorpay_live"
        return {
            "status": response.get("status", "created"),
            "mode": mode,
            "payment_id": payment_id,
            "amount": amount,
            "payment_link_id": response["id"],
            "payment_link_url": response["short_url"],
            "message": "Razorpay payment link created",
        }

    link_id = "plink_" + uuid.uuid4().hex[:8]
    return {
        "status": "created",
        "mode": "simulation",
        "payment_id": payment_id,
        "amount": amount,
        "payment_link_id": link_id,
        "payment_link_url": None,
        "message": "Payment link created in simulation mode",
    }


def update_payment_method(customer_id: str) -> dict:
    return {
        "status": "pending",
        "mode": "simulation",
        "customer_id": customer_id,
        "message": "Customer payment method update requested in simulation mode",
    }


def execute_recovery_action(
    action: str,
    payment_id: str,
    customer_id: str,
    amount: float,
) -> dict:
    if action == "CREATE_PAYMENT_LINK":
        return create_payment_link(payment_id, amount)

    if action == "UPDATE_PAYMENT_METHOD":
        return update_payment_method(customer_id)

    if action == "STOP":
        return {
            "status": "stopped",
            "message": "Recovery action stopped",
        }

    if action == "HUMAN_REVIEW":
        return {
            "status": "escalated",
            "message": "Recovery requires human review",
        }

    return {
        "status": "error",
        "message": f"Unknown recovery action: {action}",
    }
