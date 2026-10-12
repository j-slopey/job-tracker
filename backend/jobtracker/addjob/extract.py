"""Add job by URL: fetch a posting and turn it into a draft for James to review. Never writes anything."""

from __future__ import annotations

import logging
from collections.abc import Callable

from . import llm, structured
from .fetch import BlockedURL, Fetched, FetchError, check_url, fetch
from .structured import Fields

log = logging.getLogger("uvicorn.error")

__all__ = ["BlockedURL", "preview"]

Fetcher = Callable[..., Fetched]
LLMCall = Callable[[str, str, dict], llm.LLMFields]


def _page_fields(page: Fetched) -> Fields:
    if page.content_type not in ("text/html", "application/xhtml+xml", "text/plain"):
        return Fields()
    found = structured.parse_jsonld(page.text) if page.content_type != "text/plain" else None
    f = found or Fields()
    if not f.text:
        f.text = structured.html_to_text(page.text) if page.content_type != "text/plain" else page.text
    return f


def preview(
    url: str,
    *,
    fetcher: Fetcher = fetch,
    llm_call: LLMCall | None = llm.extract,
) -> dict:
    """{"draft", "sources", "warnings"} per docs/api.md. Raises BlockedURL for URLs we refuse outright."""
    url = url.strip()
    check_url(url)  # shape check up front, so a bad URL is a 422 even if the ATS API path is taken
    warnings: list[str] = []
    fields = Fields()

    api = structured.ats_api(url)
    if api:
        source, api_url, posting_id = api
        try:
            resp = fetcher(api_url, accept="application/json")
            fields = structured.parse_api(source, resp.text, posting_id)
        except BlockedURL:
            raise
        except (FetchError, ValueError) as e:
            log.info("add-by-url: %s failed for %s: %s", source, url, e)
            fields = Fields()

    page_error = None
    if not (fields.company and fields.title and fields.text):
        try:
            fields.merge_missing(_page_fields(fetcher(url)))
        except BlockedURL:
            raise
        except FetchError as e:
            page_error = str(e)

    if not fields.sources and not fields.text and page_error:
        warnings.append(f"Couldn't fetch the page ({page_error}). Fill in the fields yourself.")

    if fields.text and llm_call is not None and llm.enabled():
        known = {
            "company": fields.company,
            "title": fields.title,
            "location": fields.where,
            "pay": fields.pay,
        }
        try:
            got = llm_call(url, fields.text, known)
            fields.sources.append("llm")
            # The model is better at brand names (drops "Personnel, LLC"), parsers at titles/locations.
            fields.company = got.company or fields.company
            fields.title = fields.title or got.title
            fields.where = fields.where or got.where
            fields.pay = fields.pay or got.pay
            fields.work_mode = fields.work_mode or got.work_mode
            fields.closed = fields.closed or got.closed
        except llm.LLMError as e:
            log.warning("add-by-url: LLM extraction failed for %s: %s", url, e)
            warnings.append(f"Automatic clean-up didn't work ({e}); check the fields.")
    elif fields.text and not fields.sources:
        warnings.append("Couldn't find the job details automatically. Fill in the fields yourself.")

    where = fields.where
    if where and fields.work_mode in ("remote", "hybrid") and fields.work_mode not in where.lower():
        where = f"{where} ({fields.work_mode})"
    elif not where and fields.work_mode == "remote":
        where = "Remote"
    if fields.closed:
        warnings.append("This posting looks closed.")

    return {
        "draft": {
            "url": url,
            "company": fields.company,
            "title": fields.title,
            "where": where,
            "pay": fields.pay,
            "closed": bool(fields.closed),
            "posting_text": fields.text,
        },
        "sources": fields.sources,
        "warnings": warnings,
    }
