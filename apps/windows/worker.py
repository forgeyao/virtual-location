"""Client for the desktop device worker's newline-delimited JSON protocol."""
import json
import os
from pathlib import Path
from queue import Queue
import subprocess
import sys
from threading import Thread
from uuid import uuid4


class Worker:
    def __init__(self, *, preview=False, state_dir=None):
        if getattr(sys, "frozen", False):
            args = [sys.executable, "--device-worker"]
            env = None
        else:
            args = [sys.executable, "-X", "utf8", "-m", "virtual_location.cli"]
            backend = Path(__file__).resolve().parents[2] / "backend"
            env = dict(os.environ, PYTHONPATH=str(backend))
        if preview:
            args.append("--demo")
        if state_dir is not None:
            args.extend(("--state-dir", str(state_dir)))
        args.append("serve")
        self.process = subprocess.Popen(
            args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.messages = Queue()
        Thread(target=self.read_output, daemon=True).start()

    def read_output(self):
        try:
            with self.process.stdout as output:
                for line in output:
                    try:
                        message = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(message, dict):
                        self.messages.put(message)
        except OSError:
            pass
        self.messages.put(self.process.wait())

    def request(self, command, **values):
        request_id = uuid4().hex
        pipe = self.process.stdin
        payload = json.dumps(dict(values, requestId=request_id, command=command), allow_nan=False)
        pipe.write(payload.encode("utf-8") + b"\n")
        pipe.flush()
        return request_id

    def close_input(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
