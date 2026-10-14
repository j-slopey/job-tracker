"""Structured extraction, no LLM: known ATS JSON APIs, then schema.org JobPosting JSON-LD in the page.

Every function here is pure (takes text, returns fields) so it can be tested on recorded payloads. Values
are best-effort; anything missing stays None and the LLM / James fill it in.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import quote, urlsplit

MAX_TEXT = 100_000


@dataclass
class Fields:
    company: str | None = None
    title: str | None = None
    where: str | None = None
    pay: str | None = None
    work_mode: str | None = None  # onsite | hybrid | remote
    closed: bool | None = None
    text: str | None = None  # plain posting text
    sources: list[str] = field(default_factory=list)

    def merge_missing(self, other: Fields) -> None:
        """Fill empty fields from `other` (self wins)."""
        for name in ("company", "title", "where", "pay", "work_mode", "closed", "text"):
            if getattr(self, name) in (None, "") and getattr(other, name) not in (None, ""):
                setattr(self, name, getattr(other, name))
        self.sources += [s for s in other.sources if s not in self.sources]


# ---- html -> text -----------------------------------------------------------------------------------

_BLOCK = {"p", "div", "br", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "article",
          "header", "footer", "table", "blockquote", "pre", "hr"}  # fmt: skip
_SKIP = {"script", "style", "noscript", "template", "svg", "head"}


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIP:
            self.skip += 1
        elif tag in _BLOCK:
            self.parts.append("\n")
        if tag == "li" and not self.skip:
            self.parts.append("- ")

    def handle_endtag(self, tag):
        if tag in _SKIP:
            self.skip = max(0, self.skip - 1)
        elif tag in _BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(markup: str) -> str:
    p = _Text()
    try:
        p.feed(markup)
        p.close()
    except Exception:  # HTMLParser is lenient, but never let odd markup break a preview
        return _squash(re.sub(r"<[^>]+>", " ", markup))
    return _squash("".join(p.parts))


def _squash(text: str) -> str:
    lines = [re.sub(r"[ \t\r\f\v\u00a0]+", " ", ln).strip() for ln in text.split("\n")]
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return out[:MAX_TEXT]


def _s(v) -> str | None:
    if isinstance(v, str):
        v = re.sub(r"\s+", " ", html.unescape(v)).strip()
        return v or None
    return None


def _money(n) -> str | None:
    if isinstance(n, bool) or not isinstance(n, int | float) or n <= 0:
        return None
    return f"${n:,.0f}"


def _range(lo, hi, currency: str | None = "USD", unit: str | None = None) -> str | None:
    lo_s, hi_s = _money(lo), _money(hi)
    if lo_s and hi_s and lo_s != hi_s:
        body = f"{lo_s} - {hi_s}"
    elif lo_s or hi_s:
        body = lo_s or hi_s or ""
    else:
        return None
    if currency and currency.upper() != "USD":
        body = body.replace("$", "") + f" {currency.upper()}"
    if unit:
        body += f" {unit}"
    return body


# ---- ATS API detection ------------------------------------------------------------------------------

_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,100}$")
_ID = re.compile(r"^[A-Za-z0-9-]{1,80}$")


def ats_api(url: str) -> tuple[str, str, str] | None:
    """(source name, API URL, posting id) for a known ATS, else None. Only builds fixed public API hosts."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    segs = [s for s in parts.path.split("/") if s]
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io") and len(segs) >= 3 and segs[1] == "jobs":
        board, job_id = segs[0], segs[2]
        if _SLUG.match(board) and job_id.isdigit():
            api = f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{job_id}?pay_transparency=true"
            return "greenhouse-api", api, job_id
    if host == "jobs.lever.co" and len(segs) >= 2 and _SLUG.match(segs[0]) and _ID.match(segs[1]):
        return "lever-api", f"https://api.lever.co/v0/postings/{segs[0]}/{segs[1]}", segs[1]
    if host == "jobs.ashbyhq.com" and len(segs) >= 2 and _SLUG.match(segs[0]) and _ID.match(segs[1]):
        api = f"https://api.ashbyhq.com/posting-api/job-board/{segs[0]}?includeCompensation=true"
        return "ashby-api", api, segs[1]
    m = re.fullmatch(r"([a-z0-9-]+)\.(wd\d+)\.myworkdayjobs\.com", host)
    if m and "job" in segs:
        i = segs.index("job")
        site_segs = segs[:i]
        # Optional locale first segment, e.g. /en-US/BlueOrigin/job/...
        if site_segs and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", site_segs[0]):
            site_segs = site_segs[1:]
        rest = segs[i + 1 :]
        if len(site_segs) == 1 and rest and _SLUG.match(site_segs[0]):
            tenant = m.group(1)
            path = "/".join(quote(s, safe="-_.~") for s in rest)
            return "workday-api", f"https://{host}/wday/cxs/{tenant}/{site_segs[0]}/job/{path}", rest[-1]
    return None


# ---- ATS API payloads -------------------------------------------------------------------------------


