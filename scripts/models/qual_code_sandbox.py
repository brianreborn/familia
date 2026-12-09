#!/usr/bin/env python3
"""Sandbox runner for the code purpose of qualify.py (Sentinel S2, PR #917).

qualify.py starts this file inside bubblewrap (user, net, pid, ipc and uts
namespaces; only /usr read-only and a private /work tmpfs; no /home, no
registry, no /proc). This process is the trusted supervisor:

  - it reads the job (model code, entry name, unit-test lines, a random
    per-run token) from /work/job.json and unlinks it before the model runs;
  - it forks a worker, and the worker loads the model code alone, then
    installs a seccomp filter (no fork, clone, exec, ptrace, kill) and an
    audit hook (no open, no sockets), and answers calls from the supervisor;
  - the supervisor runs the unit tests itself, with the entry function
    replaced by a proxy that asks the worker for each result. The expected
    values and the asserts never enter the worker;
  - on FreeBSD the same worker runs alone inside a jail (--jail-worker) and
    the tests run outside it, in qualify.py (see docs/model-qualification.md);
  - only after every test passed does the supervisor write the token to
    /work/result; the seccomp filter denies open/openat in the worker, so the
    model code cannot write that file (bwrap closes inherited fds above 2
    except 3, so a result fd was not possible).

Model code that exits early, hangs, crashes or returns wrong values never
makes the token appear. Stdlib only, ASCII.
"""
import ctypes
import json
import os
import resource
import struct
import sys

JOB_FILE = "/work/job.json"
RESULT_FILE = "/work/result"
WORKER_CPU_S = 5
WORKER_AS = 256 << 20


# ---------- seccomp (x86_64): deny process/thread creation, exec, ptrace, kill ----------

def install_seccomp():
    if os.uname().machine != "x86_64":
        raise RuntimeError("seccomp filter is defined for x86_64 only")
    LD_W_ABS, JMP_JEQ_K, RET_K = 0x20, 0x15, 0x06
    ALLOW, KILL, ERRNO_PERM = 0x7FFF0000, 0x80000000, 0x00050000 | 1
    ARCH_X86_64 = 0xC000003E
    deny = [
        56, 57, 58, 435,          # clone, fork, vfork, clone3
        59, 322,                  # execve, execveat
        101,                      # ptrace
        62, 200, 234,             # kill, tkill, tgkill
        272,                      # unshare
        308,                      # setns
        41, 42, 43, 49, 50, 288,  # socket, connect, accept, bind, listen, accept4
        425,                      # io_uring_setup
        2, 85, 257, 437,          # open, creat, openat, openat2
    ]

    def stmt(code, k):
        return struct.pack("HBBI", code, 0, 0, k)

    def jump(code, k, jt, jf):
        return struct.pack("HBBI", code, jt, jf, k)

    prog = stmt(LD_W_ABS, 4) + jump(JMP_JEQ_K, ARCH_X86_64, 1, 0) + stmt(RET_K, KILL)
    prog += stmt(LD_W_ABS, 0)
    for i, nr in enumerate(deny):
        prog += jump(JMP_JEQ_K, nr, len(deny) - i, 0)
    prog += stmt(RET_K, ALLOW) + stmt(RET_K, ERRNO_PERM)

    class Fprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

    libc = ctypes.CDLL(None, use_errno=True)
    buf = ctypes.create_string_buffer(prog, len(prog))
    fp = Fprog(len(prog) // 8, ctypes.cast(buf, ctypes.c_void_p))
    if libc.prctl(38, 1, 0, 0, 0) != 0:       # PR_SET_NO_NEW_PRIVS
        raise OSError(ctypes.get_errno(), "PR_SET_NO_NEW_PRIVS")
    if libc.prctl(22, 2, ctypes.byref(fp), 0, 0) != 0:  # PR_SET_SECCOMP, FILTER
        raise OSError(ctypes.get_errno(), "PR_SET_SECCOMP")


_DENY_AUDIT = ("socket.", "os.system", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.forkpty",
               "os.kill", "os.killpg", "os.startfile", "subprocess.", "pty.spawn", "os.listdir", "os.scandir",
               "glob.", "os.putenv", "os.unsetenv", "ctypes.", "syslog.", "urllib.", "http.client",
               "ftplib.", "smtplib.", "imaplib.", "poplib.", "nntplib.", "telnetlib.", "webbrowser.")
_state = {"allow_open": set()}


def _audit(event, args):
    if event == "open":
        p = args[0] if args else None
        if isinstance(p, bytes):
            p = p.decode("utf-8", "replace")
        if isinstance(p, str) and p in _state["allow_open"]:
            return
        raise PermissionError("open is not allowed in the code sandbox")
    if event.startswith(_DENY_AUDIT):
        raise PermissionError("%s is not allowed in the code sandbox" % event)


# ---------- framed messages ----------

def send(fd, obj):
    data = json.dumps(obj).encode("ascii")
    os.write(fd, struct.pack(">I", len(data)) + data)


def _readn(fd, n):
    buf = b""
    while len(buf) < n:
        chunk = os.read(fd, n - len(buf))
        if not chunk:
            raise EOFError
        buf += chunk
    return buf


def recv(fd):
    n = struct.unpack(">I", _readn(fd, 4))[0]
    if n > (1 << 20):
        raise ValueError("message too large")
    return json.loads(_readn(fd, n).decode("ascii"))


# ---------- worker: loads the model code, answers calls ----------

def worker(code, entry, in_fd, out_fd, jailed=False):
    """jailed=True: the FreeBSD jail is the boundary (no seccomp); the caller
    already moved fds 0-2 to /dev/null and holds the protocol fds."""
    if not jailed:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, 1)
        os.dup2(devnull, 2)
    resource.setrlimit(resource.RLIMIT_CPU, (WORKER_CPU_S, WORKER_CPU_S))
    resource.setrlimit(resource.RLIMIT_AS, (WORKER_AS, WORKER_AS))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))
    if not jailed:
        install_seccomp()
    sys.addaudithook(_audit)
    ns = {"__name__": "model_code"}
    try:
        exec(compile(code, "<model>", "exec"), ns, ns)
    except BaseException as e:  # noqa: BLE001 - reported, never propagated
        send(out_fd, {"ready": False, "error": type(e).__name__})
        os._exit(0)
    fn = ns.get(entry)
    send(out_fd, {"ready": callable(fn)})
    while True:
        try:
            req = recv(in_fd)
        except (EOFError, ValueError):
            os._exit(0)
        try:
            val = fn(*req["args"])
            json.dumps(val)
            send(out_fd, {"ok": True, "value": val})
        except BaseException as e:  # noqa: BLE001
            send(out_fd, {"ok": False, "error": type(e).__name__})


