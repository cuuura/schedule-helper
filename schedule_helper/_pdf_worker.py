"""Read bounded PDF bytes on stdin and return offline text extraction on stdout."""

from io import BytesIO
import json
import os
import sys
import unicodedata

MAX_BYTES = 20 * 1024 * 1024
MAX_TEXT = 7500
MAX_PAGES = 30
MAX_MEMORY = 512 * 1024 * 1024


def _has_image(page):
    resources = page.get("/Resources")
    if resources is None:
        return False
    objects = resources.get_object().get("/XObject")
    if objects is None:
        return False
    return any(item.get_object().get("/Subtype") == "/Image" for item in objects.get_object().values())


def extract(data):
    from pypdf import PdfReader, apply_configuration

    with apply_configuration(
        jbig2dec_binary=None, maximum_declared_stream_length=16 * 1024 * 1024,
        zlib_maximum_output_length=16 * 1024 * 1024,
        stream_decoding_work_maximum_length=48 * 1024 * 1024,
        stream_parsing_work_maximum_count=300_000, page_tree_maximum_page_entries=20_000,
    ):
        pdf = PdfReader(BytesIO(data), root_object_recovery_limit=1000, xref_stream_maximum_entries=100_000)
        if pdf.is_encrypted:
            return "", False
        pages = len(pdf.pages)
        partial = pages > MAX_PAGES
        text = ""
        for index in range(min(pages, MAX_PAGES)):
            page = pdf.pages[index]
            whole = page.extract_text() or ""
            whole = "".join(char for char in whole if char in "\r\n\t" or unicodedata.category(char) not in {"Cc", "Cs"}).strip()
            partial |= _has_image(page)
            if not whole:
                continue
            joined = text + ("\n" if text else "") + whole
            if len(joined) >= MAX_TEXT:
                return joined[:MAX_TEXT], partial or index + 1 < pages or len(joined) > MAX_TEXT
            text = joined
        return text, partial


def _clean(value):
    return "".join(ch for ch in value if ch in "\r\n\t" or unicodedata.category(ch) not in {"Cc", "Cs"})


def _xls(data):
    import xlrd

    with xlrd.open_workbook(file_contents=data, on_demand=True) as book:
        rows = []
        length = 0
        for index in range(min(book.nsheets, 20)):
            sheet = book.sheet_by_index(index)
            rows.append(f"[{_clean(sheet.name)}]")
            for row in range(min(sheet.nrows, 2048)):
                fields = []
                for cell in sheet.row_slice(row, end_colx=128):
                    value = cell.value
                    if cell.ctype == xlrd.XL_CELL_DATE:
                        stamp = xlrd.xldate_as_datetime(value, book.datemode)
                        value = stamp.isoformat(sep=" ", timespec="seconds") if stamp.time().isoformat() != "00:00:00" else stamp.date().isoformat()
                    elif cell.ctype == xlrd.XL_CELL_ERROR:
                        value = ""
                    elif cell.ctype == xlrd.XL_CELL_NUMBER and isinstance(value, float) and value.is_integer():
                        value = int(value)
                    fields.append(_clean(str(value)))
                line = "\t".join(fields).rstrip()
                if line:
                    rows.append(line)
                    length += len(line) + 1
                    if length >= MAX_TEXT:
                        return "\n".join(rows)[:MAX_TEXT]
        return "\n".join(rows)[:MAX_TEXT] if length else ""


def _stream(ole, name, limit=MAX_BYTES):
    if not 0 < ole.get_size(name) <= limit:
        raise ValueError("Unsupported stream size")
    with ole.openstream(name) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Stream length exceeded")
    return data


def _doc(ole):
    """Read the main story of an unencrypted Word 97+ file using its piece table."""
    from struct import unpack_from

    document = _stream(ole, "WordDocument")
    ident, version = unpack_from("<HH", document)
    flags = unpack_from("<H", document, 10)[0]
    if ident != 0xA5EC or version < 0xC1 or flags & 0x8100:
        raise ValueError("Unsupported or encrypted Word document")
    csw = unpack_from("<H", document, 32)[0]
    lw = 34 + csw * 2
    cslw = unpack_from("<H", document, lw)[0]
    if cslw < 4:
        raise ValueError("Missing main story length")
    story = unpack_from("<I", document, lw + 14)[0]
    fc_base = lw + 2 + cslw * 4
    if unpack_from("<H", document, fc_base)[0] <= 33 or not story:
        return ""
    start, length = unpack_from("<II", document, fc_base + 2 + 33 * 8)
    table = _stream(ole, "1Table" if flags & 0x0200 else "0Table")
    clx = table[start:start + length]
    if len(clx) != length:
        raise ValueError("Invalid piece table location")
    pos = 0
    while pos < len(clx) and clx[pos] == 1:
        pos += 3 + unpack_from("<H", clx, pos + 1)[0]
    if pos >= len(clx) or clx[pos] != 2:
        raise ValueError("Invalid piece table marker")
    size = unpack_from("<I", clx, pos + 1)[0]
    pieces = clx[pos + 5:pos + 5 + size]
    if len(pieces) != size or size < 16 or (size - 4) % 12:
        raise ValueError("Invalid piece table length")
    count = (size - 4) // 12
    pcd = (count + 1) * 4
    text = []
    remaining = MAX_TEXT
    for index in range(count):
        first, last = unpack_from("<II", pieces, index * 4)
        if last < first or (index == 0 and first):
            raise ValueError("Invalid piece range")
        if first >= story or remaining <= 0:
            break
        chars = min(last, story) - first
        location = unpack_from("<I", pieces, pcd + index * 8 + 2)[0]
        compressed = bool(location & 0x40000000)
        offset = (location & 0x3FFFFFFF) // (2 if compressed else 1)
        width = 1 if compressed else 2
        if location & 0x80000000 or offset + chars * width > len(document):
            raise ValueError("Text location outside document")
        raw = document[offset:offset + min(chars, remaining) * width]
        decoded = raw.decode("cp1252" if compressed else "utf-16-le", errors="replace")
        text.append(decoded)
        remaining -= len(decoded)
    return _clean("".join(text).replace("\x07", "\t").replace("\x0b", "\n").replace("\r", "\n"))


