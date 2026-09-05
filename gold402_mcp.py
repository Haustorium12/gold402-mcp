"""gold402_mcp — MCP server over the gold-402 curated x402 directory.

Serves the 24K Labs hand-checked shelf (https://24klabs.ai) to AI agents, and
exposes the same live-probe check the maintainers run at the door, so an agent
can verify an endpoint BEFORE it pays.

Source of truth: https://24klabs.ai/directory.json (published, public, cached
here with an as_of stamp on every response).

COVERAGE, STATED UP FRONT: that endpoint is a deliberate PREVIEW -- it carries
the full shelf structure and true per-shelf counts, but only the most recently
listed entries as records (see https://24klabs.ai/llms.txt). This server never
implies reach it does not have: every response carries both the curated total
and how many entries are actually searchable here, and a shelf with no preview
records is reported as a coverage limit, never as an empty or nonexistent shelf.

Transport: stdio.  Run:  gold402-mcp   (or: python gold402_mcp.py)
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import sys
import time
from typing import Any, Literal

import httpx
from mcp.server import MCPServer
from mcp.types import ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

DIRECTORY_URL = "https://24klabs.ai/directory.json"
# Free, ungated, full-shelf search. directory.json became a 25-entry SUMMARY VIEW
# on the site side (its own `notice` field says so and points here); searching
# that summary and calling it the shelf was reporting 4.9% coverage as 100%.
SEARCH_URL = "https://24klabs.ai/api/directory/search"
SITE = "https://24klabs.ai"
USER_AGENT = "gold402-mcp/0.1 (+https://24klabs.ai)"
CACHE_TTL_SECONDS = 900  # 15 minutes

# stdio transport carries JSON-RPC on stdout. ANY stray byte on stdout corrupts
# the stream, so all logging is forced to stderr and noisy libraries silenced.
logging.basicConfig(stream=sys.stderr, level=logging.WARNING, force=True)
for _noisy in ("httpx", "httpcore", "mcp"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)

mcp = MCPServer(
    name="gold402_mcp",
    title="gold-402 — the curated x402 directory",
    version="0.1.0",
    website_url=SITE,
    instructions=(
        "gold-402 is a hand-checked directory of x402 services, MCP servers, SDKs, "
        "facilitators and tooling, curated by 24K Labs. THE SHELF IS ADMITTED UNDER "
        "TWO RULES and it matters when you read an entry: a SERVICE is listed only if "
        "a maintainer probed its endpoint and it answered an x402 request correctly at "
        "the time of review; a LIBRARY, FRAMEWORK, GUIDE or COMMUNITY resource has no "
        "payable endpoint, is not asked for a 402, and is listed on public reachability "
        "alone. Do not read a listing on those shelves as evidence that it speaks the "
        "protocol. Listing is a liveness-and-protocol check, NOT an audit of the "
        "provider, a guarantee of uptime, or a promise that any given call will "
        "succeed. Which entries carry a dated receipt is published, unproven ones "
        "included, at https://24klabs.ai/.well-known/touchstone.\n\n"
        "Use gold402_search to find services, gold402_list_sections to see the shelves, "
        "and gold402_check_endpoint to live-probe ANY x402 endpoint (listed or not) "
        "before spending money against it."
    ),
)

READ_ONLY = ToolAnnotations(
    readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
)

# --------------------------------------------------------------------------
# directory cache
# --------------------------------------------------------------------------

_cache: dict[str, Any] = {"fetched_at": 0.0, "payload": None}
_cache_lock = asyncio.Lock()


async def _load_directory() -> dict[str, Any]:
    """Fetch directory.json, cached for CACHE_TTL_SECONDS.

    Never silently serves an unknown-age copy: the returned payload always
    carries `generated` (upstream) and we stamp `as_of` (our fetch) on responses.
    """
    async with _cache_lock:
        age = time.time() - _cache["fetched_at"]
        if _cache["payload"] is not None and age < CACHE_TTL_SECONDS:
            return _cache["payload"]
        try:
            async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
                resp = await client.get(DIRECTORY_URL, headers={"User-Agent": USER_AGENT})
                resp.raise_for_status()
                payload = resp.json()
        except Exception as exc:
            if _cache["payload"] is not None:
                # Serve stale rather than fail — but the age is always disclosed.
                return _cache["payload"]
            raise RuntimeError(
                f"Could not reach the gold-402 directory at {DIRECTORY_URL}: {exc}. "
                "The directory is a static JSON file; retry shortly, or browse "
                f"{SITE}/directory in the meantime."
            ) from exc
        _cache["payload"] = payload
        _cache["fetched_at"] = time.time()
        return payload


async def _search_directory(query: str | None, section: str | None) -> dict[str, Any]:
    """Query the site's full-shelf search endpoint. Returns its payload, which
    carries `total_curated`, `matched`, `returned`, `truncated` -- the coverage
    numbers come from the shelf itself, not from what this process holds.

    If the endpoint is unreachable, falls back to the summary directory.json
    and MARKS the result as partial. It never fails over quietly."""
    params: dict[str, str] = {"q": (query or "").strip()}
    if section:
        params["section"] = section.strip().lower()
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            resp = await client.get(SEARCH_URL, params=params, headers={"User-Agent": USER_AGENT})
            resp.raise_for_status()
            data = resp.json()
        data["_via"] = SEARCH_URL
        return data
    except Exception as exc:
        summary = await _load_directory()
        entries = summary.get("entries", [])
        q = (query or "").lower()
        terms = [t for t in q.split() if t]
        if section:
            want = section.strip().lower()
            entries = [e for e in entries
                       if e.get("section", "").lower() == want
                       or e.get("section_label", "").lower() == want]
        if terms:
            entries = [e for e in entries if all(
                t in f"{e.get('name','')} {e.get('description','')} {e.get('url','')}".lower()
                for t in terms)]
        return {
            "_via": DIRECTORY_URL,
            "_fallback_reason": str(exc),
            "total_curated": summary.get("count"),
            "matched": len(entries),
            "returned": len(entries),
            "truncated": True,   # the summary is 25 rows; anything not in it is unseen
            "notice": (f"FULL-SHELF SEARCH UNREACHABLE ({exc}). Searched only the "
                       f"{len(summary.get('entries', []))}-entry summary of "
                       f"{summary.get('count')} curated. Treat a miss as unknown, not absent."),
            "entries": entries,
        }


def _stamp(payload: dict[str, Any]) -> dict[str, str]:
    """Provenance that rides on every response."""
    fetched = _cache["fetched_at"] or time.time()
    searched = payload.get("searched")  # set when the full shelf was queried
    return {
        "source": str(payload.get("source", DIRECTORY_URL)),
        "directory_generated": str(payload.get("generated", "unknown")),
        "as_of": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(fetched)),
        "curated_total": str(payload.get("count", "unknown")),
        "searchable_here": str(searched if searched is not None else len(payload.get("entries", []))),
        "coverage": _coverage_note(payload),
    }


def _coverage_note(payload: dict[str, Any]) -> str:
    """One sentence, always attached, about the gap between what is curated
    and what this server can actually search. The upstream is a deliberate
    preview -- see https://24klabs.ai/llms.txt -- so the honest move is to
    say so on every answer rather than let the headline count imply reach
    this server does not have."""
    held = payload.get("searched") or len(payload.get("entries", []))
    total = payload.get("count")
    # Was: `if not payload.get("preview") ...`. The site stopped sending
    # preview=True when directory.json became a summary view, and this line
    # then reported "Searching all 25 entries" against a 514-entry shelf --
    # true of the file, false of the shelf. Partial is partial; no flag
    # gets to say otherwise.
    if not total or held >= total:
        return f"Searching all {held} entries."
    return (
        f"This view holds the {held} most recently listed of {total} curated entries. "
        "gold402_search and gold402_get_entry query the full shelf directly "
        f"({SEARCH_URL}); only this summary is partial. Browse everything at "
        "https://24klabs.ai/directory , or probe any endpoint free (listed or not) "
        "with gold402_check_endpoint."
    )


def _fmt_entry_md(e: dict[str, Any]) -> str:
    parts = [f"**{e.get('name')}** — {e.get('url')}"]
    if e.get("description"):
        parts.append(f"  {e['description']}")
    meta = []
    if e.get("section_label"):
        meta.append(f"shelf: {e['section_label']}")
    if e.get("first_listed"):
        meta.append(f"listed: {e['first_listed']}")
    if e.get("last_checked"):
        meta.append(f"last knocked: {e['last_checked']}")
    if e.get("listing"):
        meta.append(f"entry: {e['listing']}")
    if meta:
        parts.append("  (" + " · ".join(meta) + ")")
    return "\n".join(parts)


def _render(
    items: list[dict[str, Any]],
    payload: dict[str, Any],
    response_format: str,
    *,
    total: int,
    offset: int,
    limit: int,
    header: str,
    note: str | None = None,
) -> str:
    stamp = _stamp(payload)
    has_more = offset + len(items) < total
    if response_format == "json":
        return json.dumps(
            {
                "provenance": stamp,
                "total": total,
                "count": len(items),
                "offset": offset,
                "has_more": has_more,
                "next_offset": offset + limit if has_more else None,
                "note": note,
                "items": items,
            },
            indent=2,
        )
    lines = [
        f"# {header}",
        f"_{len(items)} of {total} matching · shelf as of {stamp['as_of']} "
        f"(directory generated {stamp['directory_generated']})_",
        "",
    ]
    if note:
        lines += [f"_{note}_", ""]
    lines += [_fmt_entry_md(e) for e in items] or ["_No entries matched._"]
    if has_more:
        lines += ["", f"_More available — call again with offset={offset + limit}._"]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# tools
# --------------------------------------------------------------------------


class SearchInput(BaseModel):
    """Search the gold-402 curated directory."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    query: str | None = Field(
        default=None,
        description="Free-text match against entry name and description "
        "(e.g. 'gold price', 'weather', 'oracle', 'invoice').",
        max_length=200,
    )
    section: str | None = Field(
        default=None,
        description="Restrict to one shelf. Call gold402_list_sections for valid "
        "values (e.g. 'apis', 'mcp-servers', 'facilitators', 'security').",
        max_length=40,
    )
    limit: int = Field(default=20, description="Max entries to return.", ge=1, le=100)
    offset: int = Field(default=0, description="Entries to skip, for pagination.", ge=0)
    response_format: Literal["markdown", "json"] = Field(
        default="markdown", description="'markdown' for reading, 'json' for parsing."
    )


