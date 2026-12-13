"""Run untrusted Python in a constrained subprocess.

macOS has no containers on this machine, so isolation is built from three layers:

1. A Seatbelt profile applied with ``/usr/bin/sandbox-exec`` that denies everything by default
   and then allows only: reading the Python install, the virtualenv's site-packages and a few
   system paths; reading and writing a fresh working directory; executing the Python binary.
   No network (outbound, inbound, Unix sockets), no ``fork``/``exec`` of other programs, no
   reads of the home directory, the repository or the answer key.
2. POSIX resource limits set in the child before ``exec``: largest file written (RLIMIT_FSIZE,
   which also caps captured stdout/stderr; Python ignores SIGXFSZ, so the write fails with
   EFBIG), open files (RLIMIT_NOFILE), no core dumps, and RLIMIT_CPU. On macOS 26.6 RLIMIT_CPU
   is accepted but was not enforced in our test (a 6 s busy loop under a 2 s limit finished),
   and RLIMIT_AS / RLIMIT_DATA are rejected with EINVAL. So CPU time and memory are enforced by
3. a watchdog thread in the parent that samples the child's CPU time and memory (physical
   footprint on macOS, which counts compressed pages; resident set size elsewhere)
   every 20 ms and the size of the working directory every 200 ms, and kills the process group
   on CPU time, memory, disk use or wall-clock timeout.

The child gets a scrubbed environment (no AWS or other credentials), ``python -I -B`` (no user
site, no PYTHON* variables, no bytecode writes), its own session so the whole group can be
killed, and a working directory that is deleted afterwards. ``tests/escapes/`` holds the
attempts used to check each claim; ``bench/sandbox_escapes.py`` records them.

``UnsandboxedRunner`` runs the same code with none of this. It exists only so the escape
suite can show that each attempt does succeed without the sandbox, i.e. that the test can fail.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import resource
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import psutil

SANDBOX_EXEC = "/usr/bin/sandbox-exec"

# macOS compresses idle pages (zero-filled buffers compress to almost nothing), so resident size can
# stay far below what a process holds. The physical footprint, which the kernel also uses for its own
# memory limits, counts compressed memory. Read it with proc_pid_rusage(RUSAGE_INFO_V4).
_RUSAGE_INFO_V4 = 4
_PHYS_FOOTPRINT_OFFSET = 72  # after ri_uuid[16] and 7 uint64 fields in struct rusage_info_v4
_libproc = None
if sys.platform == "darwin":
    try:
        _libproc = ctypes.CDLL(ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib", use_errno=True)
    except OSError:
        _libproc = None


def memory_mb(ps: psutil.Process) -> float:
    """Memory held by one process in MB: physical footprint on macOS, resident size elsewhere or if
    the footprint cannot be read."""
    if _libproc is not None:
        buf = ctypes.create_string_buffer(512)
        if _libproc.proc_pid_rusage(ctypes.c_int(ps.pid), ctypes.c_int(_RUSAGE_INFO_V4), buf) == 0:
            raw = buf.raw[_PHYS_FOOTPRINT_OFFSET : _PHYS_FOOTPRINT_OFFSET + 8]
            return int.from_bytes(raw, "little") / 2**20
    return ps.memory_info().rss / 2**20


def head_tail(text: str, limit: int) -> str:
    """Keep the first and last limit/2 characters. Answers are usually printed last, so cutting only
    the end would drop them after a long printout."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n...[{len(text) - 2 * half} characters cut]...\n{text[-half:]}"


@dataclass(frozen=True)
class Limits:
    wall_s: float = 60.0
    cpu_s: int = 60
    mem_mb: int = 2048
    file_mb: int = 64  # largest single file, including captured stdout/stderr
    disk_mb: int = 256  # total bytes written into the working directory
    nofile: int = 256
    stdout_chars: int = 20_000  # kept: the first and last halves; the middle is cut


@dataclass
class ExecResult:
    stdout: str
    stderr: str
    exit_code: int | None
    killed_by: str | None  # wall_timeout, memory_limit, disk_limit, cpu_limit, file_size_limit
    wall_ms: float
    peak_rss_mb: float  # name kept for stored records; physical footprint on macOS since the watchdog fix
    cpu_s: float = 0.0
    stdout_truncated: bool = False
    sandboxed: bool = True
    files_written: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and self.killed_by is None

    def as_dict(self) -> dict:
        return asdict(self)


def _real(p: str | Path) -> str:
    return os.path.realpath(str(p))


def _symlink_chain(path: str) -> list[str]:
    """Every path a symlink chain passes through, with each hop's own directory links resolved."""
    out: list[str] = []
    cur = os.path.abspath(path)
    for _ in range(40):
        out.append(cur)
        if not os.path.islink(cur):
            break
        nxt = os.readlink(cur)
        cur = os.path.normpath(os.path.join(os.path.dirname(cur), nxt))
    out.append(_real(path))
    return list(dict.fromkeys(out))


