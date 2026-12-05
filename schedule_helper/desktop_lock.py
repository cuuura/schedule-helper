"""Use the existing desktop application's exclusive database lock on Windows."""
import contextlib
import ctypes
import os


@contextlib.contextmanager
def database_lock(path):
    if os.name == "nt":
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        create.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = create(str(path)+".lock", 0xC0000000, 0, None, 4, 0x80, None)
        if handle == ctypes.c_void_p(-1).value:
            raise OSError(ctypes.get_last_error(), "업무 DB를 열 수 없습니다. 같은 DB의 실행 창과 쓰기 권한을 확인하세요.")
        try:
            yield
        finally:
            kernel.CloseHandle(handle)
    else:
        import fcntl
        with open(str(path)+".lock", "a+b") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
