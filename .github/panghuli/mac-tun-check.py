#!/usr/bin/env python3
"""Check the addresses a fresh macOS TUN carries, run as root on a disposable host."""

import os
import platform
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

CASES = {
    "ipv6-only": ({"ET_IPV6": "fd77:244::6/64"}, "fd77:244::6", set()),
    "ipv4": ({"ET_IPV4": "10.77.244.6/24"}, "10.77.244.6", {"10.77.244.6"}),
}


def interfaces() -> set[str]:
    return set(subprocess.check_output(["ifconfig", "-l"], text=True).split())


def addresses(device: str) -> tuple[set[str], set[str]]:
    text = subprocess.check_output(["ifconfig", device], text=True)
    ipv4 = set(re.findall(r"^\s*inet (\S+)", text, re.MULTILINE))
    ipv6 = {
        value.split("%")[0]
        for value in re.findall(r"^\s*inet6 (\S+)", text, re.MULTILINE)
    }
    return ipv4, ipv6


def run(core: Path, name: str) -> None:
    env_extra, requested, expected_ipv4 = CASES[name]
    log = Path(os.environ.get("RUNNER_TEMP", "/tmp")) / f"mac-tun-check-{name}.log"
    before = interfaces()
    env = os.environ | env_extra | {
        "ET_NETWORK_NAME": "tun-check-" + secrets.token_hex(4),
        "ET_NETWORK_SECRET": secrets.token_hex(16),
        "ET_NO_LISTENER": "true",
    }
    with log.open("wb") as output:
        process = subprocess.Popen(
            [str(core)], env=env, stdout=output, stderr=subprocess.STDOUT
        )
    try:
        deadline = time.monotonic() + 30
        while True:
            new = [
                device
                for device in interfaces() - before
                if device.startswith("utun")
            ]
            if new and requested in set().union(*addresses(new[0])):
                break
            if process.poll() is not None or time.monotonic() > deadline:
                sys.stdout.write(log.read_text(errors="replace")[-4000:])
                raise SystemExit(f"{name}: no TUN with {requested} appeared")
            time.sleep(0.5)
        time.sleep(2)
        ipv4, ipv6 = addresses(new[0])
        print(f"{name}: {new[0]} inet={sorted(ipv4)} inet6={sorted(ipv6)}")
        if ipv4 != expected_ipv4:
            raise SystemExit(f"{name}: expected IPv4 {sorted(expected_ipv4)}")
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
    deadline = time.monotonic() + 10
    while interfaces() - before:
        if time.monotonic() > deadline:
            raise SystemExit(f"{name}: TUN left behind: {sorted(interfaces() - before)}")
        time.sleep(0.5)


def main() -> None:
    if os.geteuid() != 0 or platform.system() != "Darwin" or len(sys.argv) != 2:
        raise SystemExit("usage: sudo mac-tun-check.py <easytier-core>")
    for name in CASES:
        run(Path(sys.argv[1]), name)


if __name__ == "__main__":
    main()
