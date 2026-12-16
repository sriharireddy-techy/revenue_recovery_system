import os
import time

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from backend.schemas import AIDecision

DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")
_client = None


def _get_genai():
    try:
        from google import genai
        from google.genai.errors import ServerError
    except ImportError as exc:
        raise RuntimeError(
            "google-genai package is not installed. Run 'pip install -r requirements.txt'."
        ) from exc
    return genai, ServerError


def _get_client():
    """Lazily initialize the Gemini client so imports work without an API key."""
    global _client
    genai, _ = _get_genai()
    if _client is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set in the environment.")
        _client = genai.Client(api_key=api_key)
    return _client


def analyze_payment(
    payment: dict,
    customer_history: dict,
) -> AIDecision:
    """Use Gemini to recommend a recovery action in strict JSON schema format."""
    prompt = f"""
You are an AI payment recovery decision assistant for a fintech merchant system.

Analyze this failed payment using ONLY the provided context and strict financial policy logic.

PAYMENT:
{payment}

CUSTOMER HISTORY:
{customer_history}

Your job is to recommend the safest recovery action.

Allowed failure types:
- temporary_failure
- payment_method_problem
- unknown

Allowed actions:
- CREATE_PAYMENT_LINK
- UPDATE_PAYMENT_METHOD
- HUMAN_REVIEW
- STOP

BUSINESS LOGIC & DECISION MATRIX:
- IF customer has previously opted out (previous_opt_out == True):
  -> failure_type = 'unknown'
  -> action = 'STOP'

- IF payment amount > 10000 OR attempt_count >= 2:
  -> failure_type = 'unknown'
  -> action = 'HUMAN_REVIEW' (High value transaction or safety boundary reached)

- IF failure_reason IS 'bank_technical_error' OR 'network_timeout':
  -> failure_type = 'temporary_failure'
  -> action = 'CREATE_PAYMENT_LINK' (Prompt user to retry via instant UPI/Netbanking link)

- IF failure_reason IS 'card_expired' OR 'expired_card' OR 'invalid_cvv' OR 'insufficient_funds':
  -> failure_type = 'payment_method_problem'
  -> action = 'UPDATE_PAYMENT_METHOD' (Prompt user to update card details or select an alternative payment method)

Rules:
1. Do not invent information.
2. If the situation is unclear, choose HUMAN_REVIEW.
3. Confidence must be between 0 and 1.
4. Do not execute any action.
5. Consider the payment amount, failure reason, attempt count, and customer history.
6. Give a short explanation for your decision.
"""
    _, ServerError = _get_genai()
    client = _get_client()
    model_name = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)

    # Retry up to 3 times if Google returns a transient 5xx spike
    for attempt in range(3):
        try:
            response = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "response_schema": AIDecision,
                },
            )
            if not response.text:
                raise RuntimeError("Gemini returned an empty response.")
            return AIDecision.model_validate_json(response.text)
        except ServerError:
            if attempt == 2:
                raise
            time.sleep(2)

    raise RuntimeError("Failed to obtain a decision from Gemini.")
