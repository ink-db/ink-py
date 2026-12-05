# Ink Python

Ink Python is an asynchronous client for the [Ink append-only database](https://github.com/ink-db/Ink). It connects to the existing Ink TCP server using IWP/1.0, authenticates with Ed25519, executes IQL queries, and signs new records.

## Requirements

- Python 3.11 or newer
- An Ink server listening over TCP (port `7777` by default)
- A client private key containing a 32-byte Ed25519 seed, either raw or as 64 hexadecimal characters

Install the package:

```console
python -m pip install .
```

Generate a key with the Ink CLI and grant its public key the required database role:

```console
ink keygen --out alice.key
```

Start the Ink server from the Ink repository:

```console
ink serve --dir ./data --bind 127.0.0.1:7777
```

## Async usage

```python
import asyncio

from inkpy import InkClient


async def main():
    async with InkClient("127.0.0.1", 7777, "alice.key") as ink:
        result = await ink.query('READ FROM "sales" LIMIT 10')
        print(result.rows)

        appended = await ink.append(
            "sales",
            {"customer": "Acme", "amount": 1250},
        )
        print(f"Added record #{appended.record_id}")


asyncio.run(main())
```

Query calls return a `QueryResult` containing columns, JSON rows, row count, and execution time. Append calls return an `AppendResult` with the record ID, BLAKE3 hash, and timestamp.

## Complete example

The [`example/`](example/README.md) directory contains a runnable program, named IQL queries, and setup instructions. It connects to Ink, reads records, appends one, and reads again.

## Named queries

Query files use nested comment blocks to register statements by name:

```iql
-- #{ sales
-- #    { list
READ FROM "sales" WHERE amount >= :minimum
-- #    }
-- #    { add
APPEND TO "sales" {"customer": :customer, "amount": :amount}
-- #    }
-- #}
```

Load and execute them asynchronously:

```python
import asyncio

from inkpy import InkClient


async def main():
    async with InkClient("127.0.0.1", 7777, "alice.key") as ink:
        ink.load_queries("queries.iql")
        rows = await ink.execute("sales.list", {"minimum": 1000})
        added = await ink.execute(
            "sales.add",
            {"customer": "Acme", "amount": 1500},
        )
        print(rows.rows)
        print(f"Added record #{added.record_id}")

asyncio.run(main())
```

Parameters are encoded as JSON values and substituted only outside quoted IQL strings. Supported values are strings, integers, finite floats, booleans, and `None`. Every supplied parameter must be used.

## Compatibility and security

Ink Python is a client library, not a local database engine. Records remain append-only; corrections must use the IQL operations supported by the server. The current Ink TCP transport does not encrypt traffic. Use a trusted network or a secure tunnel, and protect private key files.

## Development

Run the test suite with:

```bash
python -m unittest discover -s tests
```
