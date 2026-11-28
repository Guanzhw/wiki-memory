"""Trusted model-facing Responses tool boundary for one Codex eval stage."""

TOOLS = {"list_files", "read_file", "search_memory", "write_page", "wiki_note", "wiki_capture", "ANSWER"}
NAMESPACE = "mcp__episode"
PREFIX = NAMESPACE + "__"


def filter_request_tools(payload):
    """Mutate the outbound offer. Return exact identities accepted in this response."""
    if any(isinstance(item, dict) and item.get("type") == "additional_tools" for item in payload.get("input", [])):
        raise ValueError("Unexpected inline tool catalog")
    offered = []
    allowed = set()
    for tool in payload.get("tools", []):
        name = tool.get("name", "")
        if tool.get("type") == "function" and name.startswith(PREFIX) and name[len(PREFIX):] in TOOLS:
            definition = dict(tool)
            definition.pop("defer_loading", None)
            offered.append(definition)
            allowed.add(name)
        elif tool.get("type") == "namespace" and name.rstrip("_") == NAMESPACE:
            children = []
            for child in tool.get("tools", []):
                if child.get("type") != "function" or child.get("name") not in TOOLS:
                    continue
                definition = dict(child)
                definition.pop("defer_loading", None)
                children.append(definition)
                allowed.add(name + "." + child["name"])
            if children:
                offered.append({**tool, "tools": children})
    if not allowed:
        raise ValueError("Codex offered no registered episode tools")
    payload["tools"] = offered
    return allowed


def validate_output_item(item, allowed):
    kind = item.get("type")
    if kind in ("reasoning", "message"):
        return
    if kind != "function_call":
        raise ValueError("Non-episode output tool from provider")
    name = item.get("name")
    namespace = item.get("namespace")
    identity = str(namespace) + "." + str(name) if namespace else name
    if identity not in allowed:
        raise ValueError("Undeclared function call in provider response")