def _python_paths() -> tuple[str, list[str], list[str]]:
    """The interpreter to run, every path in its symlink chain, and the directories it reads."""
    exe = os.path.abspath(sys.executable)  # the venv's python, so pyvenv.cfg is found
    chain = _symlink_chain(exe)
    # Framework builds (python.org installer, GitHub's macOS runners) re-exec into
    # Python.app inside the framework; it is the same interpreter, so allow it too.
    app = os.path.join(sys.base_prefix, "Resources", "Python.app", "Contents", "MacOS", "Python")
    if os.path.exists(app):
        chain = list(dict.fromkeys([*chain, *_symlink_chain(app)]))
    reads = sorted({_real(sys.base_prefix), os.path.abspath(sys.base_prefix), _real(sys.prefix)})
    return exe, chain, reads


def _ancestors(path: str) -> list[str]:
    out = []
    p = Path(path)
    for parent in [p, *p.parents]:
        out.append(str(parent))
    return out


def build_profile(workdir: str, python_reads: list[str], exe_chain: list[str]) -> str:
    """Seatbelt (SBPL) profile. Deny by default; the allow rules are the whole policy."""
    q = lambda s: '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'  # noqa: E731
    # stat() (not read) on the ancestors of allowed paths, so realpath() and imports work.
    meta = sorted({a for p in [*python_reads, workdir, *exe_chain] for a in _ancestors(p)})
    lines = [
        "(version 1)",
        "(deny default)",
        # the interpreter only; no other program may be executed
        "(allow process-exec " + " ".join(f"(literal {q(e)})" for e in exe_chain) + ")",
        "(allow signal (target self))",
        "(allow sysctl-read)",
        '(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo"))',
        # system libraries, timezone data, locale
        '(allow file-read* (literal "/") (subpath "/System")',
        '  (subpath "/usr/lib") (subpath "/usr/share")',
        '  (subpath "/private/var/db/timezone") (subpath "/Library/Apple/System")',
        '  (literal "/dev/null") (literal "/dev/urandom") (literal "/dev/random")',
        '  (literal "/private/etc/localtime") (literal "/etc") (literal "/var") (literal "/tmp"))',
        "(allow file-read-metadata " + " ".join(f"(literal {q(m)})" for m in meta) + ")",
        "(allow file-read* " + " ".join(f"(subpath {q(p)})" for p in python_reads) + ")",
        f"(allow file-read* file-write* (subpath {q(workdir)}))",
        '(allow file-write-data (literal "/dev/null"))',
        '(allow file-ioctl (literal "/dev/null"))',
    ]
    return "\n".join(lines) + "\n"


def _scrubbed_env(workdir: str) -> dict[str, str]:
    return {
        "PATH": "/usr/bin:/bin",
        "HOME": workdir,
        "TMPDIR": workdir,
        "LANG": "C.UTF-8",
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": workdir,
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
        "MKL_NUM_THREADS": "1",
        "VECLIB_MAXIMUM_THREADS": "1",
        "PYTHONHASHSEED": "0",
        "PYTHONIOENCODING": "utf-8",
    }


