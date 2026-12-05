# Complete example

This example connects to an Ink server, loads named queries from `queries.iql`, lists records, appends one, and queries the table again. Each run permanently appends a record to `ink_python_demo`.

## Requirements

- Python 3.11 or newer.
- An Ink server listening at `127.0.0.1:7777`.
- An Ink private key with `reader` and `writer` permissions for the table.

Install the package from the repository root:

```console
python -m pip install .
```

Start the server from the Ink repository:

```console
ink serve --dir ./data --bind 127.0.0.1:7777
```

Generate a key with the Ink CLI and grant its public key the required permissions:

```console
ink keygen --out alice.key
```

## Run

From the root of this repository:

```console
python example/main.py --key C:\path\to\alice.key
```

You can also configure the connection using `INK_HOST`, `INK_PORT`, and `INK_KEY`:

```powershell
$env:INK_HOST = "127.0.0.1"
$env:INK_PORT = "7777"
$env:INK_KEY = "C:\path\to\alice.key"
python example/main.py
```

Use `--customer`, `--amount`, and `--minimum` to set the appended record and the minimum amount used to filter the results.

Do not store private keys in the repository. Ink tables are append-only, so each run creates a new record.
