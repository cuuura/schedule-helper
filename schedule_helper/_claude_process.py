"""Run the verified CLI with private pipes and bounded process lifetime."""

import ctypes
from contextlib import contextmanager
import os
from pathlib import Path
from queue import Empty, Full, Queue
import signal
import subprocess
from threading import Event, Thread
from time import monotonic

MAX_LINE = 512 * 1024


class ProcessInterrupted(Exception):
    def __init__(self, code):
        self.code = code


class Deadline:
    def __init__(self, duration, cancel, *, gate=None):
        self.end = monotonic() + duration
        self.cancel = cancel
        self.gate = gate

    def check(self):
        if self.gate is not None:
            self.gate()
        if self.cancel is not None and self.cancel.is_set():
            raise ProcessInterrupted("cancelled")
        left = self.end - monotonic()
        if left <= 0:
            raise ProcessInterrupted("timeout")
        return min(0.1, left)

    def receive(self, queue):
        while True:
            try:
                return queue.get(timeout=self.check())
            except Empty:
                continue


if os.name == "nt":
    import msvcrt
    from ctypes import wintypes as wt

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    def _function(name, result, *arguments):
        function = getattr(_kernel, name)
        function.restype = result
        function.argtypes = arguments
        return function

    class _BasicLimits(ctypes.Structure):
        _fields_ = [
            ("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
            ("flags", wt.DWORD), ("min_working_set", ctypes.c_size_t),
            ("max_working_set", ctypes.c_size_t), ("active_processes", wt.DWORD),
            ("affinity", ctypes.c_size_t), ("priority", wt.DWORD), ("scheduling_class", wt.DWORD),
        ]

    class _IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_ulonglong) for name in (
            "read_ops", "write_ops", "other_ops", "read_bytes", "write_bytes", "other_bytes",
        )]

    class _Limits(ctypes.Structure):
        _fields_ = [
            ("basic", _BasicLimits), ("io", _IoCounters),
            ("process_memory", ctypes.c_size_t), ("job_memory", ctypes.c_size_t),
            ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t),
        ]

    class _ThreadEntry(ctypes.Structure):
        _fields_ = [
            ("size", wt.DWORD), ("usage", wt.DWORD), ("thread_id", wt.DWORD),
            ("owner_id", wt.DWORD), ("base_priority", wt.LONG),
            ("delta_priority", wt.LONG), ("flags", wt.DWORD),
        ]

    _wait_handle = _function("WaitForSingleObject", wt.DWORD, wt.HANDLE, wt.DWORD)
    _close = _function("CloseHandle", wt.BOOL, wt.HANDLE)
    _create_job = _function("CreateJobObjectW", wt.HANDLE, wt.LPVOID, wt.LPCWSTR)
    _set_job = _function("SetInformationJobObject", wt.BOOL, wt.HANDLE, ctypes.c_int, wt.LPVOID, wt.DWORD)
    _assign_job = _function("AssignProcessToJobObject", wt.BOOL, wt.HANDLE, wt.HANDLE)
    _open_process = _function("OpenProcess", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
    _snapshot = _function("CreateToolhelp32Snapshot", wt.HANDLE, wt.DWORD, wt.DWORD)
    _thread_first = _function("Thread32First", wt.BOOL, wt.HANDLE, ctypes.POINTER(_ThreadEntry))
    _thread_next = _function("Thread32Next", wt.BOOL, wt.HANDLE, ctypes.POINTER(_ThreadEntry))
    _open_thread = _function("OpenThread", wt.HANDLE, wt.DWORD, wt.BOOL, wt.DWORD)
    _resume_thread = _function("ResumeThread", wt.DWORD, wt.HANDLE)
    _create_file = _function("CreateFileW", wt.HANDLE, wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
                             wt.DWORD, wt.DWORD, wt.HANDLE)
    _invalid_handle = ctypes.c_void_p(-1).value

    def _primary_thread(pid):
        snapshot = _snapshot(0x00000004, 0)  # TH32CS_SNAPTHREAD is system-wide.
        if snapshot == _invalid_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            entry = _ThreadEntry()
            entry.size = ctypes.sizeof(entry)
            found = []
            present = _thread_first(snapshot, ctypes.byref(entry))
            while present:
                if entry.owner_id == pid:
                    found.append(entry.thread_id)
                entry.size = ctypes.sizeof(entry)
                present = _thread_next(snapshot, ctypes.byref(entry))
            if len(found) != 1:
                raise OSError("Expected one suspended CLI thread.")
            return found[0]
        finally:
            _close(snapshot)

    class _WindowsJob:
        def __init__(self, memory_limit=None, single_process=True):
            self.handle = _create_job(None, None)
            if not self.handle:
                raise ctypes.WinError(ctypes.get_last_error())
            limits = _Limits()
            # No breakaway, keep exactly one active process, and kill it if the app exits.
            limits.basic.flags = 0x00000008 | 0x00002000
            if single_process:
                limits.basic.active_processes = 1
            else:
                limits.basic.flags &= ~0x00000008  # Allow the CLI's own helper processes; the job still ends them all.
            if memory_limit:
                limits.basic.flags |= 0x00000100
                limits.process_memory = memory_limit
            if not _set_job(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
                error = ctypes.WinError(ctypes.get_last_error())
                self.close()
                raise error

        def attach_and_resume(self, pid):
            process = _open_process(0x0100 | 0x0001, False, pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
            if not process:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if not _assign_job(self.handle, process):
                    raise ctypes.WinError(ctypes.get_last_error())
            finally:
                _close(process)
            thread = _open_thread(0x0002, False, _primary_thread(pid))  # THREAD_SUSPEND_RESUME
            if not thread:
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                if _resume_thread(thread) != 1:
                    raise OSError("The CLI could not resume its suspended primary thread.")
            finally:
                _close(thread)

        def close(self):
            if self.handle:
                _close(self.handle)
                self.handle = None

    @contextmanager
    def open_executable(path):
        # Deny concurrent writes and renames while measuring and launching this file.
        handle = _create_file(str(path), 0x80000000, 0x00000001, None, 3, 0x80, None)
        if handle == _invalid_handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except OSError:
            _close(handle)
            raise
        with os.fdopen(fd, "rb") as source:
            yield source

else:
    @contextmanager
    def open_executable(path):
        # A held inode also prevents path replacement from changing what is launched.
        with Path(path).open("rb") as source:
            yield source


class CliProcess:
    def __init__(self, command, executable, cwd, env, deadline, executable_fd=None, *, memory_limit=None,
                 merge_errors=False, max_line=MAX_LINE, capture_errors=False, single_process=True):
        if type(max_line) is not int or not 1 <= max_line <= 32 * 1024 * 1024:
            raise ValueError("Invalid CLI output line limit.")
        self.deadline = deadline
        self.stop = Event()
        self.max_line = max_line
        self.lines = Queue(maxsize=2 if max_line > MAX_LINE else 12)
        self.process = None
        self.job = None
        self.reader = self.writer = self.error_reader = None
        self._errors = bytearray()
        try:
            self.deadline.check()
            options = {}
            if os.name == "nt":
                self.job = _WindowsJob(memory_limit, single_process)
                options["creationflags"] = subprocess.CREATE_NO_WINDOW | 0x00000004  # CREATE_SUSPENDED
            else:
                options["start_new_session"] = True
                if executable_fd is not None:
                    options["pass_fds"] = (executable_fd,)
            self.process = subprocess.Popen(
                command, executable=executable, cwd=cwd, env=env, stdin=subprocess.PIPE,
                stdout=subprocess.PIPE, stderr=(subprocess.STDOUT if merge_errors else
                                                        subprocess.PIPE if capture_errors else subprocess.DEVNULL),
                close_fds=True, **options,
            )
            if self.job is not None:
                self.job.attach_and_resume(self.process.pid)
            self.reader = Thread(target=self._read, name="CLI stdout", daemon=True)
            self.reader.start()
            if capture_errors and not merge_errors:
                self.error_reader = Thread(target=self._read_errors, name="CLI stderr", daemon=True)
                self.error_reader.start()
        except BaseException:
            self.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def _offer(self, item):
        while not self.stop.is_set():
            try:
                self.lines.put(item, timeout=0.1)
                return
            except Full:
                continue

    def _read(self):
        try:
            while not self.stop.is_set():
                line = self.process.stdout.readline(self.max_line + 1)
                if len(line) > self.max_line:
                    self._offer(ProcessInterrupted("invalid_response"))
                    return
                self._offer(line or None)
                if not line:
                    return
        except (OSError, ValueError):
            self._offer(ProcessInterrupted("cli_error"))

    def _read_errors(self):
        # Keep the first 64 KiB of diagnostics and keep draining so the CLI never blocks on a full pipe.
        try:
            while chunk := self.process.stderr.read(4096):
                if len(self._errors) < 65536:
                    self._errors += chunk[:65536 - len(self._errors)]
        except (OSError, ValueError):
            pass

    def errors(self):
        """The standard error captured so far (after the process ends, all of it up to 64 KiB)."""
        if self.error_reader is not None:
            self.error_reader.join(timeout=1.0)
        return bytes(self._errors)

    def read(self):
        item = self.deadline.receive(self.lines)
        if isinstance(item, ProcessInterrupted):
            raise item
        return item

    def send(self, packet):
        self.deadline.check()
        completed = Queue(maxsize=1)

        def write():
            try:
                self.deadline.check()
            except Exception as error:
                completed.put(error)
                return
            try:
                if packet is None:
                    self.process.stdin.close()
                else:
                    self.process.stdin.write(packet)
                    self.process.stdin.flush()
                completed.put(None)
            except (OSError, ValueError):
                completed.put(ProcessInterrupted("cli_error"))

        self.writer = Thread(target=write, name="CLI stdin", daemon=True)
        self.writer.start()
        result = self.deadline.receive(completed)
        if result is not None:
            raise result

    def wait(self):
        while True:
            try:
                return self.process.wait(timeout=self.deadline.check())
            except subprocess.TimeoutExpired:
                continue

    def close(self):
        self.stop.set()
        if self.job is not None:
            self.job.close()
        if self.process is None:
            return
        if os.name != "nt":
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        elif self.process.poll() is None:
            # Also covers attach failure before the process entered the job.
            self.process.kill()
        if os.name == "nt":
            # TerminateProcess and closing a kill-on-close Job are asynchronous.
            # Wait on the actual kernel object before reporting a finished cancellation.
            result = _wait_handle(int(self.process._handle), 5000)
            if result != 0:
                raise OSError("Windows CLI process termination could not be confirmed.")
        self.process.wait(timeout=2)
        # Never acquire a buffered stream's lock while its worker is blocked.
        pipes = [(self.writer, self.process.stdin), (self.reader, self.process.stdout)]
        if self.process.stderr is not None:
            pipes.append((self.error_reader, self.process.stderr))
        for worker, pipe in pipes:
            if worker is not None:
                worker.join(timeout=0.2)
            if worker is None or not worker.is_alive():
                pipe.close()
