"""Reliable one-click launcher for the Erasr AI client demo."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
import json


BASE_DIR = Path(__file__).resolve().parent
PORT = os.getenv("ERASR_PORT", "5051")
APP_URL = f"http://localhost:{PORT}/"
HEALTH_URL = f"{APP_URL}api/health"
APP_VERSION = "2026.12.05.4"


def server_is_ready() -> bool:
    """Check Erasr directly, bypassing any Windows/browser proxy settings."""
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(HEALTH_URL, timeout=1.0) as response:
            return response.status == 200 and b'"ok":true' in response.read()
    except (OSError, urllib.error.URLError):
        return False


def running_version() -> str | None:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(HEALTH_URL, timeout=1.0) as response:
            return json.loads(response.read().decode("utf-8")).get("version")
    except (OSError, ValueError, urllib.error.URLError):
        return None


def stop_stale_server() -> None:
    """Stop only a Python app.py listener on Erasr's configured local port."""
    command = (
        f"$listeners=Get-NetTCPConnection -LocalPort {int(PORT)} -State Listen -ErrorAction SilentlyContinue;"
        "foreach($listener in $listeners){"
        "$processInfo=Get-CimInstance Win32_Process -Filter \"ProcessId=$($listener.OwningProcess)\";"
        "if($processInfo.ExecutablePath -like '*python*' -and $processInfo.CommandLine -like '*app.py*'){"
        "Stop-Process -Id $listener.OwningProcess -Force}}"
    )
    subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        cwd=BASE_DIR,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=8,
        check=False,
    )
    for _ in range(20):
        if not server_is_ready():
            return
        time.sleep(0.15)


def show_error(message: str) -> None:
    ctypes.windll.user32.MessageBoxW(0, message, "Erasr AI could not start", 0x10)


def start_server() -> None:
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    executable = pythonw if pythonw.exists() else Path(sys.executable)
    environment = os.environ.copy()
    environment["PORT"] = PORT
    environment["NO_PROXY"] = "localhost,127.0.0.1"
    environment["no_proxy"] = "localhost,127.0.0.1"

    log_path = BASE_DIR / "erasr_server.log"
    with log_path.open("a", encoding="utf-8") as log_file:
        log_file.write(f"\n--- Starting Erasr AI at {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        log_file.flush()
        subprocess.Popen(
            [str(executable), "-B", str(BASE_DIR / "app.py")],
            cwd=BASE_DIR,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
            close_fds=True,
        )


def open_demo() -> None:
    chrome_locations = (
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files"))
        / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)"))
        / "Google/Chrome/Application/chrome.exe",
    )
    chrome = next((path for path in chrome_locations if path.exists()), None)
    if chrome:
        subprocess.Popen([str(chrome), APP_URL], close_fds=True)
    else:
        webbrowser.open(APP_URL)


def main() -> None:
    if server_is_ready() and running_version() != APP_VERSION:
        stop_stale_server()
    if not server_is_ready():
        start_server()
        for _ in range(60):
            time.sleep(0.25)
            if server_is_ready():
                break

    if server_is_ready():
        open_demo()
        return

    show_error(
        "Erasr AI did not start. Please send the erasr_server.log file "
        "from the Client Demo Erasr AI folder for diagnosis."
    )


if __name__ == "__main__":
    main()
