//! Retry pacing: wait longer after each consecutive failure, up to a cap.

use core::time::Duration;

/// Exponential backoff between retries of something that keeps failing.
///
/// The first delay is `min`; each further one doubles, capped at `max`.
/// Deterministic (no jitter): one device talks to one server, so there is
/// no herd to spread out. Call [`Backoff::reset`] once the operation
/// succeeds so the next failure starts from `min` again.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Backoff {
    min: Duration,
    max: Duration,
    next: Duration,
}

impl Backoff {
    /// Delays start at `min` and grow to at most `max`. A `max` below `min`
    /// is raised to `min`, giving a fixed delay. A zero `min` never grows.
    pub fn new(min: Duration, max: Duration) -> Self {
        Self {
            min,
            max: max.max(min),
            next: min,
        }
    }

    /// How long to wait after the failure that just happened.
    pub fn next_delay(&mut self) -> Duration {
        let delay = self.next;
        self.next = delay.saturating_mul(2).min(self.max);
        delay
    }

    /// The operation succeeded: the next failure waits `min` again.
    pub fn reset(&mut self) {
        self.next = self.min;
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use proptest::prelude::*;
    use std::vec::Vec;

    const fn secs(s: u64) -> Duration {
        Duration::from_secs(s)
    }

    fn delays(backoff: &mut Backoff, count: usize) -> Vec<Duration> {
        (0..count).map(|_| backoff.next_delay()).collect()
    }

    #[test]
    fn doubles_from_min_up_to_the_cap() {
        let mut backoff = Backoff::new(secs(2), secs(30));
        assert_eq!(delays(&mut backoff, 7), [2, 4, 8, 16, 30, 30, 30].map(secs));
    }

    #[test]
    fn reset_starts_over_from_min() {
        let mut backoff = Backoff::new(secs(1), secs(60));
        delays(&mut backoff, 4);
        backoff.reset();
        assert_eq!(delays(&mut backoff, 2), [1, 2].map(secs));
    }

    #[test]
    fn a_cap_below_min_gives_a_fixed_delay() {
        let mut backoff = Backoff::new(secs(5), secs(1));
        assert_eq!(delays(&mut backoff, 3), [5, 5, 5].map(secs));
    }

    #[test]
    fn a_zero_min_never_waits() {
        let mut backoff = Backoff::new(Duration::ZERO, secs(60));
        assert_eq!(delays(&mut backoff, 3), [Duration::ZERO; 3]);
    }

    #[test]
    fn huge_bounds_saturate_instead_of_overflowing() {
        let mut backoff = Backoff::new(Duration::MAX, Duration::MAX);
        assert_eq!(delays(&mut backoff, 3), [Duration::MAX; 3]);
    }

    proptest! {
        #[test]
        fn delays_grow_monotonically_within_bounds(
            min_ms in 1u64..100_000,
            max_ms in 0u64..10_000_000,
            steps in 1usize..80,
        ) {
            let min = Duration::from_millis(min_ms);
            let cap = Duration::from_millis(max_ms).max(min);
            let mut backoff = Backoff::new(min, Duration::from_millis(max_ms));
            let seen = delays(&mut backoff, steps);
            prop_assert_eq!(seen[0], min);
            for pair in seen.windows(2) {
                prop_assert!(pair[1] >= pair[0], "never shrinks");
                prop_assert!(pair[1] <= pair[0] * 2, "at most doubles");
                prop_assert!(pair[1] == pair[0] * 2 || pair[1] == cap, "doubles until capped");
            }
            prop_assert!(seen.iter().all(|d| (min..=cap).contains(d)));
            // 2^24 ms exceeds the largest cap, so 25 steps always reach it.
            if steps > 24 {
                prop_assert_eq!(seen[steps - 1], cap);
            }
        }

        #[test]
        fn reset_replays_the_same_schedule(
            min_ms in 0u64..100_000,
            max_ms in 0u64..10_000_000,
            before in 0usize..40,
            steps in 1usize..40,
        ) {
            let fresh = Backoff::new(Duration::from_millis(min_ms), Duration::from_millis(max_ms));
            let mut used = fresh;
            delays(&mut used, before);
            used.reset();
            prop_assert_eq!(used, fresh);
            prop_assert_eq!(delays(&mut used, steps), delays(&mut fresh.clone(), steps));
        }
    }
}
