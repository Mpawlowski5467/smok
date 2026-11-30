import hashlib
import inspect
from unittest.mock import patch

from digesting.core import digest_chunks
from digesting.files import digest_file

for alg in ["sha256", "sha512"]:
    for chunks in [[], [b""], [b"a", b"", b"bc"], [bytes(range(256))] * 10]:
        assert digest_chunks(iter(chunks), alg) == hashlib.new(alg, b"".join(chunks)).hexdigest()


class Untouched:
    def __iter__(self):
        raise AssertionError("consumed before validation")


for bad in ["md5", "SHA256", "", None, [], {}]:
    try:
        digest_chunks(Untouched(), bad)
    except ValueError:
        pass
    else:
        raise AssertionError("invalid algorithm")
for bad in ["x", bytearray(b"a"), None, 1]:
    try:
        digest_chunks([b"ok", bad])
    except ValueError:
        pass
    else:
        raise AssertionError("invalid chunk")


class Stream:
    def __init__(self, size=2):
        self.raw = b"abcdefg"
        self.closed = False
        self.sizes = []
        self.size = size

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self.closed = True

    def read(self, size=-1):
        assert size == self.size
        self.sizes.append(size)
        chunk, self.raw = self.raw[:size], self.raw[size:]
        return chunk


open_signature = inspect.signature(open)
for options, algorithm, size in [
    ({}, "sha256", 65536),
    ({"algorithm": "sha512", "chunk_size": 2}, "sha512", 2),
]:
    stream = Stream(size)
    with patch("builtins.open", return_value=stream) as opening:
        assert digest_file("sample", **options) == hashlib.new(algorithm, b"abcdefg").hexdigest()
    assert opening.call_count == 1
    arguments = open_signature.bind(*opening.call_args.args, **opening.call_args.kwargs)
    arguments.apply_defaults()
    assert arguments.arguments["file"] == "sample"
    assert arguments.arguments["mode"] in {"rb", "br"}
    assert stream.closed and len(stream.sizes) >= (7 + size - 1) // size


read_error = OSError("fixture read failure")


class FailingStream(Stream):
    def read(self, size=-1):
        raise read_error


stream = FailingStream()
with patch("builtins.open", return_value=stream):
    try:
        digest_file("sample", chunk_size=2)
    except OSError as error:
        assert error is read_error
    else:
        raise AssertionError("read error swallowed")
assert stream.closed, "file left open after a read error"

open_error = OSError("fixture open failure")
with patch("builtins.open", side_effect=open_error):
    try:
        digest_file("missing")
    except OSError as error:
        assert error is open_error
    else:
        raise AssertionError("open error swallowed")
for size in [True, False, 0, -1, 2.5, "2", None]:
    with patch("builtins.open", side_effect=AssertionError("opened before validation")):
        try:
            digest_file("missing", chunk_size=size)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid size")
for algorithm in ["md5", "SHA256", "", None, [], {}]:
    with patch("builtins.open", side_effect=AssertionError("opened before validation")):
        try:
            digest_file("missing", algorithm=algorithm)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid file algorithm")
