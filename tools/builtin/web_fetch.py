from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, Field

from tools.base import Tool, ToolInvocation, ToolKind, ToolResult

MAX_CONTENT_BYTES = 100 * 1024


class WebFetchParams(BaseModel):
    url: str = Field(..., description="The http(s) URL to fetch.")
    timeout: int = Field(
        30,
        ge=5,
        le=120,
        description="Request timeout in seconds (5-120). Defaults to 30.",
    )


class WebFetchTool(Tool):
    name = "web_fetch"
    description = (
        "Fetch the content of a URL and return the response body as text. Follows redirects. "
        "Only http and https URLs are allowed."
    )
    kind = ToolKind.NETWORK
    schema = WebFetchParams

    async def execute(self, invocation: ToolInvocation) -> ToolResult:
        params = WebFetchParams(**invocation.params)

        parsed = urlparse(params.url)
        if parsed.scheme not in ("http", "https"):
            return ToolResult.error_result(
                f"Invalid URL scheme '{parsed.scheme}'. Only http and https are supported."
            )

        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(params.timeout),
                follow_redirects=True,
            ) as client:
                response = await client.get(params.url)
                response.raise_for_status()
                text = response.text
        except httpx.HTTPStatusError as e:
            return ToolResult.error_result(
                f"HTTP {e.response.status_code} {e.response.reason_phrase} for {params.url}",
                metadata={"status_code": e.response.status_code},
            )
        except httpx.HTTPError as e:
            return ToolResult.error_result(f"Request failed: {e}")

        content_length = len(text.encode("utf-8"))
        truncated = False
        if len(text) > MAX_CONTENT_BYTES:
            text = text[:MAX_CONTENT_BYTES] + "\n... [content truncated]"
            truncated = True

        return ToolResult.success_result(
            output=text,
            truncated=truncated,
            metadata={
                "status_code": response.status_code,
                "content_length": content_length,
            },
        )
