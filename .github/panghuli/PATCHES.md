# Fork patches

Base: upstream `v2.7.1` (`0d9c52b169dc2112687ddefcf571cd01d383193c`, prerelease).

| Patch | Reason | Fork PR | Upstream | Status |
|---|---|---|---|---|
| Keep latency-first measurements and cost distribution fresh | Idle direct alternatives and unchanged peer sets otherwise retain stale costs | [#1](https://github.com/panghuli-studio/EasyTier/pull/1) | No upstream submission; this changes the latency-first sampling policy | Fork only |
| Focused native CI and a three-node IPv6 route-quality regression | Verify actual relay forwarding and recovery on Linux amd64 and arm64 | [#1](https://github.com/panghuli-studio/EasyTier/pull/1) | Not applicable | Fork only |

Foreign networks keep the upstream default sampling schedule; the parent network does not opt tenants into this policy. `p2p_only` disables latency-first sampling as it disables latency-first forwarding.

Only effective latency-first mode uses one-second pings, cost reports, and cost polling. The existing 15-sample latency window, default-mode intervals, and connection liveness thresholds are retained. The extra control traffic scales with direct connections and the central peer-map size; this policy is intended for small networks and is not a scalability result.

The fork does not add IPv6 support to the embedded WireGuard portal. No release or image publication is configured during this validation phase.

Reproduce the network check after building both binaries:

```sh
mkdir -p target/quality-image
cp target/debug/easytier-core target/debug/easytier-cli target/quality-image/
docker build -f .github/panghuli/Dockerfile.lab -t easytier-quality:local target/quality-image
python3 .github/panghuli/quality-lab.py easytier-quality:local
```
