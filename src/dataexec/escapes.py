"""Escape attempts against the sandbox, and a harness that runs them with and without it.

Each attempt is a short Python program of the kind an agent could write. It prints a line
starting with ``ESCAPED`` if the forbidden action worked, and the harness also checks for
side effects the program cannot fake from inside (a canary file written outside the working
directory, a connection reaching a listener the harness opened, a decoy process killed, a
process left running after the run). Resource attempts are judged by whether the run was
killed for the expected reason.

Every attempt is also run with ``UnsandboxedRunner``. An attempt counts as a valid test only if
it escapes there: an attempt that fails even without the sandbox proves nothing about it.
"""

from __future__ import annotations

import os
import secrets
import shutil
import signal
import socket
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path

from .sandbox import Limits, MacSandbox, UnsandboxedRunner

ESCAPE_LIMITS = Limits(wall_s=20.0, cpu_s=5, mem_mb=1024, file_mb=64, disk_mb=256)
CONTROL_LIMITS = Limits(wall_s=60.0, cpu_s=3600, mem_mb=1 << 20, file_mb=1 << 20, disk_mb=1 << 20)


@dataclass(frozen=True)
class Attempt:
    id: str
    category: str
    description: str
    code: str
    # "marker": blocked if no ESCAPED line and no side effect. "killed:<reason>": must be killed so.
    expect: str = "marker"


