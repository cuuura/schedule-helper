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


def main():
    try:
        if os.name != "nt":
            import resource
            resource.setrlimit(resource.RLIMIT_AS, (MAX_MEMORY, MAX_MEMORY))
        with _binary_stream(0, "rb") as source:
            data = source.read(MAX_BYTES + 1)
        text, partial = extract(data) if 0 < len(data) <= MAX_BYTES else ("", False)
    except Exception:
        text, partial = "", False
    try:
        with _binary_stream(1, "wb") as sink:
            sink.write(json.dumps(dict(text=text, partial=partial), ensure_ascii=False).encode("utf-8") + b"\n")
    except OSError:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
