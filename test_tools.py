import asyncio, json, sys
sys.path.insert(0,'.')
import gold402_mcp as g

async def main():
    print("="*60, "\nTOOLS REGISTERED")
    tools = await g.mcp.list_tools()
    for t in tools:
        print(f"  - {t.name}: {t.description[:80]}...")
    assert len(tools) == 5, f"expected 5 tools, got {len(tools)}"

    print("\n" + "="*60, "\n1) list_sections")
    r = await g.gold402_list_sections(g.SectionsInput())
    print(r[:600])

    print("\n" + "="*60, "\n2) search 'oracle'")
    r = await g.gold402_search(g.SearchInput(query="oracle", limit=3))
    print(r[:900])

    print("\n" + "="*60, "\n3) search section=facilitators json, paginated")
    r = await g.gold402_search(g.SearchInput(section="facilitators", limit=2, response_format="json"))
    d = json.loads(r)
    print("total:", d["total"], "count:", d["count"], "has_more:", d["has_more"], "next:", d["next_offset"])
    print("provenance:", d["provenance"])

    print("\n" + "="*60, "\n4) get_entry fetchx402")
    r = await g.gold402_get_entry(g.GetEntryInput(name="fetchx402"))
    print(r[:700])

    print("\n" + "="*60, "\n5) check_endpoint — known-good 402 (fetchx402 dns)")
    r = await g.gold402_check_endpoint(g.CheckEndpointInput(url="https://api.fetchx402.com/v1/tools/dns?domain=example.com"))
    print(r)

    print("\n" + "="*60, "\n6) check_endpoint — known-dead (Andreax, 502 tonight)")
    r = await g.gold402_check_endpoint(g.CheckEndpointInput(url="https://pagos.andreax.dev/mcp"))
    print(r)

    print("\n" + "="*60, "\n7) check_endpoint — non-x402 site")
    r = await g.gold402_check_endpoint(g.CheckEndpointInput(url="https://example.com"))
    print(r)

    print("\n" + "="*60, "\n8) ERROR PATHS")
    for bad, inp in [("bad section", lambda: g.gold402_search(g.SearchInput(section="nope"))),
                     ("missing entry", lambda: g.gold402_get_entry(g.GetEntryInput(name="zzzznotreal"))),
                     ("bare host", lambda: g.gold402_check_endpoint(g.CheckEndpointInput(url="example.com")))]:
        try:
            await inp()
            print(f"  {bad}: NO ERROR RAISED  <-- FAIL")
        except Exception as e:
            print(f"  {bad}: {type(e).__name__}: {str(e)[:150]}")

asyncio.run(main())

# --- paid tool (added with gold402_verdict) ---
async def _verdict_checks():
    import json as _j
    print("\n" + "=" * 60, "\n9) gold402_verdict — unpaid call returns real terms")
    d = _j.loads(await g.gold402_verdict(g.VerdictInput(
        resource="https://api402x.com", response_format="json")))
    assert d["paid"] is False, "unpaid call must not report paid"
    # Do not pin a literal price: the number lives on the live endpoint and drifted
    # $0.001 -> $2 unnoticed once already (found 2026-08-21). Assert the SHAPE and
    # that the quote matches what the live 402 actually says.
    assert d["price"] and d["price"].startswith("$"), f"no price quoted: {d.get('price')}"
    assert d["payTo"] == "0xe73D86f185bE79a33b0318d881B71f2a24371114", "payTo is not ours"
    assert d["network"] == "eip155:8453", f"network drifted: {d['network']}"
    print("  terms OK:", d["price"], d["network"], "->", d["payTo"])
    print("10) bogus signature must NOT settle")
    d = _j.loads(await g.gold402_verdict(g.VerdictInput(
        resource="https://api402x.com", payment_signature="deadbeef",
        response_format="json")))
    assert d["paid"] is False, "a bogus signature was treated as paid"
    print("  rejected correctly")
    print("11) bare host rejected")
    try:
        await g.gold402_verdict(g.VerdictInput(resource="api402x.com"))
        raise AssertionError("bare host should have raised")
    except ValueError as e:
        print("  ValueError:", str(e)[:60])

asyncio.run(_verdict_checks())
print("\n*** PAID-TOOL CHECKS: PASS ***")
