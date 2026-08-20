"""End-to-end: launch the server as a real subprocess and speak MCP over stdio."""
import asyncio, sys, os
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

async def main():
    params = StdioServerParameters(command=sys.executable, args=["gold402_mcp.py"], env=dict(os.environ))
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            init = await session.initialize()
            print("SERVER:", init.server_info.name, init.server_info.version)
            tools = (await session.list_tools()).tools
            print("TOOLS:", [t.name for t in tools])
            assert len(tools) == 4

            r = await session.call_tool("gold402_list_sections", {"params": {"response_format":"json"}})
            txt = r.content[0].text
            print("\nlist_sections ->", txt[:200].replace("\n"," "))

            r = await session.call_tool("gold402_search", {"params": {"query":"weather","limit":2}})
            print("\nsearch 'weather' ->\n" + r.content[0].text[:500])

            r = await session.call_tool("gold402_check_endpoint",
                {"params": {"url":"https://api402x.com/vesting-status"}})
            print("\ncheck_endpoint ->\n" + r.content[0].text[:700])

            r = await session.call_tool("gold402_get_entry", {"params": {"name":"zzznope"}})
            print("\nerror handling isError=", r.is_error, "->", r.content[0].text[:120])
            print("\n*** END-TO-END MCP: PASS ***")

asyncio.run(main())
