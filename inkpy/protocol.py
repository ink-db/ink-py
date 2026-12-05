
import asyncio
import struct
import zlib
from dataclasses import dataclass
from enum import IntEnum

from inkpy.errors import InkConnectionError, InkProtocolError

MAGIC = b"INK"
VERSION = 1
HEADER_SIZE = 18
TRAILER_SIZE = 4
MAX_PAYLOAD_SIZE = 64 * 1024 * 1024
FLAG_COMPRESSED = 0x02


class FrameType(IntEnum):
    HELLO_REQ = 0x01
    CHALLENGE = 0x02
    AUTH_RESP = 0x03
    AUTH_OK = 0x04
    AUTH_FAIL = 0x05
    QUERY_REQ = 0x10
    ROW_HEADER = 0x11
    ROW_DATA = 0x12
    QUERY_COMPLETE = 0x13
    REQ_CANCEL = 0x14
    APPEND_INIT = 0x15
    APPEND_CHALLENGE = 0x16
    APPEND_COMMIT = 0x17
    TREE_HEAD_REQ = 0x24
    TREE_HEAD_RESP = 0x25
    PROOF_REQ = 0x26
    PROOF_RESP = 0x27
    HEARTBEAT_PING = 0x3A
    HEARTBEAT_PONG = 0x3B


@dataclass(frozen=True)
class Frame:
    frame_type: FrameType
    flags: int
    stream_id: int
    payload: bytes


def encode_frame(
    frame_type: FrameType,
    stream_id: int,
    payload: bytes,
    flags: int = 0,
) -> bytes:
    if not 0 <= stream_id <= 0xFFFFFFFF:
        raise InkProtocolError("Stream ID must fit in an unsigned 32-bit integer.")
    if len(payload) > MAX_PAYLOAD_SIZE:
        raise InkProtocolError("Frame payload exceeds the 64 MiB protocol limit.")
    if not 0 <= flags <= 0xFF:
        raise InkProtocolError("Frame flags must fit in one byte.")

    header = struct.pack(
        "<3sBBBII",
        MAGIC,
        VERSION,
        int(frame_type),
        flags,
        stream_id,
        len(payload),
    )
    return (
        header
        + struct.pack("<I", zlib.crc32(header))
        + payload
        + struct.pack("<I", zlib.crc32(payload))
    )


def decode_frame(data: bytes) -> tuple[Frame, int]:
    if len(data) < HEADER_SIZE:
        raise InkProtocolError("Incomplete IWP frame header.")

    magic, version, raw_type, flags, stream_id, payload_length, header_crc = (
        struct.unpack("<3sBBBIII", data[:HEADER_SIZE])
    )
    if magic != MAGIC:
        raise InkProtocolError("Invalid IWP frame magic.")
    if version != VERSION:
        raise InkProtocolError(f"Unsupported IWP version: {version}.")
    try:
        frame_type = FrameType(raw_type)
    except ValueError as error:
        raise InkProtocolError(f"Unknown IWP frame type: 0x{raw_type:02x}.") from error
    if payload_length > MAX_PAYLOAD_SIZE:
        raise InkProtocolError("Frame payload exceeds the 64 MiB protocol limit.")
    if zlib.crc32(data[:14]) != header_crc:
        raise InkProtocolError("IWP frame header checksum mismatch.")

    frame_length = HEADER_SIZE + payload_length + TRAILER_SIZE
    if len(data) < frame_length:
        raise InkProtocolError("Incomplete IWP frame payload.")
    payload = data[HEADER_SIZE : HEADER_SIZE + payload_length]
    payload_crc = struct.unpack_from("<I", data, HEADER_SIZE + payload_length)[0]
    if zlib.crc32(payload) != payload_crc:
        raise InkProtocolError("IWP frame payload checksum mismatch.")
    if flags & FLAG_COMPRESSED:
        raise InkProtocolError("Compressed IWP frames are not supported.")
    return Frame(frame_type, flags, stream_id, payload), frame_length


async def read_frame(reader: asyncio.StreamReader) -> Frame:
    try:
        header = await reader.readexactly(HEADER_SIZE)
        magic, version, raw_type, flags, stream_id, payload_length, header_crc = struct.unpack(
            "<3sBBBIII", header
        )
        if magic != MAGIC:
            raise InkProtocolError("Invalid IWP frame magic.")
        if version != VERSION:
            raise InkProtocolError(f"Unsupported IWP version: {version}.")
        if payload_length > MAX_PAYLOAD_SIZE:
            raise InkProtocolError("Frame payload exceeds the 64 MiB protocol limit.")
        if zlib.crc32(header[:14]) != header_crc:
            raise InkProtocolError("IWP frame header checksum mismatch.")
        try:
            FrameType(raw_type)
        except ValueError as error:
            raise InkProtocolError(
                f"Unknown IWP frame type: 0x{raw_type:02x}."
            ) from error
        trailer = await reader.readexactly(payload_length + TRAILER_SIZE)
    except asyncio.IncompleteReadError as error:
        raise InkConnectionError("Ink closed the connection during a frame.") from error
    except OSError as error:
        raise InkConnectionError("Reading from Ink failed.") from error

    frame, _ = decode_frame(header + trailer)
    if frame.stream_id != stream_id or frame.flags != flags:
        raise InkProtocolError("IWP frame header changed while it was being read.")
    return frame


def decode_error(payload: bytes) -> tuple[int, str]:
    if len(payload) < 4:
        raise InkProtocolError("Ink returned an incomplete error response.")
    code, reason_length = struct.unpack_from("<HH", payload)
    end = 4 + reason_length
    if len(payload) < end:
        raise InkProtocolError("Ink returned a truncated error response.")
    try:
        reason = payload[4:end].decode("utf-8")
    except UnicodeDecodeError as error:
        raise InkProtocolError("Ink returned a non-UTF-8 error message.") from error
    return code, reason
