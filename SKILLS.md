# Ink Python

Ink Python is an asynchronous client for connecting Python applications to an Ink database server over IWP/1.0.

## Capabilities

- Ed25519 challenge-response authentication using raw or hexadecimal key seeds.
- Asynchronous IQL requests and signed record appends over TCP.
- Named query loading from `.iql` files with JSON-safe parameter binding.
- Binary frame validation and typed query and append results.

## Package map

- `inkpy/client.py`: connection lifecycle, authentication, and database operations.
- `inkpy/protocol.py`: IWP frame encoding, decoding, and message types.
- `inkpy/query.py`: named query files and parameter binding.
- `tests/`: protocol and query behavior checks.

## Compatibility

This package is a client for the existing Ink server; it does not create or manage database files. It requires Python 3.11 or newer and communicates with the TCP server, which does not provide transport encryption. Use a protected network when transmitting database traffic.
