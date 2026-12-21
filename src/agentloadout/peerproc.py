"""Which local process sent a request to the web UI, and does it run inside an agent? (rework T3, Linux)

The client's TCP connection is looked up in /proc/net/tcp{,6} (local = client port, remote = server
port), its socket inode in /proc/<pid>/fd, and then the environment of that process and of every parent
is searched for pin.AGENT_MARKERS. When the connection's process or its own environment cannot be
determined the answer is "unknown", which the wizard refuses (fail closed). A parent whose environment
cannot be read (another user, or a process made non-dumpable with prctl) ends the walk as "ok": that
is not fail closed. Other systems are "unsupported" and use `agentloadout set-pin`.

This check is weak (rework B4): a browser started by an agent with a clean environment and detached from
the agent passes, and so does a browser built into an agent app (its processes carry no markers). The
one-time terminal code (setup_code) is the real safeguard; this only stops the plain cases, such as curl
from an agent's shell.
"""
from __future__ import annotations

import ipaddress
import os
import sys

from . import pin

MAX_DEPTH = 64


def supported() -> bool:
    return sys.platform.startswith("linux") and os.path.isdir("/proc/self/fd")


def _addr(hexaddr: str) -> tuple[ipaddress._BaseAddress, int]:
    host, port = hexaddr.split(":")
    raw = bytes.fromhex(host)
    if len(raw) == 4:
        ip = ipaddress.IPv4Address(raw[::-1])
    else:  # four 32-bit words, each in host (little-endian) order
        ip = ipaddress.IPv6Address(b"".join(raw[i:i + 4][::-1] for i in range(0, 16, 4)))
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
    return ip, int(port, 16)


def socket_inode(client_port: int, server_port: int) -> int | None:
    """Inode of the client's end of the loopback connection client_port -> server_port."""
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(table) as fh:
                rows = fh.read().splitlines()[1:]
        except OSError:
            continue
        for row in rows:
            f = row.split()
            try:
                (lip, lport), (rip, rport) = _addr(f[1]), _addr(f[2])
                inode = int(f[9])
            except (IndexError, ValueError):
                continue
            if lport == client_port and rport == server_port and lip.is_loopback and rip.is_loopback and inode:
                return inode
    return None


def pids_with_socket(inode: int) -> list[int]:
    target = f"socket:[{inode}]"
    found = []
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            for fd in os.listdir(f"/proc/{name}/fd"):
                if os.readlink(f"/proc/{name}/fd/{fd}") == target:
                    found.append(int(name))
                    break
        except OSError:  # gone, or another user's process
            continue
    return found


def read_env(pid: int) -> dict | None:
    """Environment of a process, None when it cannot be read (another user, gone)."""
    try:
        with open(f"/proc/{pid}/environ", "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    env = {}
    for item in raw.split(b"\0"):
        k, sep, v = item.partition(b"=")
        if sep:
            env[k.decode("utf-8", "replace")] = v.decode("utf-8", "replace")
    return env


def parent(pid: int) -> int | None:
    try:
        with open(f"/proc/{pid}/stat") as fh:
            stat = fh.read()
        return int(stat[stat.rindex(")") + 2:].split()[1])
    except (OSError, ValueError, IndexError):
        return None


def chain_verdict(pid: int, env_of=read_env, parent_of=parent) -> str:
    """'agent' when the process or a parent carries an agent marker, 'unknown' when the process itself
    cannot be read, else 'ok'. The walk stops at pid 1 or at the first parent whose environment cannot
    be read (another user, such as sshd, or a process that called prctl(PR_SET_DUMPABLE, 0)); that parent
    and everything above it count as clean, an accepted gap (an SSH login must not be refused)."""
    env = env_of(pid)
    if env is None:
        return "unknown"
    seen = 0
    while True:
        if pin.agent_markers(env):
            return "agent"
        seen += 1
        pid = parent_of(pid)
        if not pid or pid <= 1 or seen >= MAX_DEPTH:
            return "ok"
        env = env_of(pid)
        if env is None:
            return "ok"


def verdict(client_port: int, server_port: int) -> str:
    """'ok', 'agent', 'unknown' or 'unsupported' for the process that holds this client connection."""
    if not supported():
        return "unsupported"
    try:
        inode = socket_inode(client_port, server_port)
        pids = pids_with_socket(inode) if inode else []
        if not pids:
            return "unknown"
        results = [chain_verdict(p) for p in pids]
    except Exception:  # noqa: BLE001 - anything odd is refused, never allowed
        return "unknown"
    for r in ("agent", "unknown"):
        if r in results:
            return r
    return "ok"
