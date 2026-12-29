"""ProxyWatch for Windows. Monitoring and repair preview run without elevation."""
from concurrent.futures import ThreadPoolExecutor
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


PROBE_TIMEOUT=8
PROBE_URLS=('https://api.ipify.org','https://www.cloudflare.com/cdn-cgi/trace')
PROBE_TIMINGS=('connect','tls','first_byte','total')
def probe_site(url, port):
    cmd=system / 'curl.exe'
    started=time.monotonic()
    result={'url':url,'error':''}
    try:
        reply=subprocess.run(
            [str(cmd),'-q','--proxy',f'http://127.0.0.1:{port}','--noproxy','localhost',
             '-fsS','--connect-timeout','5','--max-time',str(PROBE_TIMEOUT),'--max-filesize','4096',
             '--write-out','\nPROBE %{http_connect} %{http_code} %{time_connect} %{time_appconnect} %{time_starttransfer} %{time_total}',url],
            capture_output=True,timeout=PROBE_TIMEOUT+3,creationflags=subprocess.CREATE_NO_WINDOW)
        raw,_,stats=reply.stdout.decode('ascii',errors='replace').rpartition('\nPROBE ')
        values=stats.split()
        result['curl_code']=reply.returncode
        if len(values)==6:
            result['proxy_http'],result['http']=map(int,values[:2])
            result['seconds']=dict(zip(PROBE_TIMINGS,map(float,values[2:])))
        if reply.returncode:
            result['error']=' '.join(reply.stderr.decode('utf-8',errors='replace').split())[:600] or f'curl exited with code {reply.returncode}'
        else:
            raw=raw.strip()
            value=next((line[3:] for line in raw.splitlines() if line.startswith('ip=')),raw)
            try:
                ip=ipaddress.ip_address(value)
                if ip.is_global:
                    return str(ip),result
                result['error']='Response IP is not public'
            except ValueError:
                result['error']='Response did not contain a valid IP'
    except subprocess.TimeoutExpired as exc:
        detail=' '.join((exc.stderr or b'').decode('utf-8',errors='replace').split())[:600]
        result['error']='curl process deadline exceeded'+(f' ({detail})' if detail else '')
    except (OSError,ValueError) as exc:
        result['error']=f'{type(exc).__name__}: {exc}'[:600]
    finally:
        result['elapsed_ms']=round((time.monotonic()-started)*1000)
    return '',result

def probe(port):
    ip, primary = probe_site(PROBE_URLS[0], port)
    if ip:
        return ip, None
    ip, fallback = probe_site(PROBE_URLS[1], port)
    return ip, {"attempts": [primary, fallback], "recovered": bool(ip)}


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


def append_event(stamp, message):
    if log.exists() and log.stat().st_size > 131072:
        os.replace(log, state / "previous.log")
    with log.open("a", encoding="utf8") as f:
        f.write(stamp + " " + message + "\n")


def record(errors, stamp):
    append_event(stamp, ", ".join(errors) or "checks passed")


def audit_paths():
    try:
        apps = command(Tray.repair_command() + ['-Audit'], 65).splitlines()
        return [name + ' path changed' for name in apps if name]
    except Exception:
        return ['path audit failed']


def worker(once=False):
    audit_due = probe_due = 0
    audit_job = probe_job = None
    audit_issues = []
    last_issues = None
    probe_key = current_key = None
    exit_ip, verified_at, last_probe_diagnosis = None, "", ""
    requested_at = completed_at = 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        while once or not stop.exists():
            now = time.monotonic()
            current_request = Tray.requested_at
            if current_request > requested_at:
                requested_at = current_request
                if audit_job is None:
                    audit_due = 0
                if probe_job is None:
                    probe_due = 0

            if audit_job is None and now >= audit_due:
                audit_job = pool.submit(audit)
                audit_due = now + 300
            if once or (audit_job is not None and audit_job.done()):
                audit_issues = audit_job.result()
                audit_job = None

            options = Tray.options.copy()
            try:
                counts, errors, port, listeners = collect()
            except (OSError, ValueError, psutil.Error) as exc:
                counts, port, listeners = {}, None, set()
                errors = ["check failed: " + type(exc).__name__]

            enabled = options.get("probe", False)
            key = (port, frozenset(listeners), enabled)
            if key != current_key:
                current_key = key
                exit_ip, verified_at, probe_due = None, "", 0

            diagnosis = None
            if probe_job is not None and probe_job.done():
                observed, diagnosis = probe_job.result()
                probe_job = None
                if probe_key == key:
                    exit_ip = observed
                    verified_at = timestamp()
                    probe_due = now + (60 if exit_ip else 15)

            if enabled and listeners and probe_job is None and now >= probe_due:
                probe_key = key
                probe_job = pool.submit(probe, port)
                if once:
                    exit_ip, diagnosis = probe_job.result()
                    probe_job = None
                    verified_at = timestamp()

            errors = errors + audit_issues
            if exit_ip == "":
                errors.append("exit unavailable")
            elif exit_ip and options.get("expected") and exit_ip != options["expected"]:
                errors.append("unexpected exit")

            stamp = timestamp()
            manual = requested_at > completed_at and audit_job is None and probe_job is None
            if manual:
                completed_at = requested_at
            if diagnosis:
                last_probe_diagnosis = datetime.datetime.now().isoformat(timespec="milliseconds")
            data = dict(time=stamp, apps=counts, exit_ip=exit_ip, verified_at=verified_at,
                        issues=errors, manual=manual, manual_completed_at=completed_at,
                        auditing=audit_job is not None, last_probe_diagnosis=last_probe_diagnosis)
            if port is not None:
                data["port"] = port
            if once:
                return data

            try:
                if diagnosis:
                    append_event(stamp, "probe " + json.dumps(diagnosis, ensure_ascii=False, separators=(",", ":")))
                if (errors != last_issues or manual) and (errors or audit_job is None):
                    record(errors, stamp)
                    last_issues = errors
            except OSError:
                errors.append("log failed")
            Tray.notify(data)
            Tray.refresh.wait(1 if audit_job or probe_job else 5)
            Tray.refresh.clear()


def timestamp():
    return datetime.datetime.now().isoformat(timespec="seconds")


def audit():
    return firewall() + audit_paths()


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

