"""ProxyWatch for Windows. No elevation or controller access."""
import ctypes
import datetime
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import winreg

import psutil
import Tray

state = Path(os.environ["LOCALAPPDATA"]) / "ProxyWatch"
log = state / "events.log"
stop = state / "stop"
settings = state / "options.json"
system = Path(os.environ["SystemRoot"]) / "System32"
apps = {
    "claude.exe": "Claude", "claude-code.exe": "ClaudeCode",
    "codex.exe": "Codex", "codex-code-mode-host.exe": "Codex",
    "antigravity.exe": "Antigravity", "agy-desktop-helper.exe": "Antigravity",
    "agy-desktop-rtc.exe": "Antigravity", "language_server_windows_x64.exe": "Antigravity",
    "muse.root.exe": "Muse", "muse.chromehost.exe": "Muse", "muse.fileworker.exe": "Muse",
}


def system_port():
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                        r"Software\Microsoft\Windows\CurrentVersion\Internet Settings") as key:
        if not winreg.QueryValueEx(key, "ProxyEnable")[0]:
            return None
        value = winreg.QueryValueEx(key, "ProxyServer")[0]
    return parse_port(value)


def parse_port(value):
    entries = dict(item.split("=", 1) for item in value.lower().split(";") if "=" in item)
    addr = entries.get("https", entries.get("http", value)).strip().removeprefix("http://")
    host, _, port = addr.rpartition(":")
    if host.lower() in ("127.0.0.1", "localhost") and port.isdecimal() and 0 < int(port) < 65536:
        return int(port)


def command(args, seconds):
    return subprocess.run(args, capture_output=True, check=True, timeout=seconds,
                          creationflags=subprocess.CREATE_NO_WINDOW).stdout.decode("ascii").strip()


def firewall():
    try:
        result = command([system / "WindowsPowerShell/v1.0/powershell.exe", "-NoProfile",
                          "-NonInteractive", "-Command",
                          "$ErrorActionPreference='Stop'; Get-NetFirewallProfile -PolicyStore ActiveStore | "
                          "ForEach-Object { $_.Name + '=' + [string]$_.Enabled }"], 15)
        profiles = dict(row.split("=") for row in result.splitlines())
        if set(profiles) == {"Public", "Private", "Domain"}:
            return ["firewall " + k for k, v in profiles.items() if v != "True"]
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return ["firewall unknown"]


def probe(port):
    # Never retry without a proxy, even when NO_PROXY is set.
    try:
        text = command([system / "curl.exe", "-q", "--proxy", f"http://127.0.0.1:{port}",
                        "--noproxy", "localhost", "-fsS", "--max-time", "5",
                        "--max-filesize", "128", "https://api.ipify.org"], 7)
        ip = ipaddress.ip_address(text)
        if ip.is_global:
            return str(ip)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return ""


def local(address):
    return ipaddress.ip_address(address.split("%")[0]).is_loopback


def inspect(connections, port, pids, virtual):
    errors, listeners = set(), set()
    counts = {name: dict(tcp=0, proxy=0, tun=0, udp=0, other=0, local=0)
              for name in pids.values()}
    for con in connections:
        if not con.laddr:
            continue
        src = con.laddr.ip
        if con.laddr.port == port and (con.status == "LISTEN" or con.type == 2):
            if not local(src):
                errors.add("exposed TCP" if con.type == 1 else "exposed UDP")
            if con.type == 1 and src == "127.0.0.1":
                listeners.add(con.pid)
        if con.pid not in pids:
            continue
        name = pids[con.pid]
        row = counts[name]
        if con.type == 2:
            row["udp"] += 1
        elif con.raddr and con.status in ("ESTABLISHED", "SYN_SENT"):
            row["tcp"] += 1
            if local(con.raddr.ip):
                row["proxy" if con.raddr.port == port else "local"] += 1
            elif src in virtual:
                row["tun"] += 1
            elif ipaddress.ip_address(con.raddr.ip.split("%")[0]).is_global:
                row["other"] += 1
                errors.add(name + " unexpected TCP")
            else:
                row["local"] += 1
    if not listeners:
        errors.add("proxy missing")
    return counts, sorted(errors), listeners


