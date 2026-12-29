"""Turn structured local tool events into short-lived, allowlisted animations."""

import json
import re

# Inspect only the leading command. Never run, retain or publish arguments.
COMMANDS = {
    "test": r"(?:(?:npm|yarn|pnpm|bun)(?: run)? (?:test|vitest)|(?:npx )?(?:vitest|jest|playwright test)|(?:python3?|py) -m (?:pytest|unittest)|pytest|(?:dotnet|cargo|go) test)",
    "build": r"(?:(?:npm|yarn|pnpm|bun)(?: run)? build|(?:dotnet|cargo|go) build|cmake --build|msbuild|make)",
    "search": r"(?:rg|grep|findstr|select-string|git grep)",
    "read": r"(?:cat|head|tail|ls|dir|type|get-content|get-childitem)",
    "git": r"git",
}
from backend.platform.facts import load

TOOLS = {kind: row["operations"] for kind, row in load("tools").items()}
BY_NAME = {name: key for key, names in TOOLS.items() for name in names.split()}


# Codex can record the outer JavaScript invocation rather than the nested
# operation. Recognize a direct leading call only, never run or retain code.
DIRECT = re.compile(
    r"^\s*(?://\s*@exec:[^\n]*\n\s*)?(?:(?:const|let|var)\s+\w+\s*=\s*|(?:text|image)\(\s*)?"
    r"await\s+tools\.(\w+)\s*\(\s*"
)
COMMAND = re.compile(r"""^\{\s*['"]?cmd['"]?\s*:\s*['"\x60]([^'"\x60\n]{1,192})""")


def execution(raw):
    if not isinstance(raw, str):
        return "code"
    prefix = raw[:1024]
    direct = DIRECT.match(prefix)
    if not direct:
        return "code"
    tool = direct[1].lower().split("__")[-1]
    if tool == "exec_command":
        command = COMMAND.match(prefix[direct.end():])
        return category(tool, {"cmd": command[1]}) if command else "terminal"
    return BY_NAME.get(tool, "code")


def category(name, args):
    name = name.lower()
    if name in ("exec", "functions.exec"):
        return execution(args)
    if name in ("wait", "functions.wait"):
        return "execution_wait"
    if name in ("mcp__cua_repl.js", "mcp__cua_repl__js"):
        return "browser"
    if name in ("mcp__node_repl.js", "mcp__node_repl__js"):
        return "code"
    leaf = name.split("__")[-1].split(".")[-1]
    if leaf in ("bash", "powershell", "shell", "exec_command", "shell_command"):
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except (ValueError, RecursionError):
                return "terminal"
        if isinstance(args, dict):
            command = args.get("cmd") or args.get("command")
            if isinstance(command, str):
                prefix = " ".join(command[:192].lower().split())
                for key, pattern in COMMANDS.items():
                    if re.match(pattern + r"(?=\s|$|[;&|])", prefix):
                        return key
        return "terminal"
    return BY_NAME.get(leaf, "tool")


def fresh(events, now):
    for event in events:
        age = now - event["at"]
        if 0 <= age < (45 if event["phase"] == "call" else 6):
            return event
    return None
