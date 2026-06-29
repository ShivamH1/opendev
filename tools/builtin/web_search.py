from pydantic import BaseModel, Field

from tools.base import Tool, ToolInvocation, ToolKind, ToolResult


class WebSearchParams(BaseModel):
    query: str = Field(..., description="The search query.")
    max_results: int = Field(
        10,
        ge=1,
        le=20,
        description="Maximum number of results to return (1-20). Defaults to 10.",
    )


class WebSearchTool(Tool):
    name = "web_search"
    description = (
        "Search the web and return a list of results with titles, URLs, and snippets. "
        "Use this to find current information, documentation, or sources to fetch."
    )
    kind = ToolKind.NETWORK
    schema = WebSearchParams

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = WebSearchParams(**invocation.params)

        try:
            from ddgs import DDGS
        except ImportError:
            return ToolResult.error_result(
                "Web search requires the 'ddgs' package. Install it with: pip install ddgs"
            )

        try:
            results = list(
                DDGS().text(
                    params.query,
                    region="us-en",
                    safesearch="off",
                    max_results=params.max_results,
                )
            )
        except Exception as e:
            return ToolResult.error_result(f"Web search failed: {e}")

        if not results:
            return ToolResult.success_result(
                f"No results for: {params.query}", metadata={"results": 0}
            )

        blocks = [f"Search results for: {params.query}\n"]
        for i, r in enumerate(results, start=1):
            title = r.get("title", "")
            url = r.get("href") or r.get("url", "")
            snippet = r.get("body", "")
            blocks.append(f"{i}. {title}\n   URL: {url}\n   {snippet}")

        return ToolResult.success_result(
            output="\n\n".join(blocks),
            metadata={"results": len(results)},
        )
