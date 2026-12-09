"""A dummy MCP server with 50 deterministic tools, for the mcpfs tests.

Run it over stdio:

    python tests/mcpfs/dummy_server.py [--name NAME] [--delay-s SECONDS]

The name goes to the serverInfo and to the get_info tool, so a test can tell
two mounted copies of the server apart. With --delay-s, the server waits before
it reads its input, so a test can stop mcpfs while mcpfs waits for the server.

Tools that return text, such as echo_text, send plain text, and mcpfs prints
the text as it is. The other tools send structured content, and mcpfs prints it
as JSON.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import binascii
import hashlib
import json
import math
import re
import time
import uuid
from collections.abc import Callable
from enum import StrEnum
from typing import Any, Final
from urllib.parse import quote

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import JsonValue

DEFAULT_NAME: Final = "dummy"
TOOL_COUNT: Final = 50
_MAX_PAYLOAD_BYTES: Final = 1024 * 1024
_COLORS: Final = ("red", "green", "blue")


class Order(StrEnum):
    LESS = "less"
    EQUAL = "equal"
    GREATER = "greater"


# The sign of first - second selects the order.
_ORDERS: Final = {-1: Order.LESS, 0: Order.EQUAL, 1: Order.GREATER}


# Math


def add(first: int, second: int) -> int:
    """Add two integers."""
    return first + second


def subtract(first: int, second: int) -> int:
    """Subtract the second integer from the first."""
    return first - second


def multiply(first: int, second: int) -> int:
    """Multiply two integers."""
    return first * second


def divide(dividend: float, divisor: float) -> float:
    """Divide the dividend by the divisor."""
    if divisor == 0:
        raise ToolError("cannot divide by zero")
    return dividend / divisor


def raise_power(base: float, exponent: float) -> float:
    """Raise the base to the exponent."""
    return base**exponent


def find_remainder(dividend: int, divisor: int) -> int:
    """Return the remainder of an integer division."""
    if divisor == 0:
        raise ToolError("cannot divide by zero")
    return dividend % divisor


def negate_number(value: float) -> float:
    """Change the sign of a number."""
    return -value


def round_number(value: float, digits: int = 0) -> float:
    """Round a number to a count of decimal digits."""
    return round(value, digits)


# Lists of numbers


def sum_numbers(numbers: list[float]) -> float:
    """Add all the numbers in a list."""
    return math.fsum(numbers)


def average_numbers(numbers: list[float]) -> float:
    """Return the mean of a list of numbers."""
    _require_values(numbers)
    return math.fsum(numbers) / len(numbers)


def find_max(numbers: list[float]) -> float:
    """Return the largest number in a list."""
    _require_values(numbers)
    return max(numbers)


def find_min(numbers: list[float]) -> float:
    """Return the smallest number in a list."""
    _require_values(numbers)
    return min(numbers)


def sort_numbers(numbers: list[float], is_descending: bool = False) -> list[float]:
    """Sort a list of numbers."""
    return sorted(numbers, reverse=is_descending)


def count_values(values: list[Any]) -> int:
    """Count the values in a list."""
    return len(values)


# Text. These tools send plain text.


def echo_text(text: str) -> str:
    """Return the text unchanged."""
    return text


def uppercase_text(text: str) -> str:
    """Change the text to upper case."""
    return text.upper()


def lowercase_text(text: str) -> str:
    """Change the text to lower case."""
    return text.lower()


def reverse_text(text: str) -> str:
    """Reverse the order of the characters."""
    return text[::-1]


def repeat_text(text: str, times: int) -> str:
    """Repeat the text a number of times."""
    return text * times


def join_words(words: list[str], separator: str = " ") -> str:
    """Join a list of words with a separator."""
    return separator.join(words)


def replace_text(text: str, old: str, new: str) -> str:
    """Replace each occurrence of old with new."""
    return text.replace(old, new)


def trim_text(text: str) -> str:
    """Remove the white space at the start and the end."""
    return text.strip()


def slugify_text(text: str) -> str:
    """Make a lower-case slug with hyphens between the words."""
    return "-".join(re.findall(r"[a-z0-9]+", text.lower()))


# Text. These tools send structured content.


def count_chars(text: str) -> int:
    """Count the characters in the text."""
    return len(text)


def count_words(text: str) -> int:
    """Count the words in the text."""
    return len(text.split())


def split_text(text: str, separator: str = " ") -> list[str]:
    """Split the text at each separator."""
    return text.split(separator)


# Logic


def invert_flag(is_on: bool) -> bool:
    """Return the opposite boolean value."""
    return not is_on


def check_even(value: int) -> bool:
    """Tell if an integer is even."""
    return value % 2 == 0


def check_prime(value: int) -> bool:
    """Tell if an integer is a prime number."""
    if value < 2:
        return False
    return all(value % divisor for divisor in range(2, math.isqrt(value) + 1))


def compare_numbers(first: float, second: float) -> str:
    """Tell if the first number is less than, equal to or greater than the second."""
    sign = (first > second) - (first < second)
    return _ORDERS[sign].value


def check_palindrome(text: str) -> bool:
    """Tell if the text reads the same in both directions."""
    letters = [char for char in text.lower() if char.isalnum()]
    return letters == letters[::-1]


def check_range(value: float, low: float, high: float) -> bool:
    """Tell if a number is between low and high, both included."""
    return low <= value <= high


# JSON objects


def list_keys(record: dict[str, Any]) -> list[str]:
    """List the keys of a JSON object."""
    return list(record)


def list_values(record: dict[str, Any]) -> list[Any]:
    """List the values of a JSON object."""
    return list(record.values())


def merge_records(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    """Merge two JSON objects. A key in the second object wins."""
    return first | second


def get_field(record: dict[str, Any], key: str) -> JsonValue:
    """Return the value of one key of a JSON object."""
    if key not in record:
        raise ToolError(f"no field {key!r}")
    return record[key]


def count_fields(record: dict[str, Any]) -> int:
    """Count the keys of a JSON object."""
    return len(record)


def format_json(record: dict[str, Any]) -> str:
    """Format a JSON object with indents, as plain text."""
    return json.dumps(record, indent=2, sort_keys=True)


# Encoding


def hash_text(text: str) -> str:
    """Return the SHA-256 digest of the UTF-8 text, in hex."""
    return hashlib.sha256(text.encode()).hexdigest()


def encode_base64(text: str) -> str:
    """Encode the UTF-8 text in base64."""
    return base64.b64encode(text.encode()).decode()


def decode_base64(encoded: str) -> str:
    """Decode base64 to UTF-8 text."""
    try:
        return base64.b64decode(encoded, validate=True).decode()
    except (binascii.Error, UnicodeDecodeError) as error:
        raise ToolError(f"not base64 UTF-8 text: {error}") from error


def make_uuid(name: str) -> str:
    """Make the version 5 UUID of a name in the URL namespace."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, name))


