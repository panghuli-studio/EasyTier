import json
import secrets
import statistics
import subprocess
import sys
import time

# usage: throughput-lab.py IMAGE MODE [RUNS]
#   MODE: latency (upstream latency-first only) | quality (quality_first on)
# The image must contain iperf3. Two nodes, one direct overlay link, TCP over the overlay.
image, mode = sys.argv[1], sys.argv[2]
runs = int(sys.argv[3]) if len(sys.argv) > 3 else 5
assert mode in ("latency", "quality")
prefix = "et-tp-" + secrets.token_hex(4)
network = prefix + "-net"
names = {n: prefix + "-" + n for n in ("a", "b")}


def run(*args, timeout=60):
    result = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout


try:
    run("docker", "network", "create", "--label", "panghuli.lab=" + prefix, "--internal", "--subnet", "172.29.239.0/24", network)
    secret = secrets.token_hex(24)
    for name, address, overlay in [("b", "172.29.239.22", "fd12:8123:c00::3/64"), ("a", "172.29.239.21", "fd12:8123:c00::2/64")]:
        peers = [] if name == "b" else ["--peers", "udp://172.29.239.22:11010"]
        run(
            "docker", "run", "-d", "--label", "panghuli.lab=" + prefix, "--name", names[name], "--network", network,
            "--ip", address, "--device", "/dev/net/tun", "--cap-add", "NET_ADMIN", "--cpus", "2",
            "--entrypoint", "easytier-core", image,
            "--network-name", prefix, "--network-secret", secret, "--ipv6", overlay,
            "--hostname", names[name], "--dev-name", "et0", "--mtu", "1428", "--listeners", "udp://0.0.0.0:11010",
            "--stun-servers", "--stun-servers-v6", "--disable-upnp", "true", "--disable-tcp-hole-punching", "true",
            "--latency-first", "true", *(["--quality-first", "true"] if mode == "quality" else []), *peers,
        )
    deadline = time.monotonic() + 60
    while True:
        try:
            rows = json.loads(run("docker", "exec", names["a"], "easytier-cli", "-o", "json", "peer"))
            if any(r["hostname"] == names["b"] and r["cost"] == "p2p" for r in rows):
                break
        except (RuntimeError, json.JSONDecodeError):
            pass
        assert time.monotonic() < deadline, "no direct link"
        time.sleep(1)
    time.sleep(10)
    run("docker", "exec", "-d", names["b"], "iperf3", "-s")
    time.sleep(1)
    rates = []
    for _ in range(runs):
        out = json.loads(run("docker", "exec", names["a"], "iperf3", "-c", "fd12:8123:c00::3", "-t", "10", "-J", timeout=60))
        rates.append(out["end"]["sum_received"]["bits_per_second"] / 1e6)
    print(json.dumps({"image": image, "mode": mode, "mbit_s": [round(r, 1) for r in rates], "median": round(statistics.median(rates), 1)}))
finally:
    for n in names.values():
        subprocess.run(["docker", "rm", "-f", n], capture_output=True, timeout=30)
    subprocess.run(["docker", "network", "rm", network], capture_output=True, timeout=30)