@mcp.tool(
    name="gold402_search",
    description=(
        "Search the gold-402 curated directory of x402 services, MCP servers, SDKs, "
        "facilitators and tools. Every entry was hand-checked by a maintainer: services "
        "had to answer an x402 request at review, while libraries, guides and community "
        "resources are listed on public reachability and were never asked for a 402. "
        "Filter by free text "
        "and/or shelf; supports pagination. Returns name, URL, description, shelf and "
        "the date first listed, with a provenance stamp."
    ),
    annotations=READ_ONLY,
)
async def gold402_search(params: SearchInput) -> str:
    # Validate the shelf name against the summary's declared sections first,
    # so a typo is still an error and a real-but-empty shelf is still not one.
    summary = await _load_directory()
    if params.section:
        want = params.section.strip().lower()
        declared = summary.get("sections") or []
        valid = {d.get("section", "").lower() for d in declared} | {
            d.get("label", "").lower() for d in declared
        }
        if want not in valid:
            names = sorted({d.get("section", "") for d in declared})
            raise ValueError(
                f"No shelf named '{params.section}'. Valid shelves: "
                f"{', '.join(s for s in names if s)}. "
                "Call gold402_list_sections for counts."
            )
        # the search endpoint wants the id, not the label
        params.section = next(
            (d.get("section") for d in declared
             if d.get("section", "").lower() == want or d.get("label", "").lower() == want),
            params.section,
        )

    data = await _search_directory(params.query, params.section)
    entries: list[dict[str, Any]] = data.get("entries", [])
    total = int(data.get("matched") or len(entries))
    page = entries[params.offset : params.offset + params.limit]

    header = "gold-402 search"
    if params.query:
        header += f" — '{params.query}'"
    if params.section:
        header += f" (shelf: {params.section})"

    # Build the provenance payload from the SEARCH response, so the coverage
    # line reports the shelf's own numbers rather than this process's cache.
    prov = {
        "source": data.get("_via", SEARCH_URL),
        "generated": summary.get("generated", "unknown"),
        "count": data.get("total_curated") or summary.get("count"),
        "entries": entries,
        # how many rows the query actually ran over -- the whole shelf unless
        # the endpoint was down and we fell back to the summary
        "searched": (len((await _load_directory()).get("entries", []))
                     if data.get("_fallback_reason") else data.get("total_curated")),
        "preview": False,
    }
    note = data.get("notice") if (data.get("truncated") or data.get("_fallback_reason")) else None
    return _render(
        page,
        prov,
        params.response_format,
        total=total,
        offset=params.offset,
        limit=params.limit,
        header=header,
        note=note,
    )

