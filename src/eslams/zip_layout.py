"""Structural checks for the single-disk Core ZIP profile.

Follow APPNOTE 4.3.7, 4.3.9, 4.3.12–16 and 4.5.3. ZipFile remains
responsible for decoding names, reading contents and validating CRCs.
"""

from __future__ import annotations

import struct
import zipfile
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import BinaryIO, NamedTuple, cast

_END = struct.Struct("<4s4H2IH")
_LOCATOR = struct.Struct("<4sIQI")
_END64 = struct.Struct("<4sQHHII4Q")
_CENTRAL = struct.Struct("<4s6H3I5H2I")
_LOCAL = struct.Struct("<4s5H3I2H")
_SENTINEL = 0xFFFFFFFF
_BLOCK = 64 * 1024


class ArchiveReadError(ValueError, zipfile.BadZipFile):
    """A user-facing ZIP format error, also compatible with BadZipFile callers."""


@contextmanager
def archive_errors() -> Iterator[None]:
    try:
        yield
    except ArchiveReadError:
        raise
    except (zipfile.BadZipFile, EOFError, zlib.error, struct.error, UnicodeError,
            NotImplementedError, OverflowError) as exc:
        raise ArchiveReadError("artifact archive contains invalid ZIP data or CRC") from exc


def _require(ok: bool, field: str) -> None:
    if not ok:
        raise ArchiveReadError(f"invalid artifact archive {field}")


def _read(stream: BinaryIO, length: int) -> bytes:
    data = stream.read(length)
    _require(len(data) == length, "record length")
    return data


def _directory(stream: BinaryIO, limit: int) -> tuple[int, int, int]:
    length = stream.seek(0, 2)
    _require(length <= limit, "compressed-byte limit")
    _require(length >= _END.size, "end record")
    boundary = length - _END.size
    stream.seek(boundary)
    tag, disk, start, on_disk, count, size, offset, comment = _END.unpack(_read(stream, _END.size))
    _require(tag == b"PK\x05\x06" and comment == 0, "end record or archive comment")
    _require(disk == start == 0, "disk number")
    if boundary >= _LOCATOR.size:
        stream.seek(boundary - _LOCATOR.size)
        marker, volume, position, disks = _LOCATOR.unpack(_read(stream, _LOCATOR.size))
        if marker == b"PK\x06\x07":
            boundary -= _LOCATOR.size + _END64.size
            _require(volume == 0 and disks == 1 and boundary == position, "ZIP64 locator")
            stream.seek(position)
            signature, n, _, _, d, first, local, total, span, base = _END64.unpack(
                _read(stream, _END64.size)
            )
            _require(signature == b"PK\x06\x06" and n == 44, "ZIP64 end record")
            _require(d == first == 0, "ZIP64 disk number")
            _require(local == total and count in {total, 65535}
                     and on_disk in {total, 65535}, "ZIP64 entry count")
            _require(size in {span, _SENTINEL} and offset in {base, _SENTINEL},
                     "ZIP64 central directory")
            count, size, offset, on_disk = total, span, base, local
        else:
            _require(count != 65535 and on_disk != 65535, "entry count")
    _require(count == on_disk and count > 0, "entry count")
    _require(offset + size == boundary, "central directory extent")
    return offset, boundary, count


def _sizes(extra: bytes, *values: int) -> tuple[list[int], bool]:
    """Expand only fields whose corresponding header contains a ZIP64 marker."""
    wide: bytes | None = None
    pos = 0
    while pos < len(extra):
        kind, size = struct.unpack_from("<HH", extra, pos)
        pos += 4
        _require(pos + size <= len(extra), "extra field length")
        if kind == 1:
            _require(wide is None and size > 0, "ZIP64 extra field")
            wide = extra[pos:pos + size]
        pos += size
    indexes = [index for index, value in enumerate(values) if value == _SENTINEL]
    if wide is not None and not indexes and len(values) == 2:
        # Python 3.10 force_zip64 emits the same lengths twice locally,
        # including two zeroes for a descriptor-backed stream.
        _require(len(wide) == 16 and struct.unpack("<QQ", wide) == values, "ZIP64 local sizes")
        return list(values), True
    _require(len(wide or b"") == 8 * len(indexes), "ZIP64 field sizes")
    expanded = list(values)
    for index, (value,) in zip(indexes, struct.iter_unpack("<Q", wide or b"")):
        expanded[index] = value
    return expanded, wide is not None


class _Header(NamedTuple):
    version: int
    clock: int
    date: int
    wide_offset_only: bool


