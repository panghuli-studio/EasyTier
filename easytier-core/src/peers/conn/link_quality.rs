use std::{
    collections::VecDeque,
    time::{Duration, Instant},
};

const WINDOW: Duration = Duration::from_secs(90);
const FRESHNESS: Duration = Duration::from_secs(6);
const MAX_SAMPLES: usize = 60;
const MIN_SAMPLES: usize = 5;
// Fortinet SD-WAN declares a member dead after 5 consecutive failed probes.
const DEAD_AFTER_FAILURES: usize = 5;
// One-sided 95% confidence, so a handful of lost probes cannot move the cost.
const WILSON_Z: f64 = 1.64;
pub(crate) const UNKNOWN_COST: i32 = 30_000;

#[derive(Debug)]
pub(crate) struct LinkQuality {
    sequence: u64,
    samples: VecDeque<(Instant, Option<u64>)>,
    published: i32,
    candidate: Option<(i32, usize)>,
}

impl Default for LinkQuality {
    fn default() -> Self {
        Self {
            sequence: 0,
            samples: VecDeque::new(),
            published: UNKNOWN_COST,
            candidate: None,
        }
    }
}

fn loss_lower_bound(failures: usize, total: usize) -> f64 {
    if failures == 0 {
        return 0.0;
    }
    let n = total as f64;
    let p = failures as f64 / n;
    let z2 = WILSON_Z * WILSON_Z;
    let centre = p + z2 / (2.0 * n);
    let margin = WILSON_Z * ((p * (1.0 - p) + z2 / (4.0 * n)) / n).sqrt();
    ((centre - margin) / (1.0 + z2 / n)).max(0.0)
}

fn material_change(old: i32, new: i32) -> bool {
    (old - new).abs() >= 10.max(old / 5)
}

impl LinkQuality {
    pub(crate) fn sequence(&self) -> u64 {
        self.sequence
    }

    pub(crate) fn record(&mut self, now: Instant, rtt_us: Option<u64>) {
        self.sequence = self.sequence.wrapping_add(1);
        self.samples
            .retain(|(at, _)| now.duration_since(*at) <= WINDOW);
        self.samples.push_back((now, rtt_us));
        while self.samples.len() > MAX_SAMPLES {
            self.samples.pop_front();
        }
        let dead = self.samples.len() >= DEAD_AFTER_FAILURES
            && self
                .samples
                .iter()
                .rev()
                .take(DEAD_AFTER_FAILURES)
                .all(|(_, rtt)| rtt.is_none());
        if dead {
            self.published = UNKNOWN_COST;
            self.candidate = None;
            return;
        }
        let successes: Vec<_> = self.samples.iter().filter_map(|(_, rtt)| *rtt).collect();
        if self.samples.len() < MIN_SAMPLES || successes.is_empty() {
            self.published = UNKNOWN_COST;
            self.candidate = None;
            return;
        }
        let latency_ms = (successes.iter().sum::<u64>() / successes.len() as u64 / 1000).max(1);
        let failures = self.samples.len() - successes.len();
        // The existing ping deadline is 2000 ms. Charge its expected retry cost,
        // rather than multiplying a sub-millisecond RTT by the success ratio.
        // Using the lower confidence bound of the loss rate keeps equal, low
        // random loss on every path from flapping the route.
        let loss = loss_lower_bound(failures, self.samples.len());
        let penalty = (2000.0 * loss / (1.0 - loss)) as u64;
        let cost = (latency_ms + penalty).min(UNKNOWN_COST as u64) as i32;
        if !material_change(self.published, cost) {
            self.candidate = None;
            return;
        }
        let confirmations = match self.candidate {
            Some((candidate, count)) if !material_change(candidate, cost) => count + 1,
            _ => 1,
        };
        self.candidate = Some((cost, confirmations));
        if confirmations >= 3 {
            self.published = cost;
            self.candidate = None;
        }
    }

    pub(crate) fn cost(&self, now: Instant) -> i32 {
        if self
            .samples
            .back()
            .is_none_or(|(at, _)| now.duration_since(*at) > FRESHNESS)
        {
            UNKNOWN_COST
        } else {
            self.published
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn lossy_submillisecond_path_loses_to_clean_two_hop_path_and_recovers() {
        let start = Instant::now();
        let mut quality = LinkQuality::default();
        for i in 0..20 {
            quality.record(
                start + Duration::from_secs(i),
                if i % 3 == 0 { None } else { Some(500) },
            );
        }
        assert!(quality.cost(start + Duration::from_secs(20)) > 2 * 50);
        for i in 20..130 {
            quality.record(start + Duration::from_secs(i), Some(500));
        }
        assert!(quality.cost(start + Duration::from_secs(130)) < 10);
        assert_eq!(quality.cost(start + Duration::from_secs(137)), UNKNOWN_COST);
    }
    #[test]
    fn isolated_losses_do_not_penalize_a_path() {
        let start = Instant::now();
        let mut quality = LinkQuality::default();
        for i in 0..200 {
            quality.record(
                start + Duration::from_secs(i),
                if i % 60 == 30 { None } else { Some(50_000) },
            );
            if i >= 6 {
                let cost = quality.cost(start + Duration::from_secs(i));
                // A single lost probe used to add about 105 ms of cost.
                assert!((50..=70).contains(&cost), "at {i}: {cost}");
            }
        }
    }
    #[test]
    fn consecutive_failures_mark_the_link_dead_at_once() {
        let start = Instant::now();
        let mut quality = LinkQuality::default();
        for i in 0..60 {
            quality.record(start + Duration::from_secs(i), Some(50_000));
        }
        assert_eq!(quality.cost(start + Duration::from_secs(60)), 50);
        for i in 60..64 {
            quality.record(start + Duration::from_secs(i), None);
        }
        assert_eq!(quality.cost(start + Duration::from_secs(64)), 50);
        quality.record(start + Duration::from_secs(64), None);
        assert_eq!(quality.cost(start + Duration::from_secs(65)), UNKNOWN_COST);
    }
    #[test]
    fn sustained_loss_is_penalized() {
        let start = Instant::now();
        let mut quality = LinkQuality::default();
        for i in 0..120 {
            quality.record(
                start + Duration::from_secs(i),
                if i % 10 == 0 { None } else { Some(50_000) },
            );
        }
        assert!(quality.cost(start + Duration::from_secs(120)) > 50 + 100);
    }
    #[test]
    fn requires_samples_and_confirmations_and_ignores_small_jitter() {
        let start = Instant::now();
        let mut quality = LinkQuality::default();
        for i in 0..6 {
            quality.record(start + Duration::from_secs(i), Some(40_000));
        }
        assert_eq!(quality.cost(start + Duration::from_secs(6)), UNKNOWN_COST);
        quality.record(start + Duration::from_secs(6), Some(40_000));
        assert_eq!(quality.cost(start + Duration::from_secs(7)), 40);
        for i in 7..100 {
            quality.record(
                start + Duration::from_secs(i),
                Some(if i % 2 == 0 { 43_000 } else { 37_000 }),
            );
            assert_eq!(quality.cost(start + Duration::from_secs(i)), 40);
        }
    }
    #[test]
    fn old_samples_do_not_count_toward_warmup() {
        let start = Instant::now();
        let mut quality = LinkQuality::default();
        for i in 0..10 {
            quality.record(start + Duration::from_secs(i), Some(500));
        }
        quality.record(start + Duration::from_secs(200), Some(500));
        assert_eq!(quality.cost(start + Duration::from_secs(200)), UNKNOWN_COST);
    }
}
