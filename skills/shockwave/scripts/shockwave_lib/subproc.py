"""The single subprocess wrapper.

argv list only, shell=False, stdin closed unless the caller passes tool-generated input
bytes (used for ``git cat-file --batch`` object names), timeout with kill, byte caps on
stdout and stderr, explicit cwd and environment.
"""

from __future__ import annotations

import subprocess
import threading


class ProcResult:
    __slots__ = ("returncode", "stdout", "stderr", "timed_out", "truncated")

    def __init__(self, returncode, stdout, stderr, timed_out, truncated):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.timed_out = timed_out
        self.truncated = truncated


def _reader(stream, cap, sink, flag, proc):
    total = 0
    try:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            if total + len(chunk) > cap:
                sink.append(chunk[: max(0, cap - total)])
                flag.append(True)
                try:
                    proc.kill()
                except OSError:
                    pass
                break
            sink.append(chunk)
            total += len(chunk)
    except (OSError, ValueError):
        pass


def _writer(stream, data):
    try:
        stream.write(data)
    except (OSError, ValueError):
        pass
    finally:
        try:
            stream.close()
        except OSError:
            pass


def run(argv, cwd, env, timeout=60.0, max_stdout=64 << 20, max_stderr=1 << 20, input_bytes=None):
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise ValueError("argv must be a non-empty list of strings")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        argv,
        cwd=cwd,
        env=env,
        shell=False,
        stdin=subprocess.PIPE if input_bytes is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
        creationflags=creationflags,
    )
    out, err, out_flag, err_flag = [], [], [], []
    threads = [
        threading.Thread(target=_reader, args=(proc.stdout, max_stdout, out, out_flag, proc), daemon=True),
        threading.Thread(target=_reader, args=(proc.stderr, max_stderr, err, err_flag, proc), daemon=True),
    ]
    if input_bytes is not None:
        threads.append(threading.Thread(target=_writer, args=(proc.stdin, input_bytes), daemon=True))
    for t in threads:
        t.start()
    timed_out = False
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        proc.kill()
        proc.wait()
    for t in threads:
        t.join(timeout=5)
    for s in (proc.stdout, proc.stderr):
        try:
            s.close()
        except OSError:
            pass
    return ProcResult(proc.returncode, b"".join(out), b"".join(err), timed_out, bool(out_flag or err_flag))
