import asyncio
from io import BytesIO

from apps.windows.worker import Worker
from virtual_location.host import read_threaded_pipe


def test_synchronous_pipe_reads_in_order_and_stops_at_eof():
    received = []

    async def accept(line):
        await asyncio.sleep(0)
        received.append(line)

    asyncio.run(read_threaded_pipe(BytesIO(b"first\r\nsecond\n"), accept, 8192))
    assert received == [b"first\r\n", b"second\n"]


def test_desktop_worker_uses_utf8_excludes_other_workers_and_clears_on_eof(tmp_path):
    primary = Worker(preview=True, state_dir=tmp_path)
    secondary = None

    def request(command, **values):
        request_id = primary.request(command, **values)
        while isinstance(message := primary.messages.get(timeout=10), dict):
            if message.get("requestId") == request_id:
                assert message["ok"], message
                return message["data"]
        raise AssertionError(f"Worker exited with status {message}")

    try:
        device, = request("discover")["devices"]
        assert device["name"] == "iPhone 界面预览"
        secondary = Worker(preview=True, state_dir=tmp_path)
        assert secondary.messages.get(timeout=10)["errorCode"] == "BACKEND_ALREADY_RUNNING"
        assert secondary.process.wait(timeout=10) == 1

        session = request("prepare", deviceId=device["id"])["sessionId"]
        request("setLocation", sessionId=session, latitude=12.5, longitude=-45.25)
        assert list((tmp_path / "preview").glob("*.pending-clear"))
        primary.close_input()
        assert primary.process.wait(timeout=15) == 0
        assert not list((tmp_path / "preview").glob("*.pending-clear"))
    finally:
        for worker in (primary, secondary):
            if worker is not None:
                worker.close_input()
                if worker.process.poll() is None:
                    worker.process.kill()
                    worker.process.wait(timeout=10)
