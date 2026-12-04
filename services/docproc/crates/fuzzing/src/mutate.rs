//! A small deterministic mutator for the stable smoke runs of the fuzz bodies. It is not a
//! coverage-guided fuzzer (that is `cargo fuzz`, nightly); it only makes sure the bodies
//! survive the classic damage on every test run: bit flips, truncation, deletion,
//! duplication, and splices of tokens the parsers care about.

/// xorshift64*: reproducible from its seed, no dependency.
#[derive(Clone, Debug)]
pub struct Rng(u64);

impl Rng {
    /// A generator from `seed` (zero is replaced, xorshift needs a non-zero state).
    pub fn new(seed: u64) -> Rng {
        Rng(seed.max(1))
    }

    /// The next value.
    pub fn next_u64(&mut self) -> u64 {
        let mut x = self.0;
        x ^= x >> 12;
        x ^= x << 25;
        x ^= x >> 27;
        self.0 = x;
        x.wrapping_mul(0x2545_f491_4f6c_dd1d)
    }

    /// A value below `bound` (zero when `bound` is zero).
    pub fn below(&mut self, bound: usize) -> usize {
        if bound == 0 {
            return 0;
        }
        usize::try_from(self.next_u64() % bound as u64).unwrap_or(0)
    }
}

/// Tokens spliced into inputs: PDF syntax, JSON syntax, and text the normalizer, the DLP
/// patterns, and the chunkers treat specially.
pub const TOKENS: [&[u8]; 20] = [
    b"%PDF-1.7\n",
    b" obj\n",
    b"endobj\n",
    b"stream\n",
    b"/Length 99999999",
    b" 0 R",
    b"/XObject",
    b"{\"",
    b"\":",
    b"]}",
    b"\\u0000",
    b"\\ud800",
    b"18446744073709551616",
    b"-1",
    b"\n\n# ",
    b"123-45-6789",
    b"DE89370400440532013000",
    b"\xe2\x80\xa8",
    b"\xf0\x9f\x98\x80",
    b"\xcc\x81",
];

/// One mutation of `input`.
pub fn mutate(input: &[u8], rng: &mut Rng) -> Vec<u8> {
    let mut out = input.to_vec();
    let rounds = 1 + rng.below(4);
    for _ in 0..rounds {
        let len = out.len();
        match rng.below(6) {
            0 if len > 0 => {
                let at = rng.below(len);
                out[at] ^= 1 << rng.below(8);
            }
            1 => out.truncate(rng.below(len + 1)),
            2 if len > 0 => {
                let start = rng.below(len);
                let end = (start + 1 + rng.below(16)).min(len);
                out.drain(start..end);
            }
            3 if len > 0 => {
                let start = rng.below(len);
                let end = (start + 1 + rng.below(64)).min(len);
                let copy = out[start..end].to_vec();
                let at = rng.below(out.len() + 1);
                out.splice(at..at, copy);
            }
            4 => {
                let token = TOKENS[rng.below(TOKENS.len())];
                let at = rng.below(len + 1);
                out.splice(at..at, token.iter().copied());
            }
            _ => {
                let at = rng.below(len + 1);
                let byte = u8::try_from(rng.below(256)).unwrap_or(0);
                out.insert(at, byte);
            }
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_generator_is_reproducible_and_bounded() {
        let mut a = Rng::new(7);
        let mut b = Rng::new(7);
        for _ in 0..100 {
            assert_eq!(a.next_u64(), b.next_u64());
            assert!(a.below(10) < 10);
            b.below(10);
        }
        assert_eq!(Rng::new(0).next_u64(), Rng::new(1).next_u64());
        assert_eq!(a.below(0), 0);
    }

    #[test]
    fn mutations_change_inputs_including_empty_ones() {
        let mut rng = Rng::new(42);
        let mut changed = 0;
        for _ in 0..200 {
            if mutate(b"{\"version\":1}", &mut rng) != b"{\"version\":1}" {
                changed += 1;
            }
            // An empty input can only grow or stay empty; it must never panic.
            let _ = mutate(b"", &mut rng);
        }
        assert!(changed > 150);
    }
}
