"""A tiny stdio MCP server used only by test_mcp.py."""
from fastmcp import FastMCP

mcp = FastMCP("dummy")


@mcp.tool
def add(a: int, b: int) -> int:
    """Add two integers."""
    return a + b


@mcp.tool
def boom() -> str:
    """Always fails, to exercise the isError path."""
    raise ValueError("intentional failure")


if __name__ == "__main__":
    mcp.run()
