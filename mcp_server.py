"""MCP server for managing the library, served at /mcp.

Implements the stateless subset of MCP's streamable HTTP transport: every
message is a POST answered with plain JSON, with no sessions or event streams.
That is all these tools need, and it keeps the app on plain WSGI (the official
SDK requires an ASGI server).
"""
import hmac
import json
import sys

from flask import Blueprint, jsonify, request

from library import ArticleError, Library

# Newest first. Clients on later revisions fall back to the handshake.
PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")

INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
PARSE_ERROR = -32700


def _schema(**properties: str) -> dict:
    """Object schema of string properties; a trailing '_' in the name marks it optional."""
    return {
        "type": "object",
        "properties": {
            name.rstrip("_"): {"type": "string", "description": description}
            for name, description in properties.items()
        },
        "required": [name for name in properties if not name.endswith("_")],
        "additionalProperties": False,
    }


TOOLS = [
    {
        "name": "list_articles",
        "description": "List all articles in the library, newest first, "
                       "with their id, title, source URL and date added.",
        "inputSchema": _schema(),
        "annotations": {"readOnlyHint": True, "openWorldHint": False},
    },
    {
        "name": "add_article_from_url",
        "description": "Fetch a web article by URL, convert it to EPUB and add it "
                       "to the library. Can take up to a minute or two.",
        "inputSchema": _schema(url="Article address, starting with http:// or https://"),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "add_article_from_markdown",
        "description": "Convert markdown text to EPUB and add it to the library. "
                       "Pass the complete text, including any YAML front matter: its "
                       "title and author are used for the EPUB. Images referenced by "
                       "http(s) URL are embedded.",
        "inputSchema": _schema(
            markdown="The full markdown text of the article",
            title_="Overrides the title. By default it comes from the front matter, "
                   "or else from the first heading",
        ),
        "annotations": {"readOnlyHint": False, "destructiveHint": False},
    },
    {
        "name": "delete_article",
        "description": "Permanently delete an article from the library. "
                       "Get the id from list_articles.",
        "inputSchema": _schema(id="The article's exact id"),
        "annotations": {
            "readOnlyHint": False, "destructiveHint": True, "openWorldHint": False,
        },
    },
]
TOOLS_BY_NAME = {tool["name"]: tool for tool in TOOLS}


class RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


def create_blueprint(library: Library, token: str | None) -> Blueprint:
    """`token` is the bearer token clients must send; without one, /mcp is off."""
    bp = Blueprint("mcp", __name__)

    @bp.post("/mcp")
    def mcp():
        # Only browsers send Origin, and no web page has business here. This
        # keeps sites the user visits from reaching the server through their
        # browser (the MCP spec requires a check against DNS rebinding).
        if request.headers.get("Origin"):
            return _error(None, INVALID_REQUEST, "Browser requests are not allowed"), 403
        if not token:
            return _error(None, INVALID_REQUEST, "MCP is disabled: MCP_TOKEN is not set"), 503
        if not _is_authorized(request.headers.get("Authorization", ""), token):
            return (
                _error(None, INVALID_REQUEST, "Missing or wrong bearer token"),
                401,
                {"WWW-Authenticate": "Bearer"},
            )
        if not request.is_json:
            return _error(None, INVALID_REQUEST, "Content-Type must be application/json"), 415
        message = request.get_json(silent=True)
        if message is None:
            return _error(None, PARSE_ERROR, "Invalid JSON"), 400
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
            return _error(None, INVALID_REQUEST, "Expected a single JSON-RPC 2.0 message"), 400
        if "id" not in message or "method" not in message:
            return "", 202  # a notification or a response: nothing to answer

        request_id = message["id"]
        params = message.get("params") or {}
        try:
            if not isinstance(params, dict):
                raise RpcError(INVALID_PARAMS, "params must be an object")
            result = _dispatch(library, message["method"], params)
        except RpcError as e:
            return _error(request_id, e.code, str(e))
        return jsonify(jsonrpc="2.0", id=request_id, result=result)

    return bp


def _is_authorized(header: str, token: str) -> bool:
    scheme, _, given = header.partition(" ")
    return scheme.lower() == "bearer" and hmac.compare_digest(
        given.strip().encode(), token.encode()
    )


def _error(request_id, code: int, message: str):
    return jsonify(jsonrpc="2.0", id=request_id, error={"code": code, "message": message})


def _dispatch(library: Library, method: str, params: dict) -> dict:
    if method == "initialize":
        requested = params.get("protocolVersion")
        return {
            "protocolVersion": requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "kob", "version": "1.0.0"},
            "instructions": "Manages the user's library of articles, which they "
                            "download to their e-reader as EPUBs.",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        return _call_tool(library, params.get("name"), params.get("arguments") or {})
    raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")


def _call_tool(library: Library, name, args) -> dict:
    tool = TOOLS_BY_NAME.get(name) if isinstance(name, str) else None
    if tool is None:
        raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}")
    problem = _check_args(tool["inputSchema"], args)
    if problem:
        return _tool_result(problem, is_error=True)
    try:
        return _tool_result(_run_tool(library, name, args))
    except ArticleError as e:
        return _tool_result(str(e), is_error=True)
    except Exception as e:
        print(f"[kob] mcp tool {name} failed: {e!r}", file=sys.stderr)
        return _tool_result(f"Internal error: {e}", is_error=True)


def _check_args(schema: dict, args) -> str | None:
    if not isinstance(args, dict):
        return "Arguments must be an object."
    for name in schema["required"]:
        if name not in args:
            return f"Missing argument: {name}"
    for name, value in args.items():
        if name not in schema["properties"]:
            return f"Unknown argument: {name}"
        if not isinstance(value, str):
            return f"Argument must be a string: {name}"
    return None


def _run_tool(library: Library, name: str, args: dict) -> str:
    if name == "list_articles":
        return _to_json(library.storage.list_articles())
    if name == "add_article_from_url":
        return _to_json(library.add_url(args["url"]))
    if name == "add_article_from_markdown":
        return _to_json(library.add_markdown(args["markdown"], args.get("title", "")))
    if name == "delete_article":
        if not library.storage.delete_article(args["id"]):
            raise ArticleError(f"No article with id: {args['id']}", 404)
        return f"Deleted {args['id']}"
    raise AssertionError(f"tool without implementation: {name}")


def _to_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2)


def _tool_result(text: str, is_error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": is_error}
