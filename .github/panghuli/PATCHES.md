# Fork patches

Base: upstream `v2.7.2` (`2d5d1c9ee8538dbed4e3111f4f19e73a279a7d3c`).

| Patch | Reason | Fork PR | Upstream | Status |
|---|---|---|---|---|
| Keep latency-first measurements and cost distribution fresh | Idle direct alternatives and unchanged peer sets otherwise retain stale costs | [#1](https://github.com/panghuli-studio/EasyTier/pull/1) | No upstream submission; this changes the latency-first sampling policy | Fork only |
| Opt-in loss-aware route and connection costs | Successful low RTT must not conceal failed probes | [#2](https://github.com/panghuli-studio/EasyTier/pull/2) | [#1687](https://github.com/EasyTier/EasyTier/issues/1687) | Fork only; see [QUALITY.md](QUALITY.md) |
| Focused native CI and a three-node IPv6 route-quality regression | Verify actual relay forwarding and recovery on Linux amd64 and arm64 | [#1](https://github.com/panghuli-studio/EasyTier/pull/1) | Not applicable | Fork only |
| Keep relay session rejection reasons independent of backtrace settings | Debug formatting appends a stack trace to the stale-attempt reason when Rust backtraces are enabled | [#18](https://github.com/panghuli-studio/EasyTier/pull/18) | Present in v2.7.2 | Fork only |
| Daily upstream watch workflow (`panghuli-upstream-watch.yml`) | Fast-forward `main` mirror, sync upstream tags, trial-merge against `dev`, and track updates in an `upstream-update` issue | [#15](https://github.com/panghuli-studio/EasyTier/pull/15) | Not applicable | Fork only |

Foreign networks keep the upstream default sampling schedule; the parent network does not opt tenants into this policy. `p2p_only` disables latency-first sampling as it disables latency-first forwarding.

Only effective latency-first mode uses one-second pings, cost reports, and cost polling. The existing 15-sample latency window, default-mode intervals, and connection liveness thresholds are retained. The extra control traffic scales with direct connections and the central peer-map size; this policy is intended for small networks and is not a scalability result.

The fork does not add IPv6 support to the embedded WireGuard portal. No release or image publication is configured during this validation phase.

Reproduce the network check after building both binaries:

```sh
mkdir -p target/quality-image
cp target/release/easytier-core target/release/easytier-cli target/quality-image/
docker build -f .github/panghuli/Dockerfile.lab -t easytier-quality:local target/quality-image
python3 .github/panghuli/quality-lab.py easytier-quality:local
```

## Measured control-traffic overhead

On Linux arm64 (Docker Desktop Linux 7.0.14), compare upstream v2.7.1 optimized image `sha256:24248ca25f55f97fde509af450124b31decd44421403518350c6f4109fb139ef` with optimized fork commit `76469a0`. Both groups have three fully connected UDP nodes, latency-first enabled, no STUN or business traffic. After 35 seconds of warmup, measure each node's `eth0` transmit-byte counter over three consecutive 60-second monotonic-clock windows. CLI inspection is outside the counted windows.

Observed per-node/window ranges: upstream **62.26–85.56 B/s**, fork **755.73–1100.80 B/s**. The elected center had the highest fork traffic. These numbers include all interface traffic; they do not isolate protocol headers or establish scaling behavior. Raw peer IDs, routes, image IDs, byte counters and times are retained in the deployment research package as `round2/pr1-overhead-with-center.json`.

Effective latency-first center calls use a 1000 ms RPC deadline, an outer 1500 ms bound including lock acquisition, and 1/2/4-second capped error backoff. A center change is checked every 250 ms during both a call and backoff. These are scheduling bounds in the local task, not an end-to-end convergence SLA. Default-mode and foreign-network schedules are unchanged.

With quality-first enabled on optimized functional commit `1b133ac`, the same three-node/window method measured **771.69–1278.36 B/s** versus **68.24–138.12 B/s** for upstream latency-first. These include the first measured window and periodic control traffic; raw counts and timestamps are in `round2/final-quality-overhead.json`. Quality sequence publication increases map-digest churn even when RTT is stable. This remains a small-network measurement, not a bandwidth or CPU scaling estimate.
