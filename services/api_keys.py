"""Where the app gets its Gemini and Tavily API keys.

The keys belong to Bright Sky, not to any team member. They are set on the
deployment, never in code:

- Streamlit Community Cloud: App settings -> Secrets, as root-level entries
  (Streamlit exposes root-level secrets as environment variables).
- Other hosts: environment variables.
- Local development: a `.env` file (see `.env.example`).

Recruiters never see or enter keys.
"""

import os

from dotenv import load_dotenv


load_dotenv()


GEMINI_KEY_NAME = "GEMINI_API_KEY"
TAVILY_KEY_NAME = "TAVILY_API_KEY"


class MissingApiKeyError(ValueError):
    """Raised when the deployment has no Gemini key set up."""


def gemini_key() -> str:
    return os.getenv(GEMINI_KEY_NAME, "").strip()


def tavily_key() -> str:
    """The Tavily key, or "" (search then falls back to DuckDuckGo)."""

    return os.getenv(TAVILY_KEY_NAME, "").strip()


def require_gemini_key() -> str:

    key = gemini_key()

    if not key:
        raise MissingApiKeyError(
            f"{GEMINI_KEY_NAME} is not set on this deployment."
        )

    return key
