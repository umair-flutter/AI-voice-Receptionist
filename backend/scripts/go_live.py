"""Go live from your own computer with one command: no server, no domain, no port forwarding.

  python -m scripts.go_live                          # backend on port 8000
  python -m scripts.go_live --port 8010              # if 8000 is taken
  python -m scripts.go_live --number +15551234567    # first time with a Twilio number
  python -m scripts.go_live --provider vapi          # first time with a free Vapi number

What it does:
  1. Generates long random secrets in backend/.env if they are empty (webhook secret, dashboard API key,
     cron secret, signing secret) and copies the dashboard key into dashboard/.env.local.
  2. Starts a free Cloudflare quick tunnel (cloudflared) and writes its https URL to PUBLIC_BASE_URL.
  3. Starts the backend (uvicorn) with those settings.
  4. Re-points your Vapi phone number (and Twilio SMS webhook) at the new URL. Quick-tunnel URLs change on
     every start, so this step is what keeps calls working after a restart.
Press Ctrl+C to stop the tunnel and the backend.
"""
from __future__ import annotations

import argparse
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx

BACKEND = Path(__file__).resolve().parent.parent
ENV = BACKEND / ".env"
DASH_ENV = BACKEND.parent / "dashboard" / ".env.local"
TUNNEL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")
SECRET_KEYS = ("VAPI_WEBHOOK_SECRET", "DASHBOARD_API_KEY", "CRON_SECRET", "SIGNING_SECRET")
WINDOWS_CLOUDFLARED = [r"C:\Program Files (x86)\cloudflared\cloudflared.exe", r"C:\Program Files\cloudflared\cloudflared.exe"]


# ---------------------------------------------------------------- .env helpers
def read_env(path: Path) -> dict[str, str]:
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def set_env(path: Path, updates: dict[str, str]) -> None:
    """Replace KEY=... lines in place (keeping comments and order); append keys that are missing."""
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    done = set()
    for i, line in enumerate(lines):
        if "=" in line and not line.lstrip().startswith("#"):
            k = line.split("=", 1)[0].strip()
            if k in updates:
                lines[i] = f"{k}={updates[k]}"
                done.add(k)
    lines += [f"{k}={v}" for k, v in updates.items() if k not in done]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def ensure_secrets() -> list[str]:
    env = read_env(ENV)
    new = {k: secrets.token_urlsafe(32) for k in SECRET_KEYS if not env.get(k) or env.get(k) == "change-me"}
    if new:
        set_env(ENV, new)
    key = read_env(ENV)["DASHBOARD_API_KEY"]
    if DASH_ENV.exists() and read_env(DASH_ENV).get("BACKEND_API_KEY") != key:
        set_env(DASH_ENV, {"BACKEND_API_KEY": key})
        new["BACKEND_API_KEY (dashboard)"] = key
    return list(new)


# ---------------------------------------------------------------- processes
def find_cloudflared() -> str | None:
    found = shutil.which("cloudflared")
    if found:
        return found
    return next((p for p in WINDOWS_CLOUDFLARED if os.path.exists(p)), None)


def port_free(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


def start_tunnel(cloudflared: str, port: int, timeout: float = 45) -> tuple[subprocess.Popen, str]:
    proc = subprocess.Popen([cloudflared, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{port}"],
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    found: list[str] = []

    def reader():
        for line in proc.stdout:  # keep draining so cloudflared never blocks on a full pipe
            m = TUNNEL_RE.search(line)
            if m and not found:
                found.append(m.group(0))

    threading.Thread(target=reader, daemon=True).start()
    deadline = time.time() + timeout
    while time.time() < deadline and not found and proc.poll() is None:
        time.sleep(0.3)
    if not found:
        proc.terminate()
        raise RuntimeError("cloudflared did not print a tunnel URL (is the internet connection up?)")
    return proc, found[0]


def wait_for(url: str, timeout: float) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if httpx.get(url, timeout=5).status_code == 200:
                return True
        except httpx.HTTPError:
            pass
        time.sleep(1.5)
    return False


def stop(*procs: subprocess.Popen | None) -> None:
    for p in procs:
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                p.kill()


# ---------------------------------------------------------------- main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--business", default=None, help="Business id (default: DEFAULT_BUSINESS_ID)")
    ap.add_argument("--provider", choices=["twilio", "vapi"], default=None, help="First-time number setup: twilio or vapi")
    ap.add_argument("--number", help="First-time setup: your Twilio number, e.g. +15551234567")
    ap.add_argument("--area-code", help="First-time setup with --provider vapi: preferred US area code")
    ap.add_argument("--no-connect", action="store_true", help="Only start tunnel + backend; do not touch Vapi/Twilio")
    a = ap.parse_args()

    if not port_free(a.port):
        print(f"Port {a.port} is already in use. Stop what is using it, or run with --port 8010.")
        return 1
    cloudflared = find_cloudflared()
    if not cloudflared:
        print("cloudflared is not installed. Windows: `winget install Cloudflare.cloudflared`; "
              "Mac: `brew install cloudflared`. Then run this again.")
        return 1

    created = ensure_secrets()
    if created:
        print("Generated secrets in backend/.env:", ", ".join(created))
        if any("BACKEND_API_KEY" in c for c in created):
            print("  -> The dashboard key changed: restart the dashboard (npm run dev) so it picks it up.")

    print("Starting Cloudflare tunnel...")
    tunnel, url = start_tunnel(cloudflared, a.port)
    set_env(ENV, {"PUBLIC_BASE_URL": url})
    print("Public URL:", url)

    print(f"Starting backend on port {a.port}...")
    server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(a.port)],
                              cwd=BACKEND)
    try:
        if not wait_for(f"http://127.0.0.1:{a.port}/health", 60):
            print("Backend did not start; see the error above.")
            return 1
        print("Waiting for the tunnel to answer (DNS can take ~30s)...")
        if not wait_for(f"{url}/health", 90):
            print("WARNING: the public URL does not answer yet. Vapi calls may fail until it does.")

        env = read_env(ENV)
        if a.no_connect:
            pass
        elif not env.get("VAPI_API_KEY"):
            print("\nVAPI_API_KEY is empty, so no phone number was connected. Add it to backend/.env and run this again.")
        else:
            cmd = [sys.executable, "-m", "scripts.setup_vapi"]
            if a.business:
                cmd += ["--business", a.business]
            if a.provider:
                cmd += ["--provider", a.provider]
            if a.number:
                cmd += ["--number", a.number]
            if a.area_code:
                cmd += ["--area-code", a.area_code]
            print("\nConnecting the phone number to this URL...")
            subprocess.run(cmd, cwd=BACKEND)

        print(f"\nLive. Webhook: {url}/vapi/webhook   API docs: {url}/docs")
        print("Dashboard > Setup page shows what is still missing. Press Ctrl+C to stop.\n")
        while server.poll() is None and tunnel.poll() is None:
            time.sleep(1)
        print("The backend or the tunnel stopped.")
        return 1
    except KeyboardInterrupt:
        print("\nStopping...")
        return 0
    finally:
        stop(server, tunnel)


if __name__ == "__main__":
    sys.exit(main())
