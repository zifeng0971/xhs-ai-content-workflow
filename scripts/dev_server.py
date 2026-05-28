from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def resolve_python() -> str:
    venv_python = ROOT / ".venv" / "bin" / "python"
    if venv_python.exists():
        return str(venv_python)
    return sys.executable


def build_uvicorn_command(port: int) -> list[str]:
    return [
        resolve_python(),
        "-m",
        "uvicorn",
        "app.main:app",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--reload",
    ]


def find_port_processes(port: int) -> list[dict[str, str]]:
    try:
        result = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
    except FileNotFoundError:
        return []
    processes = []
    for line in result.stdout.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2:
            processes.append({"command": parts[0], "pid": parts[1], "line": line})
    return processes


def kill_processes(processes: list[dict[str, str]]) -> None:
    for process in processes:
        os.kill(int(process["pid"]), signal.SIGTERM)


def wait_for_port_release(port: int, timeout_seconds: float = 5.0) -> None:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        if not find_port_processes(port):
            return
        time.sleep(0.2)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start the local Dashboard dev server.")
    parser.add_argument("--port", type=int, default=8001, help="Local port to bind. Defaults to 8001.")
    parser.add_argument("--kill-existing", action="store_true", help="Kill existing process listening on the selected port.")
    args = parser.parse_args()

    processes = find_port_processes(args.port)
    if processes and not args.kill_existing:
        print(f"Port {args.port} is already in use:")
        for process in processes:
            print(f"  PID {process['pid']}: {process['line']}")
        print("Re-run with --kill-existing to stop the old process.")
        raise SystemExit(1)
    if processes:
        print(f"Killing existing process(es) on port {args.port}:")
        for process in processes:
            print(f"  PID {process['pid']}: {process['line']}")
        kill_processes(processes)
        wait_for_port_release(args.port)

    env = os.environ.copy()
    env["CURRENT_PORT"] = str(args.port)
    command = build_uvicorn_command(args.port)
    print(f"Dashboard: http://127.0.0.1:{args.port}/dashboard")
    print(f"API Docs: http://127.0.0.1:{args.port}/docs")
    subprocess.run(command, cwd=ROOT, env=env, check=True)


if __name__ == "__main__":
    main()
