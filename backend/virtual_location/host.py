"""Host-specific support for the local device worker."""
import asyncio
from concurrent.futures import CancelledError
import errno
import os
from pathlib import Path
import threading


def default_state_dir():
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "VirtualLocation"
    return Path(__file__).resolve().parents[2] / ".state"


def lock_worker(file):
    if os.name == "nt":
        import msvcrt

        file.seek(0)
        try:
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN):
                raise
            raise BlockingIOError from exc
    else:
        import fcntl

        fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


async def read_threaded_pipe(stream, accept, limit):
    """Read inherited Windows stdin, which may be a synchronous pipe."""
    loop = asyncio.get_running_loop()
    lines = asyncio.Queue(maxsize=1)
    stopped = threading.Event()

    def deliver(line):
        if stopped.is_set():
            return False
        pending = lines.put(line)
        try:
            future = asyncio.run_coroutine_threadsafe(pending, loop)
        except RuntimeError:
            pending.close()
            return False
        try:
            future.result()
        except CancelledError:
            return False
        return True

    def read():
        try:
            while line := stream.readline(limit + 1):
                if len(line) > limit or not deliver(line):
                    break
        except OSError:
            pass
        finally:
            deliver(None)

    # A blocked stdin read must never prevent Ctrl+C or session shutdown.
    threading.Thread(target=read, daemon=True).start()
    try:
        while (line := await lines.get()) is not None:
            await accept(line)
    finally:
        stopped.set()
