# Fork Patch Inventory

Every fork-only patch carried on `dev` relative to `EasyTier/EasyTier`. Review this list during each upstream sync and drop any patch superseded upstream.

| Patch | Summary | PR | Upstream Issue / PR | Status |
|---|---|---|---|---|
| Latency-first probe freshness | Keep candidate path costs fresh during route synchronization and bound center retries | #1 | — | Fork-only |
| Loss-aware routing (`quality_first`) | Opt-in connection and path cost model incorporating packet loss alongside latency | #14 (#2, #3, #4) | — | Fork-only |
| UDP underlay interface binding (`udp_bind_device`) | Bind native UDP STUN discovery and hole-punch sockets to a specific physical interface | #14 (#5, #6) | — | Fork-only |
| macOS IPv6 self-traffic checksums | Complete IPv6 checksums for local self-traffic on macOS TUN | #14 (#10) | — | Fork-only |
| macOS IPv6-only TUN alias fix | Avoid unclaimed IPv4 alias on IPv6-only macOS TUN devices | #14 (#11) | — | Fork-only |
| Fork CI & upstream tracking | `panghuli-ci.yml`, `panghuli-windows.yml`, `panghuli-upstream-watch.yml` | #14 (#8, #9, #12, #13), #15 | N/A | Fork-only |