def collect():
    try:
        detected = system_port()
    except (OSError, ValueError):
        detected = None
    port = Tray.options.get("port") or detected or 7890
    pids = {p.pid: apps[n] for p in psutil.process_iter(["name"])
            if (n := (p.info["name"] or "").lower()) in apps}
    virtual = {addr.address for name, addresses in psutil.net_if_addrs().items()
               if any(k in name.lower() for k in ("clash", "mihomo", "wintun", "sing-box"))
               for addr in addresses}
    counts, errors, listeners = inspect(psutil.net_connections("inet"), port, pids, virtual)
    if detected != port:
        errors.append("proxy settings")
    return counts, errors, port, listeners


def record(errors, stamp):
    if log.exists() and log.stat().st_size > 131072:
        os.replace(log, state / "previous.log")
    with log.open("a", encoding="utf8") as f:
        f.write(stamp + " " + (", ".join(errors) or "checks passed") + "\n")


def audit_paths():
    try:
        apps = command(Tray.repair_command() + ['-Audit'], 65).splitlines()
        return [name + ' path changed' for name in apps if name]
    except Exception:
        return ['path audit failed']


def worker(once=False):
    due = next_ip = 0
    previous = last = ip = None
    checked = ""
    manual = False
    while once or not stop.exists():
        now = time.monotonic()
        try:
            if manual or now >= due:
                fw = firewall() + audit_paths()
                due = now + 300
            counts, errors, port, listeners = collect()
            errors += fw
            enabled = Tray.options.get("probe", False)
            key = (port, sorted(str(pid) for pid in listeners), enabled)
            if key != previous:
                ip, checked, next_ip, previous = None, "", 0, key
            if enabled and listeners and (manual or now >= next_ip):
                ip = probe(port)
                checked = datetime.datetime.now().isoformat(timespec="seconds")
                next_ip = now + 60
            if ip == "":
                errors.append("exit unavailable")
            elif ip and Tray.options.get("expected") and ip != Tray.options["expected"]:
                errors.append("unexpected exit")
            data = dict(apps=counts, port=port, exit_ip=ip, verified_at=checked)
        except Exception as exc:
            data, errors = {"apps": {}}, ["check failed: " + type(exc).__name__]
            due = 0
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        data.update(time=stamp, issues=errors, manual=manual)
        if once:
            return data
        if errors != last or manual:
            try:
                record(errors, stamp)
            except OSError:
                errors.append("log failed")
        last = errors
        Tray.notify(data)
        manual = Tray.refresh.wait(5)
        Tray.refresh.clear()


def save():
    tmp = settings.with_suffix(".tmp")
    tmp.write_text(json.dumps(Tray.options), encoding="utf8")
    os.replace(tmp, settings)


def main():
    if "--test" in sys.argv:
        result = worker(True)
        return int("port" not in result or "firewall unknown" in result["issues"] or "path audit failed" in result["issues"])
    kernel = ctypes.windll.kernel32
    kernel.CreateMutexW.restype = ctypes.c_void_p
    lock = kernel.CreateMutexW(None, False, "Local\\ProxyWatchTray01")
    if not lock or kernel.GetLastError() == 183:
        return 0
    state.mkdir(exist_ok=True)
    if settings.exists():
        options = json.loads(settings.read_text(encoding="utf8"))
        port = options.get("port")
        if port and (type(port) is not int or not 0 < port <= 65535):
            raise ValueError("port")
        Tray.options.update(options)
    Tray.save_options = save
    stop.unlink(missing_ok=True)
    Tray.start(worker, stop, log)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        ctypes.windll.user32.MessageBoxW(None, "启动失败，请检查本地配置。 " + type(exc).__name__, "ProxyWatch", 16)
        sys.exit(1)

