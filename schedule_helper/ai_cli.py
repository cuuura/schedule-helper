"""One-shot AI CLI calls shared by Codex and Claude Code.

The app starts the vendor CLI once with a schema-constrained answer format, passes the material on standard input,
and keeps only the final JSON object. Nothing here inspects the CLI's progress messages.
"""
from dataclasses import dataclass
import json
import re

from . import ai_trace
from ._claude_process import CliProcess, ProcessInterrupted

MAX_STDOUT = 4 * 1024 * 1024
# Keys of the answers the app asks for; a progress or event object printed beside the answer never wins over one of them.
ANSWER_KEYS = frozenset({"tasks", "operations", "action", "observations", "intent", "schema_version"})
EVENT_KEYS = frozenset({"method", "params"})
STDERR_SUMMARY = 500
_KEY = re.compile(r"[A-Za-z0-9_.]{1,60}")


@dataclass(frozen=True)
class CliRun:
    returncode: int
    stdout: bytes
    stderr: bytes


@dataclass(frozen=True)
class Option:
    """A command-line option the CLI may not know. `names` are the words its error message would use."""
    args: tuple
    names: tuple
    droppable: bool = True

    @property
    def flag(self):
        return self.args[0]

    @property
    def label(self):
        """The option's name for diagnostics: `-c` and `--disable` carry the setting or feature name, never a value."""
        if self.args[0] in ("-c", "--disable", "--enable") and len(self.args) > 1:
            key = self.args[1].split("=")[0]
            return f"{self.args[0]}:{key}" if _KEY.fullmatch(key) else self.args[0]
        return self.args[0]


def flatten(options):
    return [argument for option in options for argument in option.args]


def run_cli(argv, program, work, env, deadline, *, stdin=b"", executable_fd=None):
    """Run the CLI once. Raises ProcessInterrupted for cancel, time limit and oversized output."""
    with CliProcess(argv, program, work, env, deadline, executable_fd, capture_errors=True,
                    single_process=False) as process:
        for packet in ((stdin, None) if stdin else (None,)):
            try:
                process.send(packet)
            except ProcessInterrupted as failure:
                # A CLI that refuses the request before reading it (for example a logged-out one) closes its input;
                # what it printed before exiting still explains why.
                if failure.code != "cli_error":
                    raise
                break
        chunks, size = [], 0
        while (line := process.read()) is not None:
            size += len(line)
            if size > MAX_STDOUT:
                raise ProcessInterrupted("invalid_response")
            chunks.append(line)
        code = process.wait()
        return CliRun(code, b"".join(chunks), process.errors())


def error_words(stderr_text):
    """Option, feature and configuration names that an error message points at."""
    found = set()
    patterns = (r"unexpected argument '([^']{1,80})'", r"unknown option '([^']{1,80})'",
                r"[Uu]nknown feature flag: ([A-Za-z0-9_.-]{1,80})", r"unrecognized (?:option|argument)[: ]+'?([^'\s]{1,80})",
                r"in `([A-Za-z0-9_.-]{1,80})`", r"(?:invalid|unknown|unrecognized) (?:config(?:uration)? )?(?:key|field)[: ]+[`']?([A-Za-z0-9_.-]{1,80})")
    for pattern in patterns:
        found.update(match.group(1) for match in re.finditer(pattern, stderr_text))
    return found


def unknown_option_error(stderr_text):
    return bool(re.search(r"unexpected argument|unknown option|[Uu]nknown feature flag|unrecognized (?:option|argument)|"
                          r"Error loading config", stderr_text))


