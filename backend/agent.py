import os
import time

from sqlalchemy.orm import Session

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from backend.database import SessionLocal
from backend.tools import (
    get_customer_history,
    get_payment_details,
)

DEFAULT_GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")
_client = None


def _get_genai():
    try:
        from google import genai
        from google.genai import types
    except ImportError as exc:
        raise RuntimeError(
            "google-genai package is not installed. Run 'pip install -r requirements.txt'."
        ) from exc
    return genai, types


def _get_client():
    """Lazily initialize the Gemini client so imports do not require an API key."""
    global _client
    genai, _ = _get_genai()
    if _client is None:
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            raise RuntimeError("GEMINI_API_KEY is not set in the environment.")
        _client = genai.Client(api_key=api_key)
    return _client


def _build_config():
    _, types = _get_genai()
    payment_function = types.FunctionDeclaration(
        name="get_payment_details",
        description="Get details about a payment using its payment ID.",
        parameters={
            "type": "object",
            "properties": {
                "payment_id": {
                    "type": "string",
                    "description": "The payment ID",
                }
            },
            "required": ["payment_id"],
        },
    )
    customer_function = types.FunctionDeclaration(
        name="get_customer_history",
        description="Get previous payment history for a customer.",
        parameters={
            "type": "object",
            "properties": {
                "customer_id": {
                    "type": "string",
                    "description": "The customer ID",
                }
            },
            "required": ["customer_id"],
        },
    )
    tools = types.Tool(
        function_declarations=[
            payment_function,
            customer_function,
        ]
    )
    return types.GenerateContentConfig(
        tools=[tools],
        automatic_function_calling=types.AutomaticFunctionCallingConfig(
            disable=True
        ),
    )


def execute_tool(name: str, arguments: dict, db: Session | None = None):
    """Execute a registered investigation tool, reusing `db` when provided."""
    owns_session = db is None
    session = SessionLocal() if owns_session else db

    try:
        if name == "get_payment_details":
            return get_payment_details(session, arguments["payment_id"])

        if name == "get_customer_history":
            return get_customer_history(session, arguments["customer_id"])

        return {"error": f"Unknown tool: {name}"}
    finally:
        if owns_session:
            session.close()


def generate_with_retry(contents):
    """Call Gemini with simple backoff on transient 503 errors."""
    client = _get_client()
    config = _build_config()
    model_name = os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL)

    for attempt in range(3):
        try:
            return client.models.generate_content(
                model=model_name,
                contents=contents,
                config=config,
            )
        except Exception as e:
            if "503" not in str(e):
                raise
            time.sleep(3)

    raise RuntimeError("Gemini remained unavailable after 3 attempts.")


def ask_agent(payment_id: str):
    """Run an interactive read-only tool-calling investigation for a payment."""
    _, types = _get_genai()
    prompt = f"""
You are an AI payment recovery agent.

Investigate this payment:

Payment ID: {payment_id}

Use the available tools to investigate the payment.

Your process:
1. Get the payment details.
2. Identify the customer.
3. Get the customer's payment history if useful.
4. Analyze the situation.
5. Give a final explanation.

Do not invent information.
Do not perform any payment action.
You are currently in investigation mode only.
"""

    contents = [
        types.Content(
            role="user",
            parts=[types.Part.from_text(text=prompt)],
        )
    ]

    max_turns = 10
    for _ in range(max_turns):
        response = generate_with_retry(contents)

        if not response.function_calls:
            return response

        contents.append(response.candidates[0].content)

        for function_call in response.function_calls:
            result = execute_tool(
                function_call.name,
                function_call.args,
            )

            function_response_part = types.Part.from_function_response(
                name=function_call.name,
                response={"result": result},
            )

            contents.append(
                types.Content(
                    role="user",
                    parts=[function_response_part],
                )
            )

    raise RuntimeError("Agent exceeded maximum tool-calling turns.")