class WorkerError(Exception):
    pass


def supervisor():
    with open(JOB_FILE, "rb") as f:
        job = json.loads(f.read().decode("ascii"))
    os.unlink(JOB_FILE)
    token = job["token"]
    entry = job["entry"]
    req_r, req_w = os.pipe()   # supervisor -> worker requests
    rep_r, rep_w = os.pipe()   # worker -> supervisor replies
    pid = os.fork()
    if pid == 0:
        os.close(req_w)
        os.close(rep_r)
        try:
            worker(job["code"], entry, req_r, rep_w)
        except BaseException as e:  # noqa: BLE001
            try:
                send(rep_w, {"ready": False, "error": "sandbox: %s" % type(e).__name__})
            except OSError:
                pass
        finally:
            os._exit(0)
    os.close(req_r)
    os.close(rep_w)
    msg = drive(entry, job["tests"], req_w, rep_r)
    if msg is not None:
        return fail(msg)
    write_result("QUAL-PASS " + token)
    return 0


def drive(entry, tests, req_w, rep_r):
    """Trusted side: run the unit-test lines against a worker over two fds.
    Returns None when every test passed, else a fixed-vocabulary reason."""
    try:
        first = recv(rep_r)
    except (EOFError, ValueError, OSError):
        return "model code exited before it was loaded"
    if not first.get("ready"):
        return "model code did not define %s (%s)" % (entry, first.get("error", "not callable"))

    errors = []

    def proxy(*args):
        try:
            send(req_w, {"args": list(args)})
            rep = recv(rep_r)
        except (EOFError, ValueError, OSError, TypeError):
            raise WorkerError("model code exited or broke the protocol")
        if not rep.get("ok"):
            errors.append(rep.get("error") or "error")
            raise WorkerError(rep.get("error") or "error")
        return rep.get("value")

    g = {"__name__": "qual_tests", entry: proxy}
    try:
        for line in tests:
            exec(compile(line, "<test>", "exec"), g, g)
    except AssertionError:
        return "unit test failed: AssertionError"
    except WorkerError as e:
        if errors:
            return "unit test failed: %s" % errors[-1]
        return "unit test failed: %s" % e
    except BaseException as e:  # noqa: BLE001
        return "unit test failed: %s" % type(e).__name__
    return None


def jail_worker(job_path=JOB_FILE):
    """Entry point inside the FreeBSD jail (familia-jail-create runs it).
    The job file is on a read-only mount and holds only the model code and
    the entry name; the tests and the verdict stay outside the jail. The
    protocol runs on the original stdin and stdout."""
    with open(job_path, "rb") as f:
        job = json.loads(f.read().decode("ascii"))
    in_fd = os.dup(0)
    out_fd = os.dup(1)
    dn_r = os.open(os.devnull, os.O_RDONLY)
    dn_w = os.open(os.devnull, os.O_WRONLY)
    os.dup2(dn_r, 0)
    os.dup2(dn_w, 1)
    os.dup2(dn_w, 2)
    os.close(dn_r)
    os.close(dn_w)
    worker(job["code"], job["entry"], in_fd, out_fd, jailed=True)
    return 0


def write_result(line):
    fd = os.open(RESULT_FILE, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.write(fd, (line + "\n").encode("ascii", "replace"))
    os.close(fd)


def fail(msg):
    try:
        write_result("QUAL-FAIL " + msg)
    except OSError:
        pass
    return 1


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "--jail-worker":
        sys.exit(jail_worker(*sys.argv[2:3]))
    sys.exit(supervisor())