def run_with_fallback(base, options, program, work, env, deadline, *, stdin=b"", executable_fd=None, base_labels=()):
    """Run with every option; when the CLI rejects droppable ones by name, run once more without them.

    Returns (run, kept_options, dropped_names). A rejected required option is reported through the returned run.
    """
    kept = list(options)
    dropped = []
    while True:
        argv = [*base, *flatten(kept)]
        ai_trace.command_flags([*base_labels, *(option.label for option in kept if option.args != ("-",))])
        run = run_cli(argv, program, work, env, deadline, stdin=stdin, executable_fd=executable_fd)
        text = run.stderr.decode("utf-8", errors="replace")
        if run.returncode == 0 or not unknown_option_error(text):
            return run, kept, dropped
        words = error_words(text)
        hit = [option for option in kept if option.droppable and (words & set(option.names) or any(
            name in text for name in option.names if name.startswith("--")))]
        if not hit:
            return run, kept, dropped
        for option in hit:
            ai_trace.option_problem(option.label)
            dropped.append(option.label)
        kept = [option for option in kept if option not in hit]


_CLEAR_OPTION_ERROR = re.compile(r"unexpected argument|unknown option|[Uu]nknown feature flag|unrecognized (?:option|argument)")


def rejected_option(stderr_text, options):
    """The option name a failed run complains about, "(unknown)" for an unnamed option error, else None."""
    words = error_words(stderr_text)
    for option in options:
        if words & set(option.names) or any(name in stderr_text for name in option.names if name.startswith("--")):
            return option.label
    return "(unknown)" if _CLEAR_OPTION_ERROR.search(stderr_text) else None


_AUTH = re.compile(r"not logged in|log ?in required|please (?:run|use) .{0,20}log ?in|/login|unauthori[sz]ed|\b401\b|"
                   r"invalid api key|authentication|sign in|expired|credentials|oauth", re.I)
_LIMIT = re.compile(r"usage limit|rate.?limit|quota|\b429\b|limit reached|hit your .{0,30}limit|too many requests", re.I)
_NETWORK = re.compile(r"network|connection (?:refused|reset|closed|error|failed)|dns|econn|enotfound|certificate|"
                      r"tls|stream disconnected|error sending request|timed out|unreachable", re.I)


def classify_failure(*texts):
    """A fixed failure code for a non-zero exit, from the CLI's own wording; never from source material."""
    text = " ".join(texts)
    for code, pattern in (("auth", _AUTH), ("limit", _LIMIT), ("network", _NETWORK)):
        if pattern.search(text):
            return code
    return "cli_error"


def extract_json_object(text):
    """The final JSON object in a reply that may carry code fences or other text around it, as a compact string."""
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    try:
        value = json.loads(stripped)
        if isinstance(value, dict):
            return stripped
    except (ValueError, RecursionError):
        pass
    decoder = json.JSONDecoder()
    found, found_answer, position = None, None, 0
    while (start := stripped.find("{", position)) != -1:
        try:
            value, end = decoder.raw_decode(stripped, start)
        except (ValueError, RecursionError):
            position = start + 1
            continue
        if isinstance(value, dict):
            found = stripped[start:end]
            if ANSWER_KEYS & value.keys() and not EVENT_KEYS <= value.keys():
                found_answer = found
            position = end
        else:
            position = start + 1
    return found_answer or found


def _windows(text, size=16, step=8):
    for start in range(0, max(1, len(text) - size + 1), step):
        yield text[start:start + size]


def summarize_stderr(stderr, *sources, limit=STDERR_SUMMARY):
    """The start of the CLI's standard error (500 characters by default), with any line that repeats source text left out."""
    text = stderr.decode("utf-8", errors="replace") if isinstance(stderr, bytes) else str(stderr)
    haystacks = [" ".join(source.split()) for source in sources if isinstance(source, str) and source.strip()]
    kept = []
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        line = "".join(char for char in line if char.isprintable())
        compact = line
        if len(compact) >= 12 and any(window in haystack for window in _windows(compact) for haystack in haystacks):
            kept.append("[원문과 겹치는 줄 생략]")
        else:
            kept.append(line)
        if sum(len(item) + 1 for item in kept) > limit:
            break
    return " ⏎ ".join(kept)[:limit]
