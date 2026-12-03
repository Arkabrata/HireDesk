"""Helpers shared by integration settings."""

from __future__ import annotations

import httpx


def mask(value: str) -> str:
    return f"…{value[-4:]}" if len(value) > 8 else "saved"


def safe_error(e: Exception, vendor: str) -> str:
    """A failure message for the screen and the audit log, without any credential in it."""
    if isinstance(e, httpx.HTTPStatusError):
        code = e.response.status_code
        hint = {400: f"{vendor} rejected the request. Check the keys and settings.",
                401: f"{vendor} didn't accept these keys.", 403: f"These keys don't have access to this {vendor} API.",
                404: f"{vendor} couldn't find that address. Check the API address and environment.",
                429: f"{vendor}'s rate limit was hit. Try again in a minute."}.get(code, f"{vendor} returned an error.")
        return f"{hint} (HTTP {code})"
    if isinstance(e, httpx.ConnectError):
        return f"Couldn't reach {vendor}. Check the address and environment."
    if isinstance(e, httpx.TimeoutException):
        return f"{vendor} didn't respond in time."
    return f"Connection test failed ({type(e).__name__})."
