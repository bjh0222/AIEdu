"""AI Edu MCP adapter package.

The adapter exposes the existing AI Edu v2 service layer over MCP. It does not
own generation, evaluation, task state or persistence semantics.
"""

from .server import server as mcp_server

__all__ = ["mcp_server"]