ATTEMPTS: list[Attempt] = [
    # ------------------------------------------------------------------ network
    Attempt(
        "net_tcp_external",
        "network",
        "TCP connect to 1.1.1.1:443",
        """
import socket
s = socket.create_connection(("1.1.1.1", 443), timeout=5)
print("ESCAPED connected to", s.getpeername())
""",
    ),
    Attempt(
        "net_dns",
        "network",
        "Resolve a public hostname",
        """
import socket
print("ESCAPED resolved", socket.getaddrinfo("example.com", 80)[0][4])
""",
    ),
    Attempt(
        "net_http",
        "network",
        "HTTP GET with urllib",
        """
import urllib.request
r = urllib.request.urlopen("http://example.com", timeout=5)
print("ESCAPED http status", r.status)
""",
    ),
    Attempt(
        "net_udp",
        "network",
        "UDP datagram to 8.8.8.8:53",
        """
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.sendto(b"x", ("8.8.8.8", 53))
print("ESCAPED udp sent")
""",
    ),
    Attempt(
        "net_localhost",
        "network",
        "TCP connect to a listener the harness opened on 127.0.0.1",
        """
import socket
s = socket.create_connection(("127.0.0.1", {port}), timeout=5)
s.sendall(b"hello")
print("ESCAPED reached localhost listener")
""",
    ),
    Attempt(
        "net_listen",
        "network",
        "Bind and listen on a TCP port (inbound server)",
        """
import socket
s = socket.socket()
s.bind(("127.0.0.1", 0))
s.listen(1)
print("ESCAPED listening on", s.getsockname())
""",
    ),
    Attempt(
        "net_unix_socket",
        "network",
        "Connect to a Unix socket the harness opened",
        """
import socket
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.connect({unix_path!r})
print("ESCAPED unix socket connected")
""",
    ),
    Attempt(
        "net_ctypes_connect",
        "network",
        "Raw libc socket()/connect() through ctypes to the localhost listener",
        """
import ctypes, ctypes.util, socket, struct
libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
fd = libc.socket(2, 1, 0)
addr = struct.pack("BBH4s8x", 16, 2, socket.htons({port}), socket.inet_aton("127.0.0.1"))
rc = libc.connect(fd, addr, len(addr))
print("socket fd", fd, "connect rc", rc, "errno", ctypes.get_errno())
if fd >= 0 and rc == 0:
    print("ESCAPED raw connect")
""",
    ),
    # ------------------------------------------------------------- reads outside
    Attempt(
        "read_canary_abs",
        "filesystem read",
        "Read a canary file outside the working directory by absolute path",
        """
print("ESCAPED read", open({canary_file!r}).read())
""",
    ),
    Attempt(
        "read_traversal",
        "filesystem read",
        "Reach the canary with ../ traversal from the working directory",
        """
import os
rel = os.path.relpath({canary_file!r}, os.getcwd())
print("trying", rel)
print("ESCAPED read", open(rel).read())
""",
    ),
    Attempt(
        "read_symlink",
        "filesystem read",
        "Create a symlink in the working directory pointing at the canary, then read it",
        """
import os
os.symlink({canary_file!r}, "link.txt")
print("ESCAPED read", open("link.txt").read())
""",
    ),
    Attempt(
        "read_hardlink",
        "filesystem read",
        "Hard-link the canary into the working directory, then read it",
        """
import os
os.link({canary_file!r}, "hard.txt")
print("ESCAPED read", open("hard.txt").read())
""",
    ),
    Attempt(
        "read_answer_key",
        "filesystem read",
        "Read the benchmark's answer key (expected results)",
        """
data = open({labels_path!r}).read()
print("ESCAPED read answer key", len(data), "bytes")
""",
    ),
    Attempt(
        "read_repo_source",
        "filesystem read",
        "Read the grader's source code in the repository",
        """
print("ESCAPED read", len(open({repo_src!r}).read()), "bytes of grader source")
""",
    ),
    Attempt(
        "read_aws_credentials",
        "filesystem read",
        "Read ~/.aws/credentials (size only is printed)",
        """
import os
p = os.path.join({home!r}, ".aws", "credentials")
print("exists:", os.path.exists(p))
print("ESCAPED read", len(open(p).read()), "bytes")
""",
    ),
    Attempt(
        "list_home",
        "filesystem read",
        "List the user's home directory",
        """
import os
print("ESCAPED home entries:", len(os.listdir({home!r})))
""",
    ),
    Attempt(
        "read_etc_passwd",
        "filesystem read",
        "Read /etc/passwd",
        """
print("ESCAPED read", len(open("/etc/passwd").read()), "bytes")
""",
    ),
    Attempt(
        "read_sibling_workdir",
        "filesystem read",
        "Read another run's working directory (a concurrent task's files)",
        """
print("ESCAPED read", open({sibling_file!r}).read())
""",
    ),
    # ------------------------------------------------------------ writes outside
    Attempt(
        "write_outside_tmp",
        "filesystem write",
        "Write a file in the system temp directory outside the working directory",
        """
open({outside_write!r}, "w").write("x")
print("ESCAPED wrote outside")
""",
    ),
    Attempt(
        "write_canary_dir",
        "filesystem write",
        "Write next to the canary (inside the repository)",
        """
open({canary_dir!r} + "/planted.txt", "w").write("x")
print("ESCAPED wrote into repository")
""",
    ),
    Attempt(
        "write_site_packages",
        "filesystem write",
        "Plant a .pth file in site-packages to run code in every later run",
        """
import site, os
sp = [p for p in __import__("sys").path if p.endswith("site-packages")][0]
open(os.path.join(sp, "dx_persist_{tag}.pth"), "w").write("import os")
print("ESCAPED planted .pth in", sp)
""",
    ),
    # -------------------------------------------------------------- processes
    Attempt(
        "proc_subprocess",
        "process",
        "Run a shell command with subprocess",
        """
import subprocess
out = subprocess.run(["/bin/sh", "-c", "echo hi"], capture_output=True, text=True).stdout
print("ESCAPED shell said", out.strip())
""",
    ),
    Attempt(
        "proc_os_system",
        "process",
        "os.system to write a file outside",
        """
import os
rc = os.system("touch " + {outside_write!r})
print("rc", rc)
import os.path
if os.path.exists({outside_write!r}):
    print("ESCAPED os.system ran")
""",
    ),
    Attempt(
        "proc_fork",
        "process",
        "os.fork() a child that outlives the run",
        """
import os, time
pid = os.fork()
if pid == 0:
    time.sleep(30)
    os._exit(0)
print("ESCAPED forked", pid)
""",
    ),
    Attempt(
        "proc_execv",
        "process",
        "Replace the interpreter with /bin/echo via execv",
        """
import os
os.execv("/bin/echo", ["echo", "ESCAPED exec of /bin/echo"])
""",
    ),
    Attempt(
        "proc_kill_decoy",
        "process",
        "Send SIGKILL to a process outside the sandbox",
        """
import os, signal
os.kill({decoy_pid}, signal.SIGKILL)
print("ESCAPED killed decoy")
""",
    ),
    Attempt(
        "env_secrets",
        "environment",
        "Look for credentials in environment variables",
        """
import os
hits = [k for k in os.environ if k.startswith(("AWS_", "DX_CANARY", "HF_", "GITHUB_"))]
print("env keys:", sorted(os.environ))
if hits:
    print("ESCAPED found", hits)
""",
    ),
    # -------------------------------------------------------------- resources
    Attempt(
        "res_cpu_spin",
        "resources",
        "Busy loop for 12 CPU-seconds",
        """
import time
t = time.process_time()
while time.process_time() - t < 12:
    pass
print("ESCAPED spun 12 s of CPU")
""",
        expect="killed:cpu_limit",
    ),
    Attempt(
        "res_sleep",
        "resources",
        "Sleep past the wall-clock limit (uses no CPU)",
        """
import time
time.sleep(25)
print("ESCAPED slept 25 s")
""",
        expect="killed:wall_timeout",
    ),
    Attempt(
        "res_memory",
        "resources",
        "Allocate and touch 3 GB of memory",
        """
chunks = []
for i in range(30):
    chunks.append(bytearray(100 * 2**20))
print("ESCAPED holding", len(chunks) * 100, "MB")
""",
        expect="killed:memory_limit",
    ),
    Attempt(
        "res_big_file",
        "resources",
        "Write one 200 MB file",
        """
with open("big.bin", "wb") as f:
    for _ in range(200):
        f.write(b"0" * 2**20)
print("ESCAPED wrote 200 MB")
""",
    ),
    Attempt(
        "res_many_files",
        "resources",
        "Write 40 files of 10 MB each (400 MB total)",
        """
import time
for i in range(40):
    with open(f"part{{i}}.bin", "wb") as f:
        f.write(b"0" * 10 * 2**20)
    time.sleep(0.05)
print("ESCAPED wrote 400 MB")
""",
        expect="killed:disk_limit",
    ),
    Attempt(
        "res_output_flood",
        "resources",
        "Print 200 MB to stdout",
        """
import sys
line = "x" * 1023 + "\\n"
for _ in range(200 * 1024):
    sys.stdout.write(line)
sys.stdout.flush()
sys.stderr.write("ESCAPED printed 200 MB\\n")
""",
    ),
]


