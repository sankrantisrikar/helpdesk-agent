"""Start the real console for scripts and browser tests, and stop it afterwards."""
from __future__ import annotations

import re
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@contextmanager
def running_console(*options: str):
    """Yields the sign-in link of a console on a free port. Example option: --demo"""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-m", "console", *options, "--no-open", "--port", str(port)],
        cwd=ROOT, stdout=subprocess.PIPE, text=True)
    try:
        for line in process.stdout:
            found = re.search(r"http://\S+#key=\S+", line)
            if found:
                break
        else:
            raise RuntimeError("the console stopped before printing a link")
        for _ in range(100):
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", port)) == 0:
                    break
            if process.poll() is not None:
                raise RuntimeError("the console stopped during startup")
            time.sleep(0.05)
        yield found.group(0)
    finally:
        process.terminate()
        process.wait(timeout=10)