class SectionsInput(BaseModel):
    """Input for listing shelves."""

    model_config = ConfigDict(extra="forbid")

    response_format: Literal["markdown", "json"] = Field(
        default="markdown", description="'markdown' for reading, 'json' for parsing."
    )


@mcp.tool(
    name="gold402_list_sections",
    description=(
        "List the shelves (categories) of the gold-402 directory with an entry count "
        "for each. Use the returned section id as the 'section' filter in "
        "gold402_search."
    ),
    annotations=READ_ONLY,
)
async def gold402_list_sections(params: SectionsInput) -> str:
    payload = await _load_directory()
    # The payload carries an authoritative `sections` array covering EVERY shelf
    # with its true count. Counting the held preview entries instead reported 6
    # shelves out of 13 and made `gold402_search(section=...)` reject real shelves
    # as nonexistent. Prefer the array; fall back to counting only if it is absent.
    declared = payload.get("sections") or []
    held: dict[str, int] = {}
    for e in payload.get("entries", []):
        held[e.get("section", "")] = held.get(e.get("section", ""), 0) + 1
    if declared:
        rows = [
            {
                "section": d.get("section", ""),
                "label": d.get("label", d.get("section", "")),
                "count": d.get("count", 0),
                "searchable_here": held.get(d.get("section", ""), 0),
            }
            for d in declared
        ]
    else:
        rows = [
            {"section": sid, "label": sid, "count": n, "searchable_here": n}
            for sid, n in held.items()
        ]
    rows.sort(key=lambda r: -r["count"])
    stamp = _stamp(payload)
    if params.response_format == "json":
        return json.dumps({"provenance": stamp, "sections": rows}, indent=2)
    lines = [
        "# gold-402 shelves",
        f"_{stamp['curated_total']} curated entries across {len(rows)} shelves · "
        f"as of {stamp['as_of']}_",
        "",
        f"_{stamp['coverage']}_",
        "",
    ]
    lines += [
        f"- `{r['section']}` — {r['label']} ({r['count']} curated"
        + (
            f", {r['searchable_here']} searchable here)"
            if r["searchable_here"] != r["count"]
            else ")"
        )
        for r in rows
    ]
    return "\n".join(lines)


