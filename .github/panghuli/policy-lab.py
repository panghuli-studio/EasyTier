import json
import os
import re
import secrets
import subprocess
import sys
import time

# usage: policy-lab.py IMAGE SCENARIO
#   auto     same topology as relay without a rule: control, a and b must connect directly by themselves
#   relay    a and b carry `peer=relay` for each other: traffic must use hub, no direct link
#   degraded a-b gets 80 ms of delay under quality_first and no rule: control, must move to hub
#   direct   same delay, rule `peer=direct` on a and b: must stay on the direct link
image, scenario = sys.argv[1], sys.argv[2]
assert scenario in ("relay", "auto", "degraded", "direct")
prefix = "et-policy-" + secrets.token_hex(4)
network = prefix + "-net"
nodes = {name: prefix + "-" + name for name in ["a", "b", "hub"]}
toolbox = "gravitl/netclient:v1.8.0@sha256:7fe0cf6ea150f7a850d123d986822dc55826a258d58365091f290a380a344816"
events = []


def run(*args, timeout=30):
    result = subprocess.run(args, text=True, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout


def tool(node, *args):
    return run(
        "docker", "run", "--rm", "--network", "container:" + nodes[node],
        "--cap-add", "NET_ADMIN", "--entrypoint", args[0], toolbox, *args[1:],
    )


def cli(node, *args):
    return json.loads(run("docker", "exec", nodes[node], "easytier-cli", "-o", "json", *args))


def next_hop():
    rows = cli("a", "route")
    row = next((r for r in rows if r["hostname"] == nodes["b"]), None)
    return row["next_hop_hostname_lat_first"] if row else None


def wait_next_hop(target, deadline=90):
    start = time.monotonic()
    while time.monotonic() - start < deadline:
        try:
            hop = next_hop()
        except (RuntimeError, json.JSONDecodeError, subprocess.TimeoutExpired) as error:
            events.append({"elapsed": round(time.monotonic() - start, 1), "not_ready": str(error)})
            time.sleep(1)
            continue
        events.append({"elapsed": round(time.monotonic() - start, 1), "next_hop": hop})
        if hop == target:
            return round(time.monotonic() - start, 1)
        time.sleep(1)
    raise RuntimeError(f"next hop never became {target}; last={events[-1]}")


def hold_next_hop(target, seconds):
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        hop = next_hop()
        events.append({"held": round(time.monotonic() - start, 1), "next_hop": hop})
        assert hop == target, f"next hop moved to {hop}"
        time.sleep(2)


def ping():
    output = tool("a", "ping", "-6", "-c", "4", "-W", "2", "fd12:8123:b00::3")
    assert "4 packets received" in output, output
    match = re.search(r"= [\d.]+/([\d.]+)/", output)
    assert match, output
    return float(match.group(1))


def b_link_cost():
    rows = cli("a", "peer")
    row = next((r for r in rows if r["hostname"] == nodes["b"]), None)
    return row["cost"] if row else None


run("docker", "image", "inspect", image)
run("docker", "pull", toolbox, timeout=300)
result: dict[str, object] = {"scenario": scenario}
try:
    run("docker", "network", "create", "--label", "panghuli.lab=" + prefix, "--internal", "--subnet", "172.29.238.0/24", network)
    secret = secrets.token_hex(24)
    for name, address, overlay in [
        ("hub", "172.29.238.23", "fd12:8123:b00::1/64"),
        ("b", "172.29.238.22", "fd12:8123:b00::3/64"),
        ("a", "172.29.238.21", "fd12:8123:b00::2/64"),
    ]:
        peers = [] if name == "hub" else ["--peers", "udp://172.29.238.23:11010"]
        # An explicit --peers entry is a manual link, which a rule does not remove;
        # the relay scenario must leave any a-b link to automatic connection.
        if name == "a" and scenario not in ("relay", "auto"):
            peers.append("udp://172.29.238.22:11010")
        rule = []
        if name in ("a", "b") and scenario in ("relay", "direct"):
            other = nodes["b" if name == "a" else "a"]
            rule = ["--peer-path-policy", f"{other}={scenario}"]
        run(
            "docker", "run", "-d", "--label", "panghuli.lab=" + prefix, "--name", nodes[name], "--network", network,
            "--ip", address, "--device", "/dev/net/tun", "--cap-add", "NET_ADMIN",
            image, "--network-name", prefix, "--network-secret", secret,
            "--ipv6", overlay, "--hostname", nodes[name], "--dev-name", "et0",
            "--mtu", "1428", "--listeners", "udp://0.0.0.0:11010",
            "--stun-servers", "--stun-servers-v6", "--disable-upnp", "true",
            "--disable-tcp-hole-punching", "true", "--latency-first", "true",
            "--quality-first", "true", *rule, *peers,
        )
    if scenario == "auto":
        result["direct_seconds"] = wait_next_hop("DIRECT")
        result["a_to_b_link_cost"] = b_link_cost()
        assert result["a_to_b_link_cost"] == "p2p", result
        result["ping_ms"] = ping()
    elif scenario == "relay":
        result["converged_seconds"] = wait_next_hop(nodes["hub"])
        hold_next_hop(nodes["hub"], 30)
        result["a_to_b_link_cost"] = b_link_cost()
        assert result["a_to_b_link_cost"] != "p2p", "a direct link to b exists despite the relay rule"
        result["ping_ms"] = ping()
    else:
        result["direct_seconds"] = wait_next_hop("DIRECT")
        for node, destination in [("a", "172.29.238.22"), ("b", "172.29.238.21")]:
            tool(node, "tc", "qdisc", "replace", "dev", "eth0", "root", "handle", "1:", "prio", "bands", "3")
            tool(node, "tc", "qdisc", "replace", "dev", "eth0", "parent", "1:3", "handle", "30:", "netem", "delay", "80ms")
            tool(node, "tc", "filter", "add", "dev", "eth0", "protocol", "ip", "parent", "1:", "prio", "1", "u32", "match", "ip", "dst", destination + "/32", "flowid", "1:3")
        if scenario == "degraded":
            result["moved_to_hub_seconds"] = wait_next_hop(nodes["hub"])
        else:
            hold_next_hop("DIRECT", 60)
            result["held_direct_seconds"] = 60
            result["a_to_b_link_cost"] = b_link_cost()
        result["ping_ms"] = ping()
    result["ok"] = True
    print(json.dumps(result, indent=2))
finally:
    with open(os.environ.get("POLICY_EVENTS", f"policy-events-{scenario}.json"), "w") as output:
        json.dump(events, output, indent=2)
    for node in nodes.values():
        subprocess.run(["docker", "rm", "-f", node], capture_output=True, timeout=30)
    subprocess.run(["docker", "network", "rm", network], capture_output=True, timeout=30)
