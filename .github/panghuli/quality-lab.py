import json
import os
import re
import secrets
import subprocess
import sys
import time
from pathlib import Path

image = sys.argv[1]
quality_first = "--quality" in sys.argv[2:]
prefix = "et-quality-" + secrets.token_hex(4)
network = prefix + "-net"
nodes = {name: prefix + "-" + name for name in ["a", "b", "hub"]}
toolbox = "gravitl/netclient:v1.8.0@sha256:7fe0cf6ea150f7a850d123d986822dc55826a258d58365091f290a380a344816"
events = []
secret = secrets.token_hex(24)


def run(*args, timeout=20):
    result = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout


def tool(node, *args):
    return run(
        "docker", "run", "--rm", "--network", "container:" + nodes[node],
        "--cap-add", "NET_ADMIN", "--entrypoint", args[0], toolbox, *args[1:],
    )


def wait_route(target, deadline=60):
    start = time.monotonic()
    while time.monotonic() - start < deadline:
        try:
            rows = json.loads(run("docker", "exec", nodes["a"], "easytier-cli", "-o", "json", "route"))
        except (RuntimeError, json.JSONDecodeError, subprocess.TimeoutExpired) as error:
            events.append({"ts": time.time(), "target": target, "elapsed": round(time.monotonic() - start, 3), "not_ready": str(error)})
            time.sleep(1)
            continue
        route = next((row for row in rows if row["hostname"] == nodes["b"]), None)
        events.append({"ts": time.time(), "target": target, "elapsed": round(time.monotonic() - start, 3), "route": route})
        if route and route["next_hop_hostname_lat_first"] == target:
            return round(time.monotonic() - start, 3)
        time.sleep(1)
    raise RuntimeError("route did not converge to " + target)


def ping():
    output = tool("a", "ping", "-6", "-c", "4", "-W", "2", "fd12:8123:b00::3")
    assert "4 packets received" in output, output
    match = re.search(r"= [\d.]+/([\d.]+)/", output)
    assert match is not None, output
    average = float(match.group(1))
    assert average < 80, output
    return output


# Dependency preparation is outside the route convergence deadline.
run("docker", "pull", toolbox, timeout=300)
run("docker", "image", "inspect", image)

try:
    run("docker", "network", "create", "--label", "panghuli.lab=" + prefix, "--internal", "--subnet", "172.29.237.0/24", network)
    for name, address, overlay in [
        ("hub", "172.29.237.23", "fd12:8123:b00::1/64"),
        ("b", "172.29.237.22", "fd12:8123:b00::3/64"),
        ("a", "172.29.237.21", "fd12:8123:b00::2/64"),
    ]:
        peers = [] if name == "hub" else ["--peers", "udp://172.29.237.23:11010"]
        if name == "a":
            peers.append("udp://172.29.237.22:11010")
        run(
            "docker", "run", "-d", "--env", "RUST_LOG=warn,easytier_core::peers::conn::peer_conn_ping=trace",
            "--label", "panghuli.lab=" + prefix, "--name", nodes[name], "--network", network,
            "--ip", address, "--device", "/dev/net/tun", "--cap-add", "NET_ADMIN",
            image, "--network-name", prefix, "--network-secret", secret,
            "--ipv6", overlay, "--hostname", nodes[name], "--dev-name", "et0",
            "--mtu", "1428", "--listeners", "udp://0.0.0.0:11010",
            "--stun-servers", "--stun-servers-v6", "--disable-upnp", "true",
            "--disable-tcp-hole-punching", "true", "--latency-first", "true",
            *(["--quality-first", "true"] if quality_first else []), *peers,
        )
    wait_route("DIRECT")
    for node, destination in [("a", "172.29.237.22"), ("b", "172.29.237.21")]:
        tool(node, "tc", "qdisc", "replace", "dev", "eth0", "root", "handle", "1:", "prio", "bands", "3")
        tool(node, "tc", "qdisc", "replace", "dev", "eth0", "parent", "1:3", "handle", "30:", "netem", "delay", "80ms")
        tool(node, "tc", "filter", "add", "dev", "eth0", "protocol", "ip", "parent", "1:", "prio", "1", "u32", "match", "ip", "dst", destination + "/32", "flowid", "1:3")
    relay_seconds = wait_route(nodes["hub"])
    time.sleep(18)
    relay_ping = ping()
    peers = json.loads(run("docker", "exec", nodes["a"], "easytier-cli", "-o", "json", "peer"))
    direct = next(row for row in peers if row["hostname"] == nodes["b"])
    assert direct["cost"] == "p2p" and float(direct["lat_ms"]) > 140, direct
    for node in ["a", "b"]:
        events.append({"ts": time.time(), "remove_qdisc": node, "qdisc": json.loads(tool(node, "tc", "-s", "-j", "qdisc", "show", "dev", "eth0"))})
        tool(node, "tc", "qdisc", "del", "dev", "eth0", "root")
    direct_seconds = wait_route("DIRECT")
    loss_result = None
    if quality_first:
        for node, destination in [("a", "172.29.237.22"), ("b", "172.29.237.21")]:
            tool(node, "tc", "qdisc", "replace", "dev", "eth0", "root", "handle", "1:", "prio", "bands", "3")
            tool(node, "tc", "qdisc", "replace", "dev", "eth0", "parent", "1:3", "handle", "30:", "netem", "loss", "30%")
            tool(node, "tc", "filter", "add", "dev", "eth0", "protocol", "ip", "parent", "1:", "prio", "1", "u32", "match", "ip", "dst", destination + "/32", "flowid", "1:3")
        loss_seconds = wait_route(nodes["hub"])
        time.sleep(20)
        loss_ping = ping()
        for node in ["a", "b"]:
            events.append({"ts": time.time(), "remove_qdisc": node, "qdisc": json.loads(tool(node, "tc", "-s", "-j", "qdisc", "show", "dev", "eth0"))})
            tool(node, "tc", "qdisc", "del", "dev", "eth0", "root")
        loss_result = {"relay_seconds": loss_seconds, "relay_ping": loss_ping, "recover_seconds": wait_route("DIRECT", 180)}
    print(json.dumps({"loss_result": loss_result, "relay_seconds": relay_seconds, "restored_direct_seconds": direct_seconds,
                      "relay_ping": relay_ping, "direct_ping": ping()}, indent=2))
finally:
    try:
        with open(os.environ.get("QUALITY_EVENTS", "quality-events.json"), "w") as output:
            json.dump(events, output, indent=2)
        directory = Path(os.environ.get("QUALITY_DIAGNOSTICS", "quality-diagnostics"))
        directory.mkdir(parents=True, exist_ok=True)
        for name, node in nodes.items():
            evidence = {}
            commands = {"logs": ["docker", "logs", "--timestamps", node]}
            for command in ["peer", "route", "peer-center"]:
                commands[command] = ["docker", "exec", node, "easytier-cli", "-o", "json", command]
            for name_of_command, args in commands.items():
                try:
                    result = subprocess.run(args, capture_output=True, text=True, timeout=15)
                    evidence[name_of_command] = {"exit_code": result.returncode, "stdout": result.stdout, "stderr": result.stderr}
                except subprocess.TimeoutExpired:
                    evidence[name_of_command] = {"timeout_seconds": 15}
            (directory / (name + ".json")).write_text(json.dumps(evidence, indent=2).replace(secret, "<redacted>"))
    finally:
        for node in nodes.values():
            subprocess.run(["docker", "rm", "-f", node], capture_output=True, timeout=20)
        subprocess.run(["docker", "network", "rm", network], capture_output=True, timeout=20)