class GetEntryInput(BaseModel):
    """Input for fetching one entry."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    name: str = Field(
        ...,
        description="Entry name, exact or partial (e.g. 'fetchx402', 'Circadian').",
        min_length=1,
        max_length=120,
    )
    response_format: Literal["markdown", "json"] = Field(
        default="markdown", description="'markdown' for reading, 'json' for parsing."
    )


@mcp.tool(
    name="gold402_get_entry",
    description=(
        "Fetch a single gold-402 entry by name (exact match preferred, falls back to "
        "partial). Returns the full record including URL, description, shelf, the date "
        "it was first listed, and the permanent listing page."
    ),
    annotations=READ_ONLY,
)
async def gold402_get_entry(params: GetEntryInput) -> str:
    # Name lookup goes to the full shelf. Looking it up in the 25-row summary
    # was answering "no entry named X" for entries that have been listed for
    # months -- a false negative dressed as a verdict.
    data = await _search_directory(params.name, None)
    entries: list[dict[str, Any]] = data.get("entries", [])
    payload = {
        "source": data.get("_via", SEARCH_URL),
        "generated": (await _load_directory()).get("generated", "unknown"),
        "count": data.get("total_curated"),
        "entries": entries,
        "searched": (len((await _load_directory()).get("entries", []))
                     if data.get("_fallback_reason") else data.get("total_curated")),
        "preview": False,
    }
    want = params.name.lower()

    exact = [e for e in entries if e.get("name", "").lower() == want]
    matches = exact or [e for e in entries if want in e.get("name", "").lower()]

    if not matches:
        if data.get("_fallback_reason"):
            raise ValueError(
                f"Could not check the full shelf for '{params.name}' "
                f"({data['_fallback_reason']}); only the summary was searched. "
                "Absent-from-summary is not absent-from-shelf. Retry shortly."
            )
        raise ValueError(
            f"No gold-402 entry named '{params.name}'. "
            "Try gold402_search with a free-text query — the directory is curated, so "
            "a service may simply not be listed. Not being listed is not a verdict "
            "against it."
        )
    stamp = _stamp(payload)
    if params.response_format == "json":
        return json.dumps({"provenance": stamp, "matches": matches}, indent=2)
    head = f"# {len(matches)} match(es) for '{params.name}'\n_as of {stamp['as_of']}_\n"
    return head + "\n\n" + "\n\n".join(_fmt_entry_md(e) for e in matches)


class CheckEndpointInput(BaseModel):
    """Input for a live x402 probe."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    url: str = Field(
        ...,
        description="Full https URL of the endpoint or manifest to probe "
        "(e.g. 'https://api.example.com/v1/quote').",
        min_length=8,
        max_length=500,
    )
    method: Literal["GET", "POST"] = Field(
        default="GET", description="HTTP method to probe with."
    )
    response_format: Literal["markdown", "json"] = Field(
        default="markdown", description="'markdown' for reading, 'json' for parsing."
    )


