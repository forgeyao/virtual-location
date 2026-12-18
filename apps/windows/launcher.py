"""Dispatch the bundled Windows executable to the UI or its background workers."""
import sys


def attach_worker_streams():
    """Wrap the redirected handles when the windowed runtime omits stdio."""
    import _winapi
    import msvcrt
    import os

    process = _winapi.GetCurrentProcess()
    streams = (
        ("stdin", _winapi.STD_INPUT_HANDLE, "r", os.O_RDONLY),
        ("stdout", _winapi.STD_OUTPUT_HANDLE, "w", os.O_WRONLY),
        ("stderr", _winapi.STD_ERROR_HANDLE, "w", os.O_WRONLY),
    )
    for name, standard_handle, mode, flags in streams:
        if getattr(sys, name) is not None:
            continue
        handle = _winapi.GetStdHandle(standard_handle)
        if handle is None:
            stream = open(os.devnull, mode, encoding="utf-8")
        else:
            duplicate = _winapi.DuplicateHandle(
                process, handle, process, 0, False, _winapi.DUPLICATE_SAME_ACCESS,
            )
            try:
                fd = msvcrt.open_osfhandle(duplicate, flags | os.O_BINARY | os.O_NOINHERIT)
            except OSError:
                _winapi.CloseHandle(duplicate)
                raise
            stream = open(fd, mode, encoding="utf-8", buffering=1)
        setattr(sys, name, stream)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--device-worker"]:
        del sys.argv[1]
        attach_worker_streams()
        from virtual_location.cli import main
    elif sys.argv[1:2] == ["--download-ddi"]:
        del sys.argv[1]
        attach_worker_streams()
        from virtual_location.ddi import main
    else:
        from apps.windows.__main__ import main

    main()
