"""Generated PNGs and assertions shared by model-request loopback tests."""
import base64
import random
import struct
import zlib


def sample_png(seed):
    rng = random.Random(seed)
    width, height = rng.randint(2, 15), rng.randint(2, 15)

    def chunk(kind, value):
        return (struct.pack(">I", len(value)) + kind + value
                + struct.pack(">I", zlib.crc32(kind + value)))

    pixels = b"".join(b"\x00" + rng.randbytes(width * 3) for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def image_urls(request):
    return [p["image_url"]["url"] for msg in request["messages"] if isinstance(msg["content"], list)
            for p in msg["content"] if p.get("type") == "image_url"]


def check_read(requests, original):
    expected = "data:image/png;base64," + base64.b64encode(original).decode()
    assert len(requests) == 2, f"Expected one read and its continuation, got {len(requests)} requests"
    assert image_urls(requests[0]) == []
    assert image_urls(requests[1]) == [expected], "Continuation did not contain the archived PNG as an image"