def _hwp(ole):
    """Read HWP v5 BodyText paragraph records without loading embedded objects."""
    import re
    import struct
    import zlib

    header = _stream(ole, "FileHeader", 4096)
    signature = b"HWP Document File"
    if not header.startswith(signature) or header[35] != 5:
        raise ValueError("Only HWP 5 is supported")
    flags = struct.unpack_from("<I", header, 36)[0]
    if flags & 6:
        raise ValueError("Encrypted or distribution HWP")
    sections = []
    for path in ole.listdir():
        match = re.fullmatch(r"Section(\d{1,5})", path[1]) if len(path) == 2 and path[0] == "BodyText" else None
        if match:
            sections.append((int(match[1]), path))
    parts = []
    remaining = MAX_TEXT
    limit = 4 * 1024 * 1024
    budget = 16 * 1024 * 1024
    for _, path in sorted(sections)[:30]:
        data = _stream(ole, path, limit)
        if flags & 1:
            decoder = zlib.decompressobj(-15)
            data = decoder.decompress(data, limit + 1)
            if not decoder.eof or len(data) > limit:
                raise ValueError("Compressed section exceeded its limit")
        budget -= len(data)
        if budget < 0:
            break
        pos = 0
        while pos < len(data) and remaining > 0:
            control = struct.unpack_from("<I", data, pos)[0]
            pos += 4
            tag, size = control & 0x3FF, control >> 20
            if size == 0xFFF:
                size = struct.unpack_from("<I", data, pos)[0]
                pos += 4
            stop = pos + size
            if stop > len(data):
                raise ValueError("Incomplete HWP record")
            if tag == 67:
                if size % 2:
                    raise ValueError("Incomplete HWP character")
                kept = bytearray()
                cursor = pos
                while cursor < stop and len(kept) // 2 < remaining:
                    unit = struct.unpack_from("<H", data, cursor)[0]
                    if unit in range(1, 10) or unit in range(14, 24):
                        if cursor + 16 > stop:
                            raise ValueError("Incomplete HWP control")
                        if unit == 9:
                            kept.extend(b"\t\0")
                        cursor += 16
                    else:
                        if unit >= 32 or unit in (10, 13):
                            kept.extend(data[cursor:cursor + 2])
                        cursor += 2
                paragraph = _clean(kept.decode("utf-16-le", errors="replace")).strip()
                if paragraph:
                    parts.append(paragraph)
                    remaining -= len(paragraph) + 1
            pos = stop
        if remaining <= 0:
            break
    return "\n".join(parts)[:MAX_TEXT]


def extract_legacy(data, extension):
    if extension == ".xls":
        return _xls(data), True
    if extension not in (".doc", ".hwp"):
        raise ValueError("Unknown legacy format")
    import olefile

    with olefile.OleFileIO(BytesIO(data), raise_defects=olefile.DEFECT_INCORRECT) as ole:
        return (_doc(ole) if extension == ".doc" else _hwp(ole)), True


def _binary_stream(number, mode):
    try:
        os.fstat(number)
    except OSError:
        if os.name != "nt":
            raise
        # Windowed packages may not initialize the CRT descriptors for redirected handles.
        import ctypes
        from ctypes import wintypes
        import msvcrt
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetStdHandle.argtypes = (wintypes.DWORD,)
        kernel.GetStdHandle.restype = wintypes.HANDLE
        handle = kernel.GetStdHandle(-10 if number == 0 else -11)
        if not handle or handle == ctypes.c_void_p(-1).value:
            raise OSError("Redirected PDF stream is unavailable.")
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | (os.O_RDONLY if number == 0 else os.O_WRONLY))
        return os.fdopen(fd, mode)
    return os.fdopen(number, mode, closefd=False)


def main(extension=".pdf"):
    try:
        if os.name != "nt":
            import resource
            resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
        with _binary_stream(0, "rb") as source:
            data = source.read(MAX_BYTES + 1)
        text, partial = "", False
        if 0 < len(data) <= MAX_BYTES:
            text, partial = extract(data) if extension == ".pdf" else extract_legacy(data, extension)
    except Exception:
        text, partial = "", False
    try:
        with _binary_stream(1, "wb") as sink:
            sink.write(json.dumps(dict(text=text, partial=partial), ensure_ascii=False).encode("utf-8") + b"\n")
    except OSError:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) == 2 else ".pdf"))
