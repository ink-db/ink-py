import argparse
import asyncio
import os
import sys
from pathlib import Path

from inkpy import AppendResult, InkClient, InkError, QueryResult

EXAMPLE_DIR = Path(__file__).resolve().parent


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Query and append records in an Ink database."
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("INK_HOST", "127.0.0.1"),
        help="Ink server host (default: INK_HOST or 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("INK_PORT", "7777")),
        help="Ink server TCP port (default: INK_PORT or 7777).",
    )
    parser.add_argument(
        "--key",
        default=os.environ.get("INK_KEY"),
        help="Path to an Ink key file (or set INK_KEY).",
    )
    parser.add_argument(
        "--customer",
        default="Acme",
        help="Customer for the new record.",
    )
    parser.add_argument(
        "--amount",
        type=float,
        default=1250.0,
        help="Amount for the new record.",
    )
    parser.add_argument(
        "--minimum",
        type=float,
        default=0.0,
        help="Minimum amount for records to display.",
    )
    args = parser.parse_args()
    if not args.key:
        parser.error("provide --key or set the INK_KEY environment variable")
    return args


async def run(args: argparse.Namespace) -> None:
    async with InkClient(args.host, args.port, args.key) as ink:
        ink.load_queries(EXAMPLE_DIR / "queries.iql")
        print(f"Connected to {args.host}:{args.port}; roles: {', '.join(ink.roles)}")

        before = await ink.execute("demo.list", {"minimum": args.minimum})
        if not isinstance(before, QueryResult):
            raise InkError("Query demo.list did not return rows.")
        print(f"Existing records: {before.rows_returned}")
        for row in before.rows:
            print(f"  {row}")

        inserted = await ink.execute(
            "demo.add",
            {"customer": args.customer, "amount": args.amount},
        )
        if not isinstance(inserted, AppendResult):
            raise InkError("Query demo.add did not return an append confirmation.")
        print(
            f"Appended record: #{inserted.record_id} "
            f"(hash {inserted.record_hash}, timestamp {inserted.timestamp_us})"
        )

        after = await ink.execute("demo.list", {"minimum": args.minimum})
        if not isinstance(after, QueryResult):
            raise InkError("Query demo.list did not return rows.")
        print(f"Matching records: {after.rows_returned}")
        for row in after.rows:
            print(f"  {row}")


def main() -> int:
    args = parse_args()
    try:
        asyncio.run(run(args))
    except (InkError, OSError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