def _dir_bytes(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total


class _Runner:
    sandboxed = True

    def __init__(self, limits: Limits | None = None, workroot: str | None = None) -> None:
        self.limits = limits or Limits()
        self.workroot = workroot

    def _command(self, workdir: str, script: str) -> list[str]:
        raise NotImplementedError

    def _preexec(self) -> None:
        lim = self.limits
        resource.setrlimit(resource.RLIMIT_CPU, (lim.cpu_s, lim.cpu_s + 1))
        resource.setrlimit(resource.RLIMIT_FSIZE, (lim.file_mb << 20, lim.file_mb << 20))
        resource.setrlimit(resource.RLIMIT_NOFILE, (lim.nofile, lim.nofile))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    def run(
        self,
        code: str,
        files: dict[str, Path] | None = None,
        *,
        keep_workdir: bool = False,
        env_extra: dict[str, str] | None = None,
    ) -> ExecResult:
        """Copy ``files`` (name -> source path) into a new working directory, write ``code`` to
        ``main.py`` there, run it, and return what it printed."""
        lim = self.limits
        workdir = _real(tempfile.mkdtemp(prefix="dx-", dir=self.workroot))
        capdir = _real(tempfile.mkdtemp(prefix="dxcap-"))  # outside the workdir: child cannot open it
        try:
            for name, src in (files or {}).items():
                dst = Path(workdir) / name
                shutil.copyfile(src, dst)
                os.chmod(dst, 0o444)
            script = Path(workdir) / "main.py"
            script.write_text(code, encoding="utf-8")
            before = set(os.listdir(workdir))
            out_path, err_path = Path(capdir) / "stdout", Path(capdir) / "stderr"
            env = _scrubbed_env(workdir) if self.sandboxed else dict(os.environ)
            env.update(env_extra or {})
            killed: list[str] = []
            peak = [0.0]
            cpu_used = [0.0]
            t0 = time.perf_counter()
            with open(out_path, "wb") as out_f, open(err_path, "wb") as err_f:
                proc = subprocess.Popen(
                    self._command(workdir, str(script)),
                    cwd=workdir,
                    stdin=subprocess.DEVNULL,
                    stdout=out_f,
                    stderr=err_f,
                    env=env,
                    start_new_session=True,
                    preexec_fn=self._preexec,
                    close_fds=True,
                )
                stop = threading.Event()

                def kill(reason: str) -> None:
                    if not killed:
                        killed.append(reason)
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass

                def watch() -> None:
                    try:
                        ps = psutil.Process(proc.pid)
                    except psutil.Error:
                        return
                    tick = 0
                    while not stop.is_set():
                        try:
                            mem = memory_mb(ps)
                            ct = ps.cpu_times()
                            cpu = ct.user + ct.system
                            for ch in ps.children(recursive=True):
                                mem += memory_mb(ch)
                                cc = ch.cpu_times()
                                cpu += cc.user + cc.system
                        except psutil.Error:
                            break
                        peak[0] = max(peak[0], mem)
                        cpu_used[0] = cpu
                        if mem > lim.mem_mb:
                            kill("memory_limit")
                            break
                        if cpu > lim.cpu_s:
                            kill("cpu_limit")
                            break
                        if tick % 10 == 0 and _dir_bytes(workdir) > (lim.disk_mb << 20):
                            kill("disk_limit")
                            break
                        tick += 1
                        stop.wait(0.02)

                watcher = threading.Thread(target=watch, daemon=True)
                watcher.start()
                try:
                    proc.wait(timeout=lim.wall_s)
                except subprocess.TimeoutExpired:
                    kill("wall_timeout")
                    proc.wait()
                stop.set()
                watcher.join(timeout=2)
                # Nothing may outlive the run: kill the session even after a clean exit.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
            wall_ms = round((time.perf_counter() - t0) * 1000, 1)
            rc = proc.returncode
            if not killed and rc is not None and rc < 0:
                if -rc == signal.SIGXCPU:
                    killed.append("cpu_limit")
                elif -rc == signal.SIGXFSZ:
                    killed.append("file_size_limit")
            raw_out = out_path.read_bytes()
            raw_err = err_path.read_bytes()
            stdout = raw_out.decode("utf-8", errors="replace")
            truncated = len(stdout) > lim.stdout_chars
            written = sorted(set(os.listdir(workdir)) - before)
            return ExecResult(
                stdout=head_tail(stdout, lim.stdout_chars),
                stderr=raw_err.decode("utf-8", errors="replace")[-lim.stdout_chars :],
                exit_code=rc,
                killed_by=killed[0] if killed else None,
                wall_ms=wall_ms,
                peak_rss_mb=round(peak[0], 1),
                cpu_s=round(cpu_used[0], 2),
                stdout_truncated=truncated,
                sandboxed=self.sandboxed,
                files_written=written[:50],
            )
        finally:
            shutil.rmtree(capdir, ignore_errors=True)
            if not keep_workdir:
                shutil.rmtree(workdir, ignore_errors=True)


class MacSandbox(_Runner):
    """sandbox-exec + rlimits + watchdog. See the module docstring."""

    sandboxed = True

    def __init__(self, limits: Limits | None = None, workroot: str | None = None) -> None:
        if not Path(SANDBOX_EXEC).exists():
            raise RuntimeError("sandbox-exec not found; MacSandbox runs on macOS only")
        super().__init__(limits, workroot)
        self.exe, self.exe_chain, self.python_reads = _python_paths()

    def profile_for(self, workdir: str) -> str:
        return build_profile(workdir, self.python_reads, self.exe_chain)

    def _command(self, workdir: str, script: str) -> list[str]:
        return [SANDBOX_EXEC, "-p", self.profile_for(workdir), self.exe, "-I", "-B", script]


class UnsandboxedRunner(_Runner):
    """No isolation at all: the parent's environment, no profile, no limits beyond wall time.
    Used only as the control arm of the escape suite."""

    sandboxed = False

    def _preexec(self) -> None:
        return None

    def _command(self, workdir: str, script: str) -> list[str]:
        return [sys.executable, "-I", "-B", script]


def default_sandbox(limits: Limits | None = None) -> _Runner:
    return MacSandbox(limits)