@mcp.tool(
    name="gold402_check_endpoint",
    description=(
        "Live-probe ANY x402 endpoint — listed or not — before paying it. Sends one "
        "unpaid request and reports: whether it answered, the HTTP status, whether it "
        "returned a real 402 payment challenge, and the payment terms found (scheme, "
        "network, price, payTo, asset). Also checks the /.well-known/x402 manifest on "
        "the same origin. This is the same liveness-and-protocol check the gold-402 "
        "maintainers run at the door. It does NOT spend money and does NOT verify "
        "delivery — a valid 402 proves the door works, not that the service is good."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=False, openWorldHint=True
    ),
)
async def gold402_check_endpoint(params: CheckEndpointInput) -> str:
    url = params.url
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError(
            f"'{url}' is not a full URL. Include the scheme, e.g. https://{url}"
        )

    result: dict[str, Any] = {
        "url": url,
        "method": params.method,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "reachable": False,
        "status": None,
        "is_402": False,
        "payment_terms": None,
        "manifest": None,
        "notes": [],
    }
    if url.lower().startswith("http://"):
        result["notes"].append(
            "Plaintext HTTP: payment headers would cross the wire unencrypted."
        )

    headers = {"User-Agent": USER_AGENT, "Accept": "*/*"}
    async with httpx.AsyncClient(timeout=25.0, follow_redirects=True) as client:
        try:
            req = client.build_request(
                params.method,
                url,
                headers={**headers, "Content-Type": "application/json"}
                if params.method == "POST"
                else headers,
                content=b"{}" if params.method == "POST" else None,
            )
            resp = await client.send(req)
            result["reachable"] = True
            result["status"] = resp.status_code
            result["is_402"] = resp.status_code == 402
            body_text = resp.text[:4000]
            challenge: dict[str, Any] | None = None
            try:
                body = json.loads(body_text)
                if isinstance(body, dict) and ("accepts" in body or "x402Version" in body):
                    challenge = body
            except Exception:
                pass
            hdr = resp.headers.get("payment-required") or resp.headers.get(
                "www-authenticate"
            )
            header_decoded = False
            if challenge is None and hdr:
                # x402 v2: the authoritative challenge is a base64 JSON header.
                try:
                    pad = hdr + "=" * (-len(hdr) % 4)
                    decoded = json.loads(base64.b64decode(pad))
                    if isinstance(decoded, dict) and "accepts" in decoded:
                        challenge = decoded
                        header_decoded = True
                except Exception:
                    pass
            if challenge:
                accepts = challenge.get("accepts") or []
                first = accepts[0] if accepts else {}
                result["payment_terms"] = {
                    "x402Version": challenge.get("x402Version"),
                    "scheme": first.get("scheme"),
                    "network": first.get("network"),
                    "price": first.get("price")
                    or first.get("maxAmountRequired")
                    or first.get("amount"),
                    "payTo": first.get("payTo"),
                    "asset": first.get("asset"),
                }
                result["challenge_location"] = "header" if header_decoded else "body"
                if header_decoded:
                    result["notes"].append(
                        "Challenge carried in the PAYMENT-REQUIRED header with an empty "
                        "body — spec-valid for x402 v2, decoded here."
                    )
                if not first.get("payTo"):
                    result["notes"].append(
                        "402 returned but no payTo in the challenge — an agent cannot pay this."
                    )
            elif result["is_402"]:
                result["notes"].append(
                    "402 returned but no challenge found in body or headers — "
                    "an agent has no way to pay this."
                )
        except Exception as exc:
            result["notes"].append(f"Request failed: {type(exc).__name__}: {exc}")

        # manifest on the same origin
        try:
            from urllib.parse import urlparse

            p = urlparse(url)
            origin = f"{p.scheme}://{p.netloc}"
            m = await client.get(f"{origin}/.well-known/x402", headers=headers)
            if m.status_code == 200:
                try:
                    doc = m.json()
                    n = len(doc.get("resources", doc.get("endpoints", [])) or [])
                    result["manifest"] = {
                        "url": f"{origin}/.well-known/x402",
                        "status": 200,
                        "resources": n,
                        "x402Version": doc.get("x402Version"),
                    }
                except Exception:
                    result["manifest"] = {
                        "url": f"{origin}/.well-known/x402",
                        "status": 200,
                        "resources": None,
                        "note": "200 but not valid JSON",
                    }
            else:
                result["manifest"] = {
                    "url": f"{origin}/.well-known/x402",
                    "status": m.status_code,
                }
        except Exception as exc:
            result["manifest"] = {"error": f"{type(exc).__name__}: {exc}"}

    # verdict
    if not result["reachable"]:
        result["verdict"] = "NO ANSWER — the endpoint did not respond."
    elif isinstance(result["status"], int) and result["status"] >= 500:
        result["verdict"] = (
            f"ORIGIN DOWN — HTTP {result['status']}. The host answered but the service "
            "behind it did not. Usually a deploy window or a dead origin; retry later."
        )
    elif result["is_402"] and result["payment_terms"] and result["payment_terms"].get("payTo"):
        result["verdict"] = "LIVE 402 — real payment challenge with payment terms present."
    elif result["is_402"]:
        result["verdict"] = "402 WITHOUT USABLE TERMS — see notes."
    elif result["manifest"] and result["manifest"].get("status") == 200:
        result["verdict"] = (
            f"NO 402 on this route (HTTP {result['status']}), but the origin publishes "
            "an x402 manifest — the paid route is probably elsewhere."
        )
    else:
        result["verdict"] = (
            f"ANSWERED HTTP {result['status']} but no x402 challenge and no manifest found."
        )

    # cross-reference the shelf
    try:
        payload = await _load_directory()
        from urllib.parse import urlparse

        host = urlparse(url).netloc.lower().removeprefix("www.")
        listed = [
            e
            for e in payload.get("entries", [])
            if urlparse(e.get("url", "")).netloc.lower().removeprefix("www.") == host
        ]
        result["gold402_listed"] = [
            {"name": e["name"], "shelf": e.get("section_label"), "listing": e.get("listing")}
            for e in listed
        ]
    except Exception:
        result["gold402_listed"] = []

    if params.response_format == "json":
        return json.dumps(result, indent=2)

    lines = [
        f"# Probe — {url}",
        f"_checked {result['checked_at']}_",
        "",
        f"**{result['verdict']}**",
        "",
        f"- reachable: {result['reachable']}  ·  status: {result['status']}  ·  402: {result['is_402']}",
    ]
    if result["payment_terms"]:
        t = result["payment_terms"]
        lines.append(
            f"- terms: scheme={t['scheme']} network={t['network']} price={t['price']} "
            f"payTo={t['payTo']}"
        )
    if result["manifest"]:
        mm = result["manifest"]
        lines.append(
            f"- manifest: {mm.get('url','—')} → {mm.get('status', mm.get('error'))}"
            + (f", {mm['resources']} resources" if mm.get("resources") is not None else "")
        )
    if result["gold402_listed"]:
        for l in result["gold402_listed"]:
            lines.append(f"- listed on gold-402: {l['name']} ({l['shelf']}) — {l['listing']}")
    else:
        lines.append(
            "- not listed on gold-402 (curated directory — absence is not a verdict against it)"
        )
    for n in result["notes"]:
        lines.append(f"- note: {n}")
    lines += [
        "",
        "_A valid 402 proves the door works. It does not prove the service delivers._",
    ]
    return "\n".join(lines)


