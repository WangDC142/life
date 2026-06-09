from __future__ import annotations

import argparse
import ctypes
import sys
import time
import urllib.error
import urllib.parse
import urllib.request


SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 0x00000102
WAIT_OBJECT_0 = 0x00000000


def _wait_for_parent_exit(parent_pid: int) -> None:
    if not sys.platform.startswith("win"):
        while True:
            try:
                import os

                os.kill(parent_pid, 0)
            except OSError:
                return
            time.sleep(2)

    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenProcess(SYNCHRONIZE, False, int(parent_pid))
    if not handle:
        return
    try:
        while True:
            result = kernel32.WaitForSingleObject(handle, 2000)
            if result == WAIT_OBJECT_0:
                return
            if result != WAIT_TIMEOUT:
                return
    finally:
        kernel32.CloseHandle(handle)


def _request_tts_exit(server_url: str) -> None:
    base_url = server_url.rstrip("/")
    query = urllib.parse.urlencode({"command": "exit"})
    request_url = f"{base_url}/control?{query}"
    try:
        with urllib.request.urlopen(request_url, timeout=5):
            pass
    except urllib.error.HTTPError:
        pass
    except Exception:
        pass


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--parent-pid", type=int, required=True)
    parser.add_argument("--server-url", required=True)
    args = parser.parse_args()

    _wait_for_parent_exit(args.parent_pid)
    _request_tts_exit(args.server_url)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