def parse_api(source: str, body: str, posting_id: str | None = None) -> Fields:
    """Fields from an ATS API JSON body. Raises ValueError on unexpected shapes."""
    data = json.loads(body)
    if not isinstance(data, dict):
        raise ValueError("unexpected API response")
    f = Fields(sources=[source])
    if source == "greenhouse-api":
        f.title = _s(data.get("title"))
        f.company = _s(data.get("company_name"))
        f.where = _s((data.get("location") or {}).get("name"))
        ranges = data.get("pay_input_ranges") or []
        if ranges and isinstance(ranges[0], dict):
            r = ranges[0]
            lo, hi = r.get("min_cents"), r.get("max_cents")
            lo = lo / 100 if isinstance(lo, int) else None
            hi = hi / 100 if isinstance(hi, int) else None
            f.pay = _range(lo, hi, _s(r.get("currency_type")))
        content = data.get("content")
        if isinstance(content, str):
            f.text = html_to_text(html.unescape(content))  # Greenhouse double-escapes the HTML
    elif source == "lever-api":
        f.title = _s(data.get("text"))
        cats = data.get("categories") or {}
        f.where = _s(cats.get("location"))
        f.work_mode = _mode(data.get("workplaceType"))
        sal = data.get("salaryRange") or {}
        if isinstance(sal, dict):
            unit = {"per-hour-wage": "/hr", "per-month-salary": "/month"}.get(str(sal.get("interval")))
            f.pay = _range(sal.get("min"), sal.get("max"), _s(sal.get("currency")), unit)
        parts = [data.get("openingPlain"), data.get("descriptionPlain")]
        for lst in data.get("lists") or []:
            if isinstance(lst, dict):
                parts.append(f"{lst.get('text') or ''}\n{html_to_text(lst.get('content') or '')}")
        parts.append(data.get("additionalPlain"))
        f.text = _squash("\n\n".join(p for p in parts if isinstance(p, str) and p.strip()))
    elif source == "ashby-api":
        jobs = [j for j in data.get("jobs") or [] if isinstance(j, dict)]
        job = next((j for j in jobs if j.get("id") == posting_id), None)
        if job is None:
            f.closed = True  # the board no longer lists this posting
            return f
        f.title = _s(job.get("title"))
        f.where = _s(job.get("location"))
        f.work_mode = _mode(job.get("workplaceType")) or ("remote" if job.get("isRemote") is True else None)
        comp = job.get("compensation") or {}
        f.pay = _s(comp.get("scrapeableCompensationSalarySummary")) or _s(comp.get("compensationTierSummary"))
        f.text = _squash(job.get("descriptionPlain") or "") or None
    elif source == "workday-api":
        info = data.get("jobPostingInfo") or {}
        f.title = _s(info.get("title"))
        f.company = _s((data.get("hiringOrganization") or {}).get("name"))
        locs = [info.get("location"), *(info.get("additionalLocations") or [])]
        f.where = "; ".join(x for x in (_s(v) for v in locs) if x) or None
        f.work_mode = _mode(info.get("remoteType"))
        if info.get("canApply") is False:
            f.closed = True
        if isinstance(info.get("jobDescription"), str):
            f.text = html_to_text(info["jobDescription"])
    else:
        raise ValueError(f"unknown source {source}")
    return f


def _mode(v) -> str | None:
    s = (v or "").lower().replace("-", "").replace("_", "") if isinstance(v, str) else ""
    if "hybrid" in s:
        return "hybrid"
    if "remote" in s or s == "telecommute":
        return "remote"
    if "onsite" in s or "office" in s:
        return "onsite"
    return None


# ---- JSON-LD ------------------------------------------------------------------------------------------

_LD = re.compile(r"<script[^>]+type=[\"']?application/ld\+json[\"']?[^>]*>(.*?)</script>", re.S | re.I)


def _job_postings(node):
    if isinstance(node, list):
        for x in node:
            yield from _job_postings(x)
    elif isinstance(node, dict):
        t = node.get("@type")
        if t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t):
            yield node
        for key in ("@graph", "mainEntity"):
            if key in node:
                yield from _job_postings(node[key])


def _place(loc) -> str | None:
    if isinstance(loc, list):
        return "; ".join(x for x in (_place(v) for v in loc) if x) or None
    if not isinstance(loc, dict):
        return _s(loc)
    addr = loc.get("address", loc)
    if isinstance(addr, str):
        return _s(addr)
    if not isinstance(addr, dict):
        return None
    country = addr.get("addressCountry")
    if isinstance(country, dict):
        country = country.get("name")
    parts = [_s(addr.get("addressLocality")), _s(addr.get("addressRegion")), _s(country)]
    return ", ".join(p.strip(" ,") for p in parts if p and p.strip(" ,")) or None


def parse_jsonld(page: str) -> Fields | None:
    for block in _LD.findall(page):
        try:
            data = json.loads(block.strip())
        except json.JSONDecodeError:
            continue
        for jp in _job_postings(data):
            f = Fields(sources=["json-ld"])
            f.title = _s(jp.get("title"))
            org = jp.get("hiringOrganization")
            f.company = _s(org.get("name")) if isinstance(org, dict) else _s(org)
            f.where = _place(jp.get("jobLocation"))
            if str(jp.get("jobLocationType") or "").upper() == "TELECOMMUTE":
                f.work_mode = "remote"
                f.where = f.where or "Remote"
            sal = jp.get("baseSalary")
            if isinstance(sal, dict):
                val = sal.get("value")
                unit = None
                if isinstance(val, dict):
                    unit = {"HOUR": "/hr", "MONTH": "/month"}.get(str(val.get("unitText") or "").upper())
                    lo, hi = val.get("minValue", val.get("value")), val.get("maxValue")
                else:
                    lo, hi = val, None
                f.pay = _range(lo, hi, _s(sal.get("currency")), unit)
            if isinstance(jp.get("description"), str):
                f.text = html_to_text(html.unescape(jp["description"]))
            return f
    return None