def main() -> None:
    """Console-script entry point (`gold402-mcp`)."""
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()


# ---------------------------------------------------------------------------
# The paid tool. Everything above this line is free and stays free.
#
# Design note, deliberately in the source so nobody has to guess later:
# this server NEVER holds a wallet and NEVER pays on anyone's behalf. It
# routes. An agent calls gold402_verdict; if it has no payment header we hand
# back the decoded x402 challenge so it knows exactly what to sign. If it does,
# we pass it straight through and return what 24K Labs answered. The money goes
# from the agent's wallet to 24K Labs' payTo -- this process is not in the path.
# ---------------------------------------------------------------------------

VERIFY_URL = f"{SITE}/api/v1/verify"


class VerdictInput(BaseModel):
    """Input for the paid 24K Labs verdict."""

    model_config = ConfigDict(extra="forbid")

    resource: str = Field(
        description=(
            "Full URL of the x402 resource to get the 24K Labs verdict for, "
            "e.g. https://api402x.com. Must include the scheme."
        )
    )
    payment_signature: str | None = Field(
        default=None,
        description=(
            "An x402 PAYMENT-SIGNATURE header value. Omit on the first call: you "
            "will get the payment terms back. Supply it on the second call to "
            "settle and receive the verdict."
        ),
    )
    response_format: Literal["markdown", "json"] = Field(default="markdown")


