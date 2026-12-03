use std::{
    collections::VecDeque,
    time::{Duration, Instant},
};

const WINDOW: Duration = Duration::from_secs(30);
const FRESHNESS: Duration = Duration::from_secs(6);
const MAX_SAMPLES: usize = 20;
const MIN_SAMPLES: usize = 5;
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
        let cost = (latency_ms + 2000 * failures as u64 / successes.len() as u64)
            .min(UNKNOWN_COST as u64) as i32;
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
        for i in 20..55 {
            quality.record(start + Duration::from_secs(i), Some(500));
        }
        assert_eq!(quality.cost(start + Duration::from_secs(55)), 1);
        assert_eq!(quality.cost(start + Duration::from_secs(61)), UNKNOWN_COST);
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
        quality.record(start + Duration::from_secs(50), Some(500));
        assert_eq!(quality.cost(start + Duration::from_secs(50)), UNKNOWN_COST);
    }
}
