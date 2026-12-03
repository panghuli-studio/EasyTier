# Opt-in route quality policy

`quality_first = true` enables latency-first forwarding and sampling unless `p2p_only` is set. It is off by default. Foreign networks retain the upstream sampling policy; the parent setting is not inherited by tenants.

The policy measures **matching Ping/Pong round-trip failures**, not an estimate of all data-packet loss. Liveness echoes preserve upstream connection liveness but count as failed quality probes. TCP retransmissions are generally reflected in RTT rather than probe loss.

Each connection keeps at most 20 probes from the last 30 seconds. A usable estimate requires 5 samples and at least one Pong. No update for 6 seconds, or insufficient samples, gives an unknown cost of 30000. RTT samples and the existing latency display remain unchanged.

Cost is `max(1, mean_successful_RTT_ms) + 2000 * failed_probes / successful_probes`, capped at 30000. The 2000 ms budget is the actual existing probe timeout. This explicitly values avoiding failed round trips even when successful RTTs are below one millisecond. It is a routing preference, not a TCP throughput model or a promise that a given relay is optimal.

A new cost must differ by at least `max(10, previous_cost / 5)` and be confirmed by 3 consecutive estimates before publication. Small changes keep the previous cost. This is hysteresis on each edge cost; it is not a hold-down timer for a complete route.

Peer RPC packets also use quality-aware forwarding when this mode is enabled, so cost exchange can leave a degraded direct path. Default-mode RPC routing is unchanged.

Connection selection and direct-edge reporting use the same selected connection and published cost. Existing flow affinity is bypassed only in quality mode, allowing an active flow to leave a degraded transport; this can reorder in-flight packets. Normal mode retains upstream flow affinity and cached selection.

`DirectConnectedPeerInfo` has optional route-cost and probe-sequence fields. The peer-center digest includes both. Receiving nodes expire a cost after 6 seconds without a new probe sequence, even if the center keeps returning a stale graph. Legacy nodes can decode the messages, but ignore quality fields. A new node falls back to measured RTT when a legacy field is absent. **Quality-aware selection requires upgrading every participating routing node and the elected center**; wire compatibility alone does not provide that guarantee.

Tests cover a lossy sub-millisecond direct edge, recovery, insufficient and expired samples, small RTT jitter, active-flow connection selection, true RTT preservation, receiver-side expiry, and old/new protobuf messages. Network acceptance and observed limits are recorded by the consuming deployment project; no release is implied by these tests.
