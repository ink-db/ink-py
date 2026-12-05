import json
import math
import re
from pathlib import Path

from inkpy.errors import InkError

_BLOCK_START = re.compile(r"^\s*--\s*#\s*\{\s*(\S+)\s*$")
_BLOCK_END = re.compile(r"^\s*--\s*#\s*}\s*$")
_APPEND = re.compile(
    r'^\s*APPEND\s+TO\s+(?:"((?:[^"\\]|\\.)*)"|([A-Za-z_][A-Za-z0-9_]*))\s*',
    re.IGNORECASE,
)
_PARAMETER = re.compile(r":([A-Za-z_][A-Za-z0-9_]*)")


def load_query_file(path: str | Path) -> dict[str, str]:
    query_path = Path(path)
    try:
        source = query_path.read_text(encoding="utf-8")
    except OSError as error:
        raise InkError(f"Unable to read query file '{query_path}'.") from error
    return parse_query_file(source, str(query_path))


def parse_query_file(source: str, file_name: str = "<string>") -> dict[str, str]:
    stack: list[dict[str, object]] = []
    queries: dict[str, str] = {}

    for line_number, line in enumerate(source.splitlines(), start=1):
        start = _BLOCK_START.match(line)
        if start:
            if stack:
                stack[-1]["has_child"] = True
            stack.append({"name": start.group(1), "has_child": False, "body": []})
            continue

        if _BLOCK_END.match(line):
            if not stack:
                raise InkError(
                    f"Unmatched query block close in '{file_name}' on line {line_number}."
                )
            block = stack.pop()
            body = block["body"]
            if not isinstance(body, list):
                raise InkError("Invalid query block state.")
            text = "\n".join(body).strip()
            if block["has_child"]:
                if text:
                    raise InkError(
                        f"Group '{block['name']}' in '{file_name}' cannot contain "
                        "query text and child blocks at once."
                    )
                continue

            parents = [
                parent["name"] for parent in stack if parent["has_child"]
            ]
            name = ".".join([*(str(parent) for parent in parents), str(block["name"])])
            statement = "\n".join(
                content
                for content in text.splitlines()
                if not re.match(r"^\s*--\s*#", content) and content.strip()
            ).strip()
            if not statement:
                raise InkError(f"Query '{name}' in '{file_name}' is empty.")
            if name in queries:
                raise InkError(f"Duplicate query '{name}' in '{file_name}'.")
            queries[name] = statement
            continue

        if stack:
            body = stack[-1]["body"]
            if not isinstance(body, list):
                raise InkError("Invalid query block state.")
            body.append(line)
        elif line.strip() and not line.lstrip().startswith("--"):
            raise InkError(
                f"Text outside a query block in '{file_name}' on line {line_number}."
            )

    if stack:
        raise InkError(f"Unclosed query block in '{file_name}'.")
    if not queries:
        raise InkError(f"No named queries were found in '{file_name}'.")
    return queries


def bind_parameters(statement: str, parameters: dict[str, object]) -> str:
    bound: list[str] = []
    used: set[str] = set()
    in_string = False
    escaped = False
    index = 0

    while index < len(statement):
        char = statement[index]
        if in_string:
            bound.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            index += 1
            continue
        if char == '"':
            in_string = True
            bound.append(char)
            index += 1
            continue
        if char == ":" and (index == 0 or statement[index - 1] != ":"):
            match = _PARAMETER.match(statement, index)
            if match:
                name = match.group(1)
                if name not in parameters:
                    raise InkError(f"Missing argument :{name}.")
                value = parameters[name]
                if not (
                    value is None
                    or isinstance(value, (str, bool, int))
                    or isinstance(value, float) and math.isfinite(value)
                ):
                    raise InkError(
                        f"Argument :{name} must be a finite number, string, "
                        "boolean, or null."
                    )
                bound.append(
                    json.dumps(
                        value,
                        ensure_ascii=False,
                        allow_nan=False,
                        separators=(",", ":"),
                    )
                )
                used.add(name)
                index = match.end()
                continue
        bound.append(char)
        index += 1

    unused = set(parameters) - used
    if unused:
        raise InkError(f"Unexpected argument(s): {', '.join(sorted(unused))}.")
    return "".join(bound)


def parse_append(statement: str) -> tuple[str, dict[str, object]]:
    match = _APPEND.match(statement)
    if not match:
        raise InkError("Invalid APPEND syntax; expected APPEND TO table { JSON object }.")
    table = match.group(1) or match.group(2)
    if match.group(1):
        try:
            table = json.loads(f'"{table}"')
        except json.JSONDecodeError as error:
            raise InkError("Invalid escape sequence in APPEND table name.") from error
    start = statement.find("{", match.end())
    if start < 0:
        raise InkError("Expected a JSON object in APPEND statement.")

    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(statement)):
        char = statement[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                try:
                    data = json.loads(statement[start : index + 1])
                except json.JSONDecodeError as error:
                    raise InkError(f"Invalid APPEND JSON object: {error}.") from error
                if not isinstance(data, dict):
                    raise InkError("APPEND payload must be a JSON object.")
                return table, data
    raise InkError("Unterminated JSON object in APPEND statement.")
