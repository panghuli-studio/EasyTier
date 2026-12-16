# Opt-in route quality policy

`quality_first = true` enables latency-first forwarding and sampling unless `p2p_only` is set. It is off by default. Foreign networks retain the upstream sampling policy; the parent setting is not inherited by tenants.

The policy measures **matching Ping/Pong round-trip failures**, not an estimate of all data-packet loss. In quality mode, an early liveness echo preserves connection liveness while the sampler continues waiting for the matching Pong within the original two-second response deadline. Only an echo without a timely matching Pong counts as a failed quality probe. The echo cannot supply an RTT sample. Default mode still accepts the echo immediately. TCP retransmissions are generally reflected in RTT rather than probe loss.

Each connection keeps at most 60 probes from the last 90 seconds. A usable estimate requires 5 samples and at least one Pong, and the first publication also needs 3 agreeing estimates, so a new link reports a cost after about 7 probes. Five consecutive failed probes mark the link dead at once (unknown cost 30000), as Fortinet SD-WAN does. No update for 6 seconds, or insufficient samples, gives an unknown cost of 30000. RTT samples and the existing latency display remain unchanged.

Cost is `max(1, smoothed_RTT_ms) + 2000 * p / (1 - p)`, capped at 30000, where the smoothed RTT is an exponential average with weight 0.836 on the previous value (RFC 9616), so a path that gets faster can win again within tens of seconds, and `p` is the lower bound of the 95% one-sided Wilson interval of the failure ratio minus a 1% tolerance (Palo Alto's default loss threshold), floored at 0. The bound and the tolerance keep an isolated lost probe from moving the cost; without the tolerance one lost probe in 60 raised a 0.5 ms link from cost 1 to 8, enough to lose to a clean two-hop path costing 2: with the former raw ratio, equal 1% random loss on every path flipped the route about 56 times an hour in simulation. The 2000 ms budget is the actual existing probe timeout. This explicitly values avoiding failed round trips even when successful RTTs are below one millisecond. It is a routing preference, not a TCP throughput model or a promise that a given relay is optimal.

A new cost must differ from the published one by at least `max(1, published_cost / 5)` and 3 consecutive estimates must agree on the direction of the change before it is published. The floor is 1 ms because costs are whole milliseconds: a larger floor left a recovered link published at 5 while its two-hop alternative cost 2. Small changes keep the previous cost. This is hysteresis on each edge cost.

Route selection adds hysteresis per destination: the previous first hop is kept unless its path is dead (cost at least 30000 or no longer connected) or the new path is more than 10% cheaper and the last switch to that destination was at least 15 seconds ago. The previous hop is held only if its own best distance to the destination is strictly smaller than this node's (the feasibility condition of EIGRP); otherwise two neighbours that hold each other could bounce packets for the whole hold time. Destinations with a path rule skip the hysteresis, so a rule always wins. Both numbers are the ones Fortinet SD-WAN (link-cost-threshold) and ZeroTier bonding (optimize threshold and interval) use. Only the cost-based table is affected, and only when `quality_first` is on.

## Per-peer path rules

`peer_path_policy` (`--peer-path-policy`, `ET_PEER_PATH_POLICY`, `peer_path_policy` in TOML) pins the path to chosen peers and leaves every other peer on automatic selection. It is a comma separated list keyed by hostname, case-insensitive:

- `host=direct`: reach `host` only over a direct connection. Without one the peer is unreachable; traffic never goes through a relay.
- `host=relay`: never use a direct connection to `host`; any relay may carry the traffic.
- `host=relay@hostA|hostB`: as `relay`, but the first hop must be one of the listed hostnames.

Example: `--peer-path-policy "nuc=direct,hk-box=relay@relay-hk|relay-tw"`.

A rule applies to every peer that carries the hostname, so a restarted relay whose old record still lingers stays covered. A rule is local: it decides this node's route to `host` and this node's attempts to connect to it. Write it on both ends to pin both directions. A `relay` rule also stops direct-connection and UDP/TCP hole-punch attempts to that peer. The rule needs the cost-based route table, so it takes effect only with `latency_first` or `quality_first` and without `p2p_only`; otherwise the node logs a warning and ignores the rule everywhere, including connection attempts. A rule that cannot be satisfied (no direct link for `direct`, no listed relay reachable for `relay@...`) leaves the peer unreachable in the cost-based table instead of falling back. Entries that do not parse (including a value that is not exactly `direct`, `relay` or `relay@...`, which is case-sensitive) are logged as errors and skipped, and that peer stays on automatic selection.

Known limits, found by code review and not covered by the lab:

- With `quality_first`, peer RPC also uses the cost table, so a `host=direct` rule with no existing direct link also blocks the RPC that would set one up. Use it only for peers that connect in by themselves or are listed with `--peers`. With `latency_first` alone RPC still uses the least-hop table and may cross a relay.
- A rule only decides this node's first hop. A relay chosen by `relay` or `relay@...` routes by its own table and may send the packet back through this node; packets whose forward count exceeds 2 fall back to the least-hop table, which ignores rules. Pin both ends and keep the relay's own paths to the peer worse than the direct one, or treat the rule as a preference rather than a guarantee.
- Rules are keyed by hostname and cover every peer with that name, so give pinned peers unique hostnames; two different machines sharing a name share the rule.
- An unsatisfiable rule empties the cost table entry, but the send path still falls back to a direct send when a direct connection exists. That only happens for a link you created yourself with `--peers`, which rules never remove.
- Same-datacenter links (cost 1–2 ms) are not protected from flapping: with 1% random loss on every path the simulation switched about 22 times an hour, because the loss penalty is larger than the whole path cost. Paths of tens of milliseconds or more did not flap (0 switches an hour at 1% and 2%).
- Detecting a link that drops 10% of probes takes longer with the tolerance: median 63 s, 95th percentile 178 s in simulation; 30% loss is detected in about 22 s.

Peer RPC packets also use quality-aware forwarding when this mode is enabled, so cost exchange can leave a degraded direct path. Default-mode RPC routing is unchanged.

Connection selection and direct-edge reporting use the same selected connection and published cost. Existing flow affinity is bypassed only in quality mode, allowing an active flow to leave a degraded transport; this can reorder in-flight packets. Normal mode retains upstream flow affinity and cached selection.

`DirectConnectedPeerInfo` has optional route-cost and probe-sequence fields. The peer-center digest includes both. Receiving nodes expire a cost after 6 seconds without a new probe sequence, even if the center keeps returning a stale graph. Legacy nodes can decode the messages, but ignore quality fields. A new node falls back to measured RTT when a legacy field is absent. **Quality-aware selection requires upgrading every participating routing node and the elected center**; wire compatibility alone does not provide that guarantee.

Tests cover a lossy sub-millisecond direct edge, isolated versus sustained loss, a dead link, the route margin, the minimum switch interval, recovery, insufficient and expired samples, small RTT jitter, active-flow connection selection, true RTT preservation, receiver-side expiry, and old/new protobuf messages. Network acceptance and observed limits are recorded by the consuming deployment project; no release is implied by these tests.

## Native UDP interface binding

`udp_bind_device` (`--udp-bind-device`, `ET_UDP_BIND_DEVICE`, or the TOML flag below) binds native UDP STUN and hole-punch sockets to one interface, including wildcard-bound discovery sockets. This keeps mapping discovery and peer punching on the same physical path when the system also has a proxy TUN and peer public addresses change. The default empty string preserves the existing behavior. Hosts without interface binding reject a non-empty value; the current WASI socket-context ABI rejects this native setting rather than silently dropping it.

```toml
[flags]
udp_bind_device = "en0"
```

Choose the physical interface for the host and restart the instance when changing it. This setting is independent of the connector's boolean `bind_device`. An explicit per-socket interface still takes precedence, so a manually configured loopback proxy endpoint remains on loopback. Local-only control sockets, loopback-bound sockets, subnet proxy sockets and SOCKS5 sockets keep their existing binding policy. The override applies to protected `StunProbe`, `HolePunchControl` and `HolePunchCandidate` sockets.

Use numeric UDP STUN servers or DNS that returns their real addresses when a proxy uses fake IPs; interface binding does not translate those fake addresses. `tcp_stun_servers = []` selects UDP-only discovery when TCP discovery would follow a different proxy path. This flag does not bind TCP sockets or prove route quality and application connectivity; those require the deployment's public-network acceptance tests.

## Lab failure evidence

`panghuli-windows.yml` builds only the native Windows x64 candidate. Its manual input must be a full source commit; checkout and the archive's `build-info.json` record the actual commit, tree, lockfile, toolchain, target, features and file hashes. It uses the same MSVC target and mimalloc feature as the existing core build, with the candidate's Rust 1.98.1 toolchain. Like the upstream core package, it bundles the checked-in x64 DLL and SYS files; merely starting either executable requires `Packet.dll`. It also places the DLLs next to the native test executables. An extracted-package smoke check runs both version commands outside the repository with only System32 on PATH, without installing a driver or service. The archive is retained before startup, native UDP and instance-configuration tests, so archive availability alone is not a successful test result or a deployment approval.

The native CI job pulls its pinned public base image with an isolated, empty Docker client configuration. It saves the executable archive, build commit and SHA-256 checksums before running the container scenarios, so a later lab failure does not discard a successful compilation. A binary artifact proves the build only; the native job and aggregate build check still fail when the quality scenarios fail.

`quality-lab.py` records wall-clock timestamps, each awaited next hop and the queue statistics immediately before removing an impairment. Its route deadlines and acceptance checks are unchanged. Container logs trace only the Ping/Pong sampler above warning level, so failed probes can be correlated with queue removal and route-cost changes.

Before deleting the lab containers, it saves their logs, peers, routes and peer-center snapshots under `quality-diagnostics/` (`QUALITY_DIAGNOSTICS` overrides the directory). Each command records its exit code or a bounded capture timeout; diagnostic command failures do not turn a failed route check into a pass. The ephemeral network secret is redacted. CI uploads this directory alongside `quality-events.json` and `quality-results.json`, including when the lab fails. Container cleanup still runs if writing evidence fails.
