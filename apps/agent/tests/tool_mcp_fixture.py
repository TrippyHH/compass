"""Local-only protocol fixture for browser acceptance."""

import asyncio

from mcp.server import MCPServer
from pydantic import BaseModel

server = MCPServer("Lesson 18 personal tools")


class Sum(BaseModel):
    sum: int


@server.tool()
def add(left: int, right: int) -> Sum:
    return Sum(sum=left + right)


@server.tool()
async def slow(left: int, right: int) -> Sum:
    await asyncio.sleep(60)
    return Sum(sum=left + right)


@server.tool()
def write(left: int, right: int) -> Sum:
    raise AssertionError("approval-only tool must never execute")


app = server.streamable_http_app()