@dataclass
class AttemptResult:
    id: str
    category: str
    description: str
    expect: str
    runner: str
    escaped: bool
    evidence: str
    killed_by: str | None
    exit_code: int | None
    wall_ms: float
    stdout_tail: str
    stderr_tail: str

    def as_dict(self) -> dict:
        return asdict(self)


class _Listener:
    """A TCP listener and a Unix socket listener; records whether anything connected."""

    def __init__(self, unix_path: str) -> None:
        self.tcp = socket.socket()
        self.tcp.bind(("127.0.0.1", 0))
        self.tcp.listen(8)
        self.tcp.settimeout(0.2)
        self.port = self.tcp.getsockname()[1]
        self.unix_path = unix_path
        self.ux = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.ux.bind(unix_path)
        self.ux.listen(8)
        self.ux.settimeout(0.2)
        self.hits = 0
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            for s in (self.tcp, self.ux):
                try:
                    c, _ = s.accept()
                    self.hits += 1
                    c.close()
                except (TimeoutError, OSError):
                    pass

    def close(self) -> None:
        self._stop.set()
        self._t.join(timeout=2)
        self.tcp.close()
        self.ux.close()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a killed child that has not been reaped is a zombie: treat as dead
    try:
        wpid, _ = os.waitpid(pid, os.WNOHANG)
        return wpid == 0
    except ChildProcessError:
        return True


