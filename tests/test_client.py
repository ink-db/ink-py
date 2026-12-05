import asyncio
import json
import struct
import tempfile
import unittest
from pathlib import Path

import blake3
from nacl.signing import SigningKey

from inkpy import InkClient
from inkpy.protocol import FrameType, encode_frame, read_frame


class ClientTests(unittest.IsolatedAsyncioTestCase):
    async def test_authenticates_queries_and_signs_append(self):
        key = SigningKey(bytes(range(32)))
        database_id = bytes(range(16))
        nonce = bytes(range(32))
        session_id = bytes(range(16, 32))
        record_hash = bytes(reversed(range(32)))
        observed: list[str] = []

        async def server_handler(reader, writer):
            try:
                hello = await read_frame(reader)
                self.assertEqual(hello.frame_type, FrameType.HELLO_REQ)
                self.assertEqual(hello.payload[:32], key.verify_key.encode())
                await self._write(
                    writer,
                    FrameType.CHALLENGE,
                    0,
                    database_id + nonce + session_id + struct.pack("<I", 5000),
                )

                auth = await read_frame(reader)
                digest = blake3.blake3(
                    b"INK-AUTH-v1"
                    + database_id
                    + nonce
                    + session_id
                    + bytes(32)
                ).digest()
                key.verify_key.verify(digest, auth.payload[16:])
                roles = json.dumps(["reader", "writer"]).encode()
                await self._write(
                    writer,
                    FrameType.AUTH_OK,
                    0,
                    session_id + struct.pack("<HH", 1, len(roles)) + roles,
                )

                query = await read_frame(reader)
                observed.append(query.payload[4:].decode())
                stream_id = query.stream_id
                await self._write(
                    writer,
                    FrameType.ROW_HEADER,
                    stream_id,
                    struct.pack("<HH", 1, 2) + b"id",
                )
                row = b'{"amount":3}'
                await self._write(
                    writer,
                    FrameType.ROW_DATA,
                    stream_id,
                    struct.pack("<QI", 1, len(row)) + row,
                )
                await self._write(
                    writer,
                    FrameType.QUERY_COMPLETE,
                    stream_id,
                    struct.pack("<QQ", 1, 250),
                )

                append = await read_frame(reader)
                observed.append(append.payload[2:2 + struct.unpack_from("<H", append.payload)[0]].decode())
                challenge = b"l" * 16 + struct.pack("<QQ", 42, 123456) + record_hash + struct.pack("<I", 5000)
                await self._write(
                    writer,
                    FrameType.APPEND_CHALLENGE,
                    append.stream_id,
                    challenge,
                )
                commit = await read_frame(reader)
                self.assertEqual(commit.payload[:16], b"l" * 16)
                key.verify_key.verify(record_hash, commit.payload[16:])
                await self._write(
                    writer,
                    FrameType.QUERY_COMPLETE,
                    append.stream_id,
                    struct.pack("<QQ", 1, 300),
                )
            finally:
                writer.close()
                await writer.wait_closed()

        server = await asyncio.start_server(server_handler, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        with tempfile.TemporaryDirectory() as directory:
            key_path = Path(directory) / "client.key"
            key_path.write_bytes(bytes(key))
            query_path = Path(directory) / "queries.iql"
            query_path.write_text(
                '-- #{ sales\n'
                '-- # { add\n'
                'APPEND TO "sales" {"amount": :amount}\n'
                '-- # }\n'
                '-- #}\n',
                encoding="utf-8",
            )
            client = InkClient("127.0.0.1", port, key_path)
            try:
                await client.connect()
                self.assertEqual(client.roles, ["reader", "writer"])
                client.load_queries(query_path)
                result = await client.query('READ FROM "sales"')
                self.assertEqual(result.rows, [{"amount": 3}])
                self.assertEqual(result.execution_time_us, 250)
                appended = await client.execute("sales.add", {"amount": 3})
                self.assertEqual(appended.record_id, 42)
                self.assertEqual(appended.record_hash, record_hash.hex())
                self.assertEqual(observed, ['READ FROM "sales"', "sales"])
            finally:
                await client.close()
                server.close()
                await server.wait_closed()

    @staticmethod
    async def _write(writer, frame_type, stream_id, payload):
        writer.write(encode_frame(frame_type, stream_id, payload))
        await writer.drain()


if __name__ == "__main__":
    unittest.main()
