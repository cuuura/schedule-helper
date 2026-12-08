"""Content-free trace of one analysis attempt: message kind names, counts and timings only.

The provider adapters call the module-level helpers while a worker thread has a trace active; with no active trace
every helper does nothing. Nothing here stores payloads, source text, tokens or account identifiers.
"""
from contextlib import contextmanager
import json
import re
import threading
from time import monotonic

NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_./:-]{0,79}")
MAX_KINDS = 24
# Dropped-part labels of the lenient receipt parser, as stable reason codes.
REASONS = {
    "20건 초과": "over_limit", "형식이 맞지 않는 업무 제안": "task_format", "마감 시각·조건": "time_condition",
    "기간·일정": "schedule", "분류 근거": "category", "업무 묶음": "group", "공문 정보": "document",
    "참고용 안내": "notice",
}
FLAG = re.compile(r"--?[A-Za-z][A-Za-z0-9-]{0,40}(?::[A-Za-z0-9_.]{1,60})?")
MAX_FLAGS = 40
STDERR_LIMIT = 500
UNKNOWN = "(이름 확인 불가)"
RESPONSE = "(요청 응답)"
SENTINELS = (UNKNOWN, RESPONSE)
_local = threading.local()


def is_name(value):
    return isinstance(value, str) and NAME.fullmatch(value) is not None


def is_kind(value):
    return is_name(value) or value in SENTINELS


class AnalysisTrace:
    def __init__(self, engine):
        self.engine = engine
        self.cli_version = None
        self.counts = {}
        self.tasks = None
        self.rejected = {}
        self.registered = None
        self.review = None
        self.command = None
        self.flags = []
        self.option_problems = []
        self.exit_code = None
        self.stderr = None
        self.marks = {"start": monotonic()}
        self._lock = threading.Lock()
        self._collect = False

    def mark(self, label):
        with self._lock:
            self.marks.setdefault(label, monotonic())

    def count(self, name):
        if not is_kind(name):
            name = UNKNOWN
        with self._lock:
            if name in self.counts or len(self.counts) < MAX_KINDS:
                self.counts[name] = self.counts.get(name, 0) + 1

    def command_kind(self, kind):
        if self.command is None and isinstance(kind, str):
            self.command = kind[:40]

    def command_flags(self, flags):
        """Option names of the latest command line (never their values)."""
        with self._lock:
            self.flags = [flag for flag in flags if isinstance(flag, str) and FLAG.fullmatch(flag)][:MAX_FLAGS]

    def option_problem(self, flag):
        with self._lock:
            if (isinstance(flag, str) and (FLAG.fullmatch(flag) or flag == "(unknown)")
                    and flag not in self.option_problems and len(self.option_problems) < 8):
                self.option_problems.append(flag)

    def exit_status(self, code, stderr_summary):
        with self._lock:
            self.exit_code = code if type(code) is int and -2_000_000_000 < code < 2_000_000_000 else None
            self.stderr = stderr_summary[:STDERR_LIMIT] if isinstance(stderr_summary, str) else None

    def version(self, value):
        if isinstance(value, str) and self.cli_version is None:
            self.cli_version = value

    def set_results(self, *, registered, review):
        self.registered, self.review = registered, review

    def response(self, raw, *, wire):
        """Count the response's tasks and the parts the lenient parser drops, by reason code."""
        try:
            data = json.loads(raw)
            tasks = data.get("tasks") if isinstance(data, dict) else None
            self.tasks = len(tasks) if isinstance(tasks, list) and len(tasks) <= 1000 else None
        except (TypeError, ValueError, RecursionError):
            return
        try:
            if wire:
                from .codex_registration import parse_saved_receipt as parse
            else:
                from .claude import parse_receipt as parse
            self._collect = True
            try:
                with active(self):
                    parse(raw, lenient=True)
            finally:
                self._collect = False
        except ValueError:
            pass

    def durations(self):
        """Milliseconds per phase, named by the mark each phase starts at, plus the total."""
        with self._lock:
            marks = sorted(self.marks.items(), key=lambda pair: pair[1])
        names = {"start": "preparation", "sent": "response", "received": "validation"}
        result = {}
        for (label, begin), (_next, end) in zip(marks, marks[1:]):
            if label in names:
                result[names[label]] = max(0, round((end - begin) * 1000))
        if len(marks) > 1:
            result["total"] = max(0, round((marks[-1][1] - marks[0][1]) * 1000))
        return result


@contextmanager
def active(trace):
    previous = getattr(_local, "trace", None)
    _local.trace = trace
    try:
        yield trace
    finally:
        _local.trace = previous


def activate(trace):
    """Bind a trace to the calling worker thread for the rest of its life."""
    _local.trace = trace


def current():
    return getattr(_local, "trace", None)


def _call(method, *args):
    trace = current()
    if trace is not None:
        getattr(trace, method)(*args)


def count(name):
    _call("count", name)


def mark(label):
    _call("mark", label)


def version(value):
    _call("version", value)


def command_kind(kind):
    _call("command_kind", kind)


def command_flags(flags):
    _call("command_flags", flags)


def option_problem(flag):
    _call("option_problem", flag)


def exit_status(code, stderr_summary):
    _call("exit_status", code, stderr_summary)


def drop(label):
    """A lenient parse dropped a part; counted only while a trace is summarising a response."""
    trace = current()
    if trace is not None and trace._collect and (code := REASONS.get(label)):
        trace.rejected[code] = trace.rejected.get(code, 0) + 1