def encode_url(text: str) -> str:
    """Percent-encode the text for a URL."""
    return quote(text, safe="")


# Server and test behavior


def ping() -> str:
    """Answer pong. The tool takes no arguments."""
    return "pong"


async def get_info(ctx: Context) -> dict[str, Any]:
    """Return the server name and the count of its tools."""
    tools = await ctx.mcp_server.list_tools()
    return {"name": ctx.mcp_server.name, "tool_count": len(tools)}


def list_colors() -> list[str]:
    """List three colors."""
    return list(_COLORS)


def fail_always(reason: str) -> str:
    """Fail with the reason as the tool error."""
    raise ToolError(reason)


async def sleep_seconds(seconds: float) -> str:
    """Wait a number of seconds, then answer."""
    await asyncio.sleep(seconds)
    return f"slept {seconds} s"


def make_lines(count: int) -> str:
    """Make a count of numbered lines of plain text."""
    return "".join(f"line {number}\n" for number in range(1, count + 1))


def make_payload(size: int) -> str:
    """Make plain text of a size in bytes, at most 1 MiB."""
    if not 0 <= size <= _MAX_PAYLOAD_BYTES:
        raise ToolError(f"size must be from 0 to {_MAX_PAYLOAD_BYTES}")
    return "x" * size


_STRUCTURED_TOOLS: Final[tuple[Callable[..., Any], ...]] = (
    add,
    subtract,
    multiply,
    divide,
    raise_power,
    find_remainder,
    negate_number,
    round_number,
    sum_numbers,
    average_numbers,
    find_max,
    find_min,
    sort_numbers,
    count_values,
    count_chars,
    count_words,
    split_text,
    invert_flag,
    check_even,
    check_prime,
    compare_numbers,
    check_palindrome,
    check_range,
    list_keys,
    list_values,
    merge_records,
    get_field,
    count_fields,
    hash_text,
    encode_base64,
    decode_base64,
    make_uuid,
    encode_url,
    get_info,
    list_colors,
    fail_always,
    sleep_seconds,
)
_TEXT_TOOLS: Final[tuple[Callable[..., Any], ...]] = (
    echo_text,
    uppercase_text,
    lowercase_text,
    reverse_text,
    repeat_text,
    join_words,
    replace_text,
    trim_text,
    slugify_text,
    format_json,
    ping,
    make_lines,
    make_payload,
)


def build_server(name: str = DEFAULT_NAME) -> MCPServer:
    """Returns a server with all 50 tools."""
    server = MCPServer(name, log_level="WARNING")
    for tool in _STRUCTURED_TOOLS:
        server.add_tool(tool, structured_output=True)
    for tool in _TEXT_TOOLS:
        server.add_tool(tool, structured_output=False)
    return server


def _require_values(numbers: list[float]) -> None:
    if not numbers:
        raise ToolError("the list is empty")


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve 50 dummy tools on stdio.")
    parser.add_argument("--name", default=DEFAULT_NAME, help="the server name")
    parser.add_argument(
        "--delay-s", type=float, default=0.0, help="time to wait before the start"
    )
    args = parser.parse_args()
    time.sleep(args.delay_s)
    build_server(args.name).run()


if __name__ == "__main__":
    main()
