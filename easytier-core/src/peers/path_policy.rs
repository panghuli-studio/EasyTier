use std::collections::HashMap;

/// Per-peer path rule keyed by the peer's hostname.
#[derive(Clone, Debug, PartialEq, Eq)]
pub enum PathMode {
    /// Reach the peer only over a direct connection. No direct connection, no route.
    Direct,
    /// Never use a direct connection to the peer. `via` limits the relay's hostname;
    /// empty means any relay.
    Relay { via: Vec<String> },
}

/// Parsed `peer_path_policy`, e.g. `nuc=direct,hk-box=relay@relay-hk|relay-tw,mba=relay`.
/// Peers without an entry keep automatic selection.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct PathPolicy {
    modes: HashMap<String, PathMode>,
}

impl PathPolicy {
    /// The rules that take effect for `flags`. They need the cost-based route
    /// table, which exists only when `latency_first` or `quality_first` is on and
    /// `p2p_only` is off (the same condition as the effective `latency_first` in
    /// `PeerContext`). Elsewhere a rule would still stop direct connections while
    /// leaving the route table to ignore it, so the policy is empty there.
    pub fn for_flags(flags: &crate::proto::common::Flags) -> (Self, Vec<String>) {
        let (policy, invalid) = Self::parse(&flags.peer_path_policy);
        if (flags.latency_first || flags.quality_first) && !flags.p2p_only {
            (policy, invalid)
        } else {
            (Self::default(), invalid)
        }
    }

    /// Invalid entries are skipped and returned, so the caller can report them.
    pub fn parse(spec: &str) -> (Self, Vec<String>) {
        let mut modes = HashMap::new();
        let mut invalid = Vec::new();
        for entry in spec.split(',').map(str::trim).filter(|e| !e.is_empty()) {
            let Some((host, rule)) = entry.split_once('=') else {
                invalid.push(entry.to_owned());
                continue;
            };
            let host = host.trim().to_ascii_lowercase();
            let mode = match rule.trim() {
                "direct" => PathMode::Direct,
                "relay" => PathMode::Relay { via: Vec::new() },
                rule => match rule.strip_prefix("relay@") {
                    Some(via) => {
                        let via: Vec<String> = via
                            .split('|')
                            .map(|h| h.trim().to_ascii_lowercase())
                            .filter(|h| !h.is_empty())
                            .collect();
                        if via.is_empty() {
                            invalid.push(entry.to_owned());
                            continue;
                        }
                        PathMode::Relay { via }
                    }
                    None => {
                        invalid.push(entry.to_owned());
                        continue;
                    }
                },
            };
            if host.is_empty() {
                invalid.push(entry.to_owned());
                continue;
            }
            modes.insert(host, mode);
        }
        (Self { modes }, invalid)
    }

    pub fn is_empty(&self) -> bool {
        self.modes.is_empty()
    }

    pub fn mode(&self, hostname: &str) -> Option<&PathMode> {
        self.modes.get(&hostname.to_ascii_lowercase())
    }

    pub fn forbids_direct(&self, hostname: &str) -> bool {
        matches!(self.mode(hostname), Some(PathMode::Relay { .. }))
    }

    pub fn iter(&self) -> impl Iterator<Item = (&String, &PathMode)> {
        self.modes.iter()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rules_only_take_effect_with_the_cost_based_route_table() {
        let flags = |latency_first, quality_first, p2p_only| crate::proto::common::Flags {
            peer_path_policy: "c=relay".to_owned(),
            latency_first,
            quality_first,
            p2p_only,
            ..Default::default()
        };
        for (flags, active) in [
            (flags(false, false, false), false),
            (flags(true, false, false), true),
            (flags(false, true, false), true),
            (flags(true, true, true), false),
        ] {
            assert_eq!(!PathPolicy::for_flags(&flags).0.is_empty(), active);
        }
    }

    #[test]
    fn parses_modes_case_insensitively() {
        let (policy, invalid) =
            PathPolicy::parse("Nuc=direct, hk=relay@Relay-A|relay-b ,mba=relay");
        assert!(invalid.is_empty());
        assert_eq!(policy.mode("nuc"), Some(&PathMode::Direct));
        assert_eq!(
            policy.mode("HK"),
            Some(&PathMode::Relay {
                via: vec!["relay-a".into(), "relay-b".into()]
            })
        );
        assert!(policy.forbids_direct("mba"));
        assert!(!policy.forbids_direct("nuc"));
        assert_eq!(policy.mode("other"), None);
    }

    #[test]
    fn reports_invalid_entries_and_keeps_valid_ones() {
        let (policy, invalid) = PathPolicy::parse("a=direct,b,c=fast,d=relay@,=direct");
        assert_eq!(invalid, vec!["b", "c=fast", "d=relay@", "=direct"]);
        assert_eq!(policy.mode("a"), Some(&PathMode::Direct));
        assert!(!policy.is_empty());
        assert!(PathPolicy::parse("").0.is_empty());
    }
}