def _central_entry(stream: BinaryIO, member: zipfile.ZipInfo) -> _Header:
    (tag, _, version, flags, method, clock, date, crc, compressed, size, name_len, extra_len,
     comment_len, disk, _, _, offset) = _CENTRAL.unpack(_read(stream, _CENTRAL.size))
    _require(tag == b"PK\x01\x02" and disk == 0, "central header or member disk")
    name = _read(stream, name_len)
    extra = _read(stream, extra_len)
    _read(stream, comment_len)
    wide_offset_only = offset == _SENTINEL and _SENTINEL not in (size, compressed)
    (size, compressed, offset), _ = _sizes(extra, size, compressed, offset)
    encoding = "utf-8" if flags & 0x800 else "cp437"
    _require(name.decode(encoding) == member.orig_filename and flags == member.flag_bits,
             "central name or flags")
    _require((size, compressed, crc, method, offset) == (
        member.file_size, member.compress_size, member.CRC,
        member.compress_type, member.header_offset,
    ), "central member metadata")
    _require(method in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}, "compression method")
    _require(flags & ~0x80E == 0, "unsupported flags")
    try:
        datetime(*member.date_time)
    except ValueError as exc:
        raise ArchiveReadError("invalid artifact archive member timestamp") from exc
    return _Header(version, clock, date, wide_offset_only)


def _check_deflate(stream: BinaryIO, compressed: int, declared: int) -> None:
    """Bound raw inflation independently of ZipExtFile's declared-size view."""
    decoder = zlib.decompressobj(-zlib.MAX_WBITS)
    remaining = compressed
    produced = 0
    while remaining:
        block = _read(stream, min(remaining, _BLOCK))
        remaining -= len(block)
        while block:
            decoded = decoder.decompress(block, min(_BLOCK, declared + 1 - produced))
            produced += len(decoded)
            _require(produced <= declared and not decoder.unused_data, "DEFLATE extent")
            _require(bool(decoded) or len(decoder.unconsumed_tail) < len(block), "DEFLATE progress")
            block = decoder.unconsumed_tail
    _require(decoder.eof and produced == declared, "DEFLATE size")


def _local_entry(
    stream: BinaryIO, member: zipfile.ZipInfo, boundary: int, central: _Header,
) -> None:
    stream.seek(member.header_offset)
    (tag, version, flags, method, clock, date, crc, packed, plain,
     name_len, extra_len) = _LOCAL.unpack(_read(stream, _LOCAL.size))
    _require(tag == b"PK\x03\x04" and (clock, date) == (central.clock, central.date),
             "local header signature or timestamp")
    # A large offset lives only in the directory. Python's writer then uses
    # version 45 there while retaining version 20 for a small local record.
    _require(version == central.version or (
        central.wide_offset_only and central.version == 45 and version == 20
    ), "local header version")
    _require(flags == member.flag_bits and method == member.compress_type, "local flags or method")
    encoding = "utf-8" if flags & 0x800 else "cp437"
    _require(_read(stream, name_len).decode(encoding) == member.orig_filename, "local name")
    (size, compressed), wide = _sizes(_read(stream, extra_len), plain, packed)
    actual = (member.CRC, member.compress_size, member.file_size)
    descriptor = bool(flags & 8)
    for given, expected in zip((crc, compressed, size), actual):
        _require(given == expected or (descriptor and given == 0), "local CRC or sizes")
    end = stream.tell() + member.compress_size
    _require(end <= boundary, "member extent")
    if member.is_dir():
        _require(actual == (0, 0, 0), "directory content")
    elif method == zipfile.ZIP_STORED:
        _require(member.file_size == member.compress_size, "stored member size")
    else:
        _check_deflate(stream, member.compress_size, member.file_size)
    if descriptor:
        stream.seek(end)
        layout = struct.Struct("<IQQ" if wide else "<III")
        if boundary - end == layout.size + 4:
            _require(_read(stream, 4) == b"PK\x07\x08", "descriptor signature")
        _require(boundary - stream.tell() == layout.size, "descriptor length")
        _require(layout.unpack(_read(stream, layout.size)) == actual, "descriptor CRC or sizes")
    else:
        _require(end == boundary, "member extent")


def validate_layout(archive: zipfile.ZipFile, *, archive_limit: int) -> None:
    """Check contiguous records after the caller has bounded member sizes."""
    stream = cast(BinaryIO, archive.fp)
    with archive_errors():
        start, end, count = _directory(stream, archive_limit)
        members = archive.infolist()
        _require(len(members) == count, "central directory entry count")
        stream.seek(start)
        rows = [(member, _central_entry(stream, member)) for member in members]
        _require(stream.tell() == end, "central directory size")
        rows.sort(key=lambda row: row[0].header_offset)
        _require(rows[0][0].header_offset == 0, "first member offset")
        for index, (member, entry) in enumerate(rows):
            boundary = rows[index + 1][0].header_offset if index + 1 < len(rows) else start
            _local_entry(stream, member, boundary, entry)
