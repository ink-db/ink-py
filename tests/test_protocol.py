import struct
import unittest
import zlib

from inkpy.errors import InkProtocolError
from inkpy.protocol import FrameType, decode_frame, decode_error, encode_frame


class FrameTests(unittest.TestCase):
    def test_round_trip_and_streaming_offset(self):
        encoded = encode_frame(FrameType.QUERY_REQ, 7, b"SELECT")
        frame, consumed = decode_frame(encoded + b"next")
        self.assertEqual(frame.frame_type, FrameType.QUERY_REQ)
        self.assertEqual(frame.stream_id, 7)
        self.assertEqual(frame.payload, b"SELECT")
        self.assertEqual(consumed, len(encoded))

    def test_rejects_bad_checksums_and_unknown_types(self):
        encoded = bytearray(encode_frame(FrameType.QUERY_REQ, 1, b"x"))
        encoded[14] ^= 0x01
        with self.assertRaises(InkProtocolError):
            decode_frame(bytes(encoded))

        header = struct.pack("<3sBBBII", b"INK", 1, 0x7F, 0, 1, 0)
        encoded = header + struct.pack("<I", zlib.crc32(header)) + struct.pack(
            "<I", zlib.crc32(b"")
        )
        with self.assertRaises(InkProtocolError):
            decode_frame(encoded)

    def test_decodes_remote_error(self):
        reason = "denied".encode()
        self.assertEqual(decode_error(struct.pack("<HH", 0x0403, len(reason)) + reason), (0x0403, "denied"))


if __name__ == "__main__":
    unittest.main()