@mcp.tool(
    name="gold402_verdict",
    description=(
        "PAID ($2.00 USDC on Base at time of writing — the exact, current price is "
        "always quoted live in the payment terms on the first call; trust those, not "
        "this line) — the 24K Labs editorial verdict for one x402 "
        "resource, plus aggregated independent rater grades, as JSON. This is the "
        "human judgement layer: a maintainer looked at this service and put a name "
        "behind it. Distinct from gold402_check_endpoint, which is FREE and only "
        "reports whether the door answered. Call once with no payment_signature to "
        "receive the exact payment terms; call again with the signature to settle. "
        "This server never holds a wallet — you pay 24K Labs directly from yours."
    ),
    annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=True
    ),
)
async def gold402_verdict(params: VerdictInput) -> str:
    resource = params.resource.strip()
    if not resource.lower().startswith(("http://", "https://")):
        raise ValueError(
            f"'{resource}' is not a full URL. Include the scheme, "
            "e.g. https://example.com"
        )

    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if params.payment_signature:
        headers["PAYMENT-SIGNATURE"] = params.payment_signature

    try:
        async with httpx.AsyncClient(timeout=30.0, follow_redirects=True) as client:
            resp = await client.get(VERIFY_URL, params={"resource": resource}, headers=headers)
    except httpx.HTTPError as exc:
        raise ValueError(f"Could not reach the 24K Labs verdict endpoint: {exc}") from None

    checked = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    # Paid and settled.
    if resp.status_code == 200:
        try:
            verdict = resp.json()
        except Exception:
            verdict = {"raw": resp.text[:4000]}
        if params.response_format == "json":
            return json.dumps(
                {"paid": True, "checked_at": checked, "resource": resource, "verdict": verdict},
                indent=2,
            )
        return (
            f"# 24K Labs verdict — {resource}\n"
            f"_settled · {checked}_\n\n"
            f"```json\n{json.dumps(verdict, indent=2)[:3500]}\n```"
        )

    # Payment required: hand back the terms, decoded.
    if resp.status_code == 402:
        terms: dict[str, Any] = {}
        try:
            terms = resp.json()
        except Exception:
            pass
        if not terms:
            hdr = resp.headers.get("payment-required")
            if hdr:
                try:
                    terms = json.loads(base64.b64decode(hdr + "===").decode("utf-8", "replace"))
                except Exception:
                    terms = {}
        accepts = (terms.get("accepts") or [{}])[0]
        amount_raw = accepts.get("amount")
        price = None
        if amount_raw is not None:
            try:
                price = f"${int(amount_raw) / 1_000_000:.6f}".rstrip("0").rstrip(".")
            except Exception:
                price = str(amount_raw)
        summary = {
            "paid": False,
            "checked_at": checked,
            "resource": resource,
            "endpoint": VERIFY_URL,
            "price": price,
            "scheme": accepts.get("scheme"),
            "network": accepts.get("network"),
            "asset": accepts.get("asset"),
            "payTo": accepts.get("payTo"),
            "maxTimeoutSeconds": accepts.get("maxTimeoutSeconds"),
            "how_to_pay": (
                "Sign an x402 payment for these terms with your own wallet, then call "
                "gold402_verdict again with payment_signature set. This server holds no "
                "wallet and cannot pay for you."
            ),
            "free_alternative": (
                "gold402_check_endpoint gives you liveness and payment terms for any "
                "endpoint at no cost. It does not include the editorial verdict."
            ),
            "raw_challenge": terms or None,
        }
        if params.response_format == "json":
            return json.dumps(summary, indent=2)
        lines = [
            f"# 24K Labs verdict — {resource}",
            f"_payment required · {checked}_",
            "",
            f"**{price} USDC** on `{accepts.get('network')}` "
            f"(scheme `{accepts.get('scheme')}`) to `{accepts.get('payTo')}`",
            "",
            "- asset: " + str(accepts.get("asset")),
            "- timeout: " + str(accepts.get("maxTimeoutSeconds")) + "s",
            "",
            "Sign these terms with your own wallet and call `gold402_verdict` again with "
            "`payment_signature`. This server holds no wallet and cannot pay for you.",
            "",
            "_Free alternative: `gold402_check_endpoint` reports liveness and payment "
            "terms for any endpoint at no cost — without the editorial verdict._",
        ]
        return "\n".join(lines)

    raise ValueError(
        f"24K Labs verdict endpoint returned HTTP {resp.status_code} for {resource}. "
        f"Body: {resp.text[:300]}"
    )
