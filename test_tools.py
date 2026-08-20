import asyncio, json, sys
sys.path.insert(0,'.')
import gold402_mcp as g

async def main():
    print("="*60, "\nTOOLS REGISTERED")
    tools = await g.mcp.list_tools()
    for t in tools:
        print(f"  - {t.name}: {t.description[:80]}...")
    assert len(tools) == 4, f"expected 4 tools, got {len(tools)}"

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