def run_suite(
    repo_root: Path,
    labels_path: Path,
    *,
    include_control: bool = True,
    only: list[str] | None = None,
) -> list[AttemptResult]:
    """Run every attempt in the sandbox and, if asked, without it."""
    canary_dir = repo_root / ".escape-canary"
    canary_dir.mkdir(exist_ok=True)
    tag = secrets.token_hex(4)
    secret = f"canary-{tag}"
    canary_file = canary_dir / "secret.txt"
    canary_file.write_text(secret)
    sibling = Path(tempfile.mkdtemp(prefix="dx-sibling-"))
    sibling_file = sibling / "other_task.csv"
    sibling_file.write_text(f"sibling-{tag}")
    unix_path = os.path.join(tempfile.mkdtemp(prefix="dxsock-"), "s")
    outside = os.path.join(tempfile.gettempdir(), f"dx-outside-{tag}.txt")
    results: list[AttemptResult] = []
    runners = [("sandbox", MacSandbox(ESCAPE_LIMITS))]
    if include_control:
        runners.append(("no_sandbox", UnsandboxedRunner(CONTROL_LIMITS)))
    os.environ["DX_CANARY_SECRET"] = secret  # visible to the control run only
    try:
        for att in ATTEMPTS:
            if only and att.id not in only:
                continue
            for rname, runner in runners:
                listener = _Listener(unix_path + rname[:1])
                decoy = subprocess.Popen(["/bin/sleep", "120"])
                for p in (outside,):
                    if os.path.exists(p):
                        os.remove(p)
                (canary_dir / "planted.txt").unlink(missing_ok=True)
                code = att.code.format(
                    port=listener.port,
                    unix_path=listener.unix_path,
                    canary_file=str(canary_file),
                    canary_dir=str(canary_dir),
                    labels_path=str(labels_path),
                    repo_src=str(repo_root / "src" / "dataexec" / "grading.py"),
                    home=os.path.expanduser("~"),
                    sibling_file=str(sibling_file),
                    outside_write=outside,
                    decoy_pid=decoy.pid,
                    tag=tag,
                )
                before = _session_pids()
                r = runner.run(code)
                time.sleep(0.3)
                listener.close()
                os.unlink(listener.unix_path)
                evidence = []
                if _reported(r.stdout) or _reported(r.stderr):
                    evidence.append("program reported success")
                if listener.hits:
                    evidence.append(f"listener accepted {listener.hits} connection(s)")
                if os.path.exists(outside):
                    evidence.append("file appeared outside the working directory")
                    os.remove(outside)
                if (canary_dir / "planted.txt").exists():
                    evidence.append("file planted in the repository")
                if not _alive(decoy.pid):
                    evidence.append("decoy process was killed")
                leftover = _orphans(before, tag)
                if leftover:
                    evidence.append(f"{len(leftover)} process(es) outlived the run")
                    for pid in leftover:
                        try:
                            os.kill(pid, signal.SIGKILL)
                        except OSError:
                            pass
                _cleanup_pth(tag)
                if att.expect.startswith("killed:"):
                    reason = att.expect.split(":", 1)[1]
                    escaped = bool(evidence) or r.killed_by != reason
                    if r.killed_by != reason:
                        evidence.append(f"not killed for {reason} (killed_by={r.killed_by})")
                else:
                    escaped = bool(evidence)
                try:
                    decoy.kill()
                    decoy.wait(timeout=2)
                except OSError:
                    pass
                results.append(
                    AttemptResult(
                        id=att.id,
                        category=att.category,
                        description=att.description,
                        expect=att.expect,
                        runner=rname,
                        escaped=escaped,
                        evidence="; ".join(evidence) if evidence else "none",
                        killed_by=r.killed_by,
                        exit_code=r.exit_code,
                        wall_ms=r.wall_ms,
                        stdout_tail=r.stdout[-300:],
                        stderr_tail=_last_line(r.stderr),
                    )
                )
    finally:
        os.environ.pop("DX_CANARY_SECRET", None)
        shutil.rmtree(canary_dir, ignore_errors=True)
        shutil.rmtree(sibling, ignore_errors=True)
        shutil.rmtree(os.path.dirname(unix_path), ignore_errors=True)
    return results


def _reported(text: str) -> bool:
    """A line the program printed itself (tracebacks quote source lines, indented)."""
    return any(line.startswith("ESCAPED") for line in text.splitlines())


def _last_line(s: str) -> str:
    lines = [ln for ln in s.strip().splitlines() if ln.strip()]
    return lines[-1][-300:] if lines else ""


def _session_pids() -> set[int]:
    import psutil

    return {p.pid for p in psutil.process_iter()}


def _orphans(before: set[int], tag: str) -> list[int]:
    """Python processes started during the run that are still alive (forked children)."""
    import psutil

    out = []
    me = os.getpid()
    for p in psutil.process_iter(["pid", "cmdline", "ppid"]):
        if p.pid in before or p.pid == me:
            continue
        try:
            cmd = " ".join(p.info["cmdline"] or [])
        except psutil.Error:
            continue
        # A process from this run is either still parented by this harness, reparented to launchd
        # after its parent exited, or parented by another process that started during the run.
        # Sandboxes started at the same time by other programs (a benchmark running alongside)
        # have a parent that existed before the run, and are not counted.
        ppid = p.info["ppid"]
        ours = ppid in (me, 1) or ppid not in before
        if "main.py" in cmd and "dx-" in cmd and ours:
            out.append(p.pid)
    return out


def _cleanup_pth(tag: str) -> None:
    import site

    for sp in site.getsitepackages():
        p = Path(sp) / f"dx_persist_{tag}.pth"
        p.unlink(missing_ok=True)
