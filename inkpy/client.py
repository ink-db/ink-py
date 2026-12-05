import asyncio
import json
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import blake3
# from nacl.exceptions import BadSignatureError
from nacl.signing import SigningKey

from inkpy.errors import (
    InkAuthenticationError,
    InkConnectionError,
    InkError,
    InkProtocolError,
    InkRemoteError,
)
from inkpy.protocol import Frame, FrameType, decode_error, encode_frame, read_frame
from inkpy.query import bind_parameters, load_query_file, parse_append


@dataclass(frozen=True)
class QueryResult:
    columns: list[str]
    rows: list[dict[str, Any]]
    rows_returned: int
    execution_time_us: int


@dataclass(frozen=True)
class AppendResult:
    record_id: int
    record_hash: str
    timestamp_us: int


class InkClient:
    def __init__(
        self,
        host: str,
        port: int,
        private_key_path: str | Path,
        connect_timeout: float = 5.0,
    ) -> None:
        if not 1 <= port <= 65535:
            raise ValueError("Ink TCP port must be between 1 and 65535.")
        if connect_timeout <= 0 or not math.isfinite(connect_timeout):
            raise ValueError("Connection timeout must be a positive finite number.")
        self.host = host
        self.port = port
        self.private_key_path = Path(private_key_path)
        self.connect_timeout = connect_timeout
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._signing_key: SigningKey | None = None
        self._session_id: bytes | None = None
        self._database_id: bytes | None = None
        self.roles: list[str] = []
        self._next_stream_id = 1
        self._operation_lock = asyncio.Lock()
        self._queries: dict[str, str] = {}

    @property
    def connected(self) -> bool:
        return self._writer is not None and not self._writer.is_closing()

    @property
    def database_id(self) -> bytes | None:
        return self._database_id

    async def connect(self) -> None:
        if self.connected:
            raise InkConnectionError("InkClient is already connected.")
        signing_key = self._load_signing_key()
        try:
            self._reader, self._writer = await asyncio.wait_for(
                asyncio.open_connection(self.host, self.port),
                timeout=self.connect_timeout,
            )
            self._signing_key = signing_key
            await self._authenticate()
        except (OSError, asyncio.TimeoutError) as error:
            await self.close()
            raise InkConnectionError(
                f"Could not connect to Ink at {self.host}:{self.port}."
            ) from error
        except BaseException:
            await self.close()
            raise

    async def close(self) -> None:
        writer, self._writer = self._writer, None
        self._reader = None
        self._signing_key = None
        self._session_id = None
        self._database_id = None
        self.roles = []
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except ConnectionError:
                pass

    async def __aenter__(self) -> "InkClient":
        await self.connect()
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        await self.close()

    def load_queries(self, *files: str | Path) -> None:
        if not files:
            raise InkError("At least one IQL query file is required.")
        loaded: dict[str, str] = {}
        for file in files:
            queries = load_query_file(file)
            duplicates = set(loaded) & (set(self._queries) | set(queries))
            duplicate = next(iter(duplicates), None)
            if duplicate is not None:
                raise InkError(f"Duplicate query '{duplicate}'.")
            loaded.update(queries)
        self._queries.update(loaded)

    async def execute(
        self, name: str, parameters: dict[str, object] | None = None
    ) -> QueryResult | AppendResult:
        try:
            statement = self._queries[name]
        except KeyError as error:
            raise InkError(f"Query '{name}' has not been loaded.") from error
        bound = bind_parameters(statement, parameters or {})
        if bound.lstrip().upper().startswith("APPEND"):
            table, data = parse_append(bound)
            return await self.append(table, data)
        return await self.query(bound)

    async def query(self, statement: str) -> QueryResult:
        async with self._operation_lock:
            reader, writer = self._require_connection()
            stream_id = self._allocate_stream_id()
            statement_bytes = statement.encode("utf-8")
            payload = struct.pack("<I", len(statement_bytes)) + statement_bytes
            await self._send(writer, FrameType.QUERY_REQ, stream_id, payload)

            columns: list[str] = []
            rows: list[dict[str, Any]] = []
            while True:
                frame = await read_frame(reader)
                self._check_stream(frame, stream_id)
                if frame.frame_type == FrameType.AUTH_FAIL:
                    raise self._remote_error(frame.payload)
                if frame.frame_type == FrameType.ROW_HEADER:
                    columns = self._decode_columns(frame.payload)
                elif frame.frame_type == FrameType.ROW_DATA:
                    rows.append(self._decode_row(frame.payload))
                elif frame.frame_type == FrameType.QUERY_COMPLETE:
                    if len(frame.payload) < 16:
                        raise InkProtocolError("Ink returned a truncated query summary.")
                    row_count, execution_time = struct.unpack_from("<QQ", frame.payload)
                    return QueryResult(columns, rows, row_count, execution_time)
                else:
                    raise InkProtocolError(
                        f"Unexpected response frame 0x{frame.frame_type:02x} in query."
                    )

    async def append(self, table: str, data: dict[str, object]) -> AppendResult:
        if not isinstance(data, dict):
            raise TypeError("Append data must be a JSON object.")
        table_bytes = table.encode("utf-8")
        if not table_bytes or len(table_bytes) > 0xFFFF:
            raise InkError("Ink table name must contain between 1 and 65535 UTF-8 bytes.")
        data_json = json.dumps(
            data,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        ).encode("utf-8")
        if len(data_json) > 0xFFFFFFFF:
            raise InkError("Append payload exceeds the IWP message limit.")
        payload = struct.pack("<H", len(table_bytes)) + table_bytes
        payload += struct.pack("<I", len(data_json)) + data_json

        async with self._operation_lock:
            reader, writer = self._require_connection()
            stream_id = self._allocate_stream_id()
            await self._send(writer, FrameType.APPEND_INIT, stream_id, payload)
            challenge = await read_frame(reader)
            self._check_stream(challenge, stream_id)
            if challenge.frame_type == FrameType.AUTH_FAIL:
                raise self._remote_error(challenge.payload)
            if challenge.frame_type != FrameType.APPEND_CHALLENGE:
                raise InkProtocolError("Ink returned an unexpected append response.")
            if len(challenge.payload) < 68:
                raise InkProtocolError("Ink returned an incomplete append challenge.")

            lease_token = challenge.payload[:16]
            record_id, timestamp_us = struct.unpack_from("<QQ", challenge.payload, 16)
            record_hash = challenge.payload[32:64]
            signature = self._require_signing_key().sign(record_hash).signature
            await self._send(
                writer,
                FrameType.APPEND_COMMIT,
                stream_id,
                lease_token + signature,
            )

            while True:
                frame = await read_frame(reader)
                self._check_stream(frame, stream_id)
                if frame.frame_type == FrameType.AUTH_FAIL:
                    raise self._remote_error(frame.payload)
                if frame.frame_type == FrameType.QUERY_COMPLETE:
                    return AppendResult(record_id, record_hash.hex(), timestamp_us)
                if frame.frame_type != FrameType.ROW_DATA:
                    raise InkProtocolError(
                        f"Unexpected response frame 0x{frame.frame_type:02x} after append."
                    )

    def _load_signing_key(self) -> SigningKey:
        try:
            content = self.private_key_path.read_bytes()
        except OSError as error:
            raise InkConnectionError(
                f"Unable to read Ink key file '{self.private_key_path}'."
            ) from error
        if len(content) != 32:
            try:
                content = bytes.fromhex(content.decode("ascii").strip())
            except (UnicodeDecodeError, ValueError) as error:
                raise InkAuthenticationError(
                    "Ink key must be a 32-byte raw seed or a 64-character hexadecimal seed."
                ) from error
        if len(content) != 32:
            raise InkAuthenticationError(
                "Ink key must be a 32-byte raw seed or a 64-character hexadecimal seed."
            )
        return SigningKey(content)

    async def _authenticate(self) -> None:
        reader, writer = self._require_streams()
        signing_key = self._require_signing_key()
        await self._send(
            writer,
            FrameType.HELLO_REQ,
            0,
            signing_key.verify_key.encode() + struct.pack("<HI", 1, 0),
        )
        challenge = await read_frame(reader)
        self._check_stream(challenge, 0)
        if challenge.frame_type == FrameType.AUTH_FAIL:
            raise self._remote_error(challenge.payload, authentication=True)
        if challenge.frame_type != FrameType.CHALLENGE or len(challenge.payload) < 68:
            raise InkProtocolError("Ink returned an invalid authentication challenge.")

        database_id = challenge.payload[:16]
        nonce = challenge.payload[16:48]
        session_id = challenge.payload[48:64]
        digest = blake3.blake3(
            b"INK-AUTH-v1" + database_id + nonce + session_id + bytes(32)
        ).digest()
        signature = signing_key.sign(digest).signature
        await self._send(
            writer,
            FrameType.AUTH_RESP,
            0,
            session_id + signature,
        )

        response = await read_frame(reader)
        self._check_stream(response, 0)
        if response.frame_type == FrameType.AUTH_FAIL:
            raise self._remote_error(response.payload, authentication=True)
        if response.frame_type != FrameType.AUTH_OK or len(response.payload) < 20:
            raise InkProtocolError("Ink returned an invalid authentication response.")
        response_session_id = response.payload[:16]
        if response_session_id != session_id:
            raise InkProtocolError("Ink authentication session ID does not match.")
        roles_length = struct.unpack_from("<H", response.payload, 18)[0]
        end = 20 + roles_length
        if len(response.payload) < end:
            raise InkProtocolError("Ink returned a truncated authentication response.")
        try:
            roles = json.loads(response.payload[20:end].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise InkProtocolError("Ink returned invalid role data.") from error
        if not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
            raise InkProtocolError("Ink returned an invalid role list.")
        self._session_id = response_session_id
        self._database_id = database_id
        self.roles = roles

    async def _send(
        self,
        writer: asyncio.StreamWriter,
        frame_type: FrameType,
        stream_id: int,
        payload: bytes,
    ) -> None:
        try:
            writer.write(encode_frame(frame_type, stream_id, payload))
            await writer.drain()
        except (OSError, ConnectionError) as error:
            raise InkConnectionError("Writing to Ink failed.") from error

    def _require_connection(
        self,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if not self.connected:
            raise InkConnectionError("Connect to Ink before executing operations.")
        return self._require_streams()

    def _require_streams(
        self,
    ) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if self._reader is None or self._writer is None:
            raise InkConnectionError("Connect to Ink before executing operations.")
        return self._reader, self._writer

    def _require_signing_key(self) -> SigningKey:
        if self._signing_key is None:
            raise InkAuthenticationError("No Ink signing key has been loaded.")
        return self._signing_key

    def _allocate_stream_id(self) -> int:
        stream_id = self._next_stream_id
        self._next_stream_id = (stream_id + 1) & 0xFFFFFFFF
        if self._next_stream_id == 0:
            self._next_stream_id = 1
        return stream_id

    @staticmethod
    def _check_stream(frame: Frame, stream_id: int) -> None:
        if frame.stream_id != stream_id:
            raise InkProtocolError(
                f"Response stream ID {frame.stream_id} does not match request {stream_id}."
            )

    @staticmethod
    def _remote_error(payload: bytes, authentication: bool = False) -> InkError:
        code, reason = decode_error(payload)
        if authentication:
            return InkAuthenticationError(f"Ink authentication failed ({code}): {reason}")
        return InkRemoteError(code, reason)

    @staticmethod
    def _decode_columns(payload: bytes) -> list[str]:
        if len(payload) < 2:
            raise InkProtocolError("Ink returned an incomplete column header.")
        count = struct.unpack_from("<H", payload)[0]
        offset = 2
        columns: list[str] = []
        for _ in range(count):
            if len(payload) < offset + 2:
                raise InkProtocolError("Ink returned a truncated column header.")
            length = struct.unpack_from("<H", payload, offset)[0]
            offset += 2
            end = offset + length
            if len(payload) < end:
                raise InkProtocolError("Ink returned a truncated column name.")
            try:
                columns.append(payload[offset:end].decode("utf-8"))
            except UnicodeDecodeError as error:
                raise InkProtocolError("Ink returned a non-UTF-8 column name.") from error
            offset = end
        return columns

    @staticmethod
    def _decode_row(payload: bytes) -> dict[str, Any]:
        if len(payload) < 12:
            raise InkProtocolError("Ink returned a truncated row.")
        data_length = struct.unpack_from("<I", payload, 8)[0]
        end = 12 + data_length
        if len(payload) < end:
            raise InkProtocolError("Ink returned a truncated row JSON payload.")
        try:
            row = json.loads(payload[12:end].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise InkProtocolError("Ink returned invalid JSON in a row.") from error
        if not isinstance(row, dict):
            raise InkProtocolError("Ink returned a row that is not a JSON object.")
        return row
