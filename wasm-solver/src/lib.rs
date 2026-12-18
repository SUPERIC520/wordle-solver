//! Ultra-fast exact Wordle solver compiled to WebAssembly (+simd128, +bulk-memory).
//!
//! Supports TWO exact global optimization objectives:
//! - Objective 0 (L1 / Mean):          minimize sum_{w in S} d(w)
//! - Objective 1 (L2 / Least Squares): minimize sum_{w in S} d(w)^2  (= n * (mean^2 + std^2))
//!
//! Also supports on-demand exact evaluation of ANY individual guess index (`eval_guess_id`)
//! so alphabetical browsing across all ~12,930 valid guesses computes exact stats lazily per page.

use std::cell::UnsafeCell;
use std::collections::HashMap;
use std::hash::{BuildHasherDefault, Hasher};
use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};

const SOLVED: u8 = 242; // all-green pattern code
const INF: u32 = u32::MAX / 2;
const MAX_HIST: usize = 16;
const MAX_DEPTH: usize = 16;
const EXACT_BIT: u32 = 1 << 31;
/// Set on exact entries whose best word is the CANONICAL tie-break winner:
/// among all equally-optimal guesses, the most common word (lowest index in the
/// frequency-sorted dictionary), then alphabetical. Entries without it keep valid values
/// but their best word is re-derived canonically on demand.
const CANON_BIT: u32 = 1 << 30;
const WORD_MASK: u32 = (1 << 25) - 1;
// Private WASM instances duplicate both memo levels for every worker.
const LOCAL_LIMIT: usize = 65_536;
const SHARD_LIMIT: usize = if cfg!(all(target_arch = "wasm32", not(target_feature = "atomics"))) {
    2048
} else {
    8192
};
const NUM_SHARDS: usize = 256;
const SHARD_MASK: usize = NUM_SHARDS - 1;
const MIN_PERSIST_LB_K: usize = 6;

const OBJ_L1: u32 = 0;

#[inline]
fn pattern_fast(g: &[u8; 5], t: &[u8; 5]) -> u8 {
    let mut p0 = 0u8;
    let mut p1 = 0u8;
    let mut p2 = 0u8;
    let mut p3 = 0u8;
    let mut p4 = 0u8;
    let mut t0 = t[0];
    let mut t1 = t[1];
    let mut t2 = t[2];
    let mut t3 = t[3];
    let mut t4 = t[4];
    let mut g0 = g[0];
    let mut g1 = g[1];
    let mut g2 = g[2];
    let mut g3 = g[3];
    let mut g4 = g[4];

    if g0 == t0 { p0 = 2; t0 = 0; g0 = 1; }
    if g1 == t1 { p1 = 2; t1 = 0; g1 = 1; }
    if g2 == t2 { p2 = 2; t2 = 0; g2 = 1; }
    if g3 == t3 { p3 = 2; t3 = 0; g3 = 1; }
    if g4 == t4 { p4 = 2; t4 = 0; g4 = 1; }

    if g0 != 1 {
        if g0 == t1 { p0 = 1; t1 = 0; }
        else if g0 == t2 { p0 = 1; t2 = 0; }
        else if g0 == t3 { p0 = 1; t3 = 0; }
        else if g0 == t4 { p0 = 1; t4 = 0; }
    }
    if g1 != 1 {
        if g1 == t0 { p1 = 1; t0 = 0; }
        else if g1 == t2 { p1 = 1; t2 = 0; }
        else if g1 == t3 { p1 = 1; t3 = 0; }
        else if g1 == t4 { p1 = 1; t4 = 0; }
    }
    if g2 != 1 {
        if g2 == t0 { p2 = 1; t0 = 0; }
        else if g2 == t1 { p2 = 1; t1 = 0; }
        else if g2 == t3 { p2 = 1; t3 = 0; }
        else if g2 == t4 { p2 = 1; t4 = 0; }
    }
    if g3 != 1 {
        if g3 == t0 { p3 = 1; t0 = 0; }
        else if g3 == t1 { p3 = 1; t1 = 0; }
        else if g3 == t2 { p3 = 1; t2 = 0; }
        else if g3 == t4 { p3 = 1; }
    }
    if g4 != 1 {
        if g4 == t0 { p4 = 1; }
        else if g4 == t1 { p4 = 1; }
        else if g4 == t2 { p4 = 1; }
        else if g4 == t3 { p4 = 1; }
    }
    p0 + p1 * 3 + p2 * 9 + p3 * 27 + p4 * 81
}

/// Compute 16 target patterns simultaneously for one guess `gw` against 16 SoA targets!
#[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
#[inline]
unsafe fn pattern_x16_simd(
    gw: &[u8; 5],
    tc0: *const u8,
    tc1: *const u8,
    tc2: *const u8,
    tc3: *const u8,
    tc4: *const u8,
    out_ptr: *mut u8,
) {
    use core::arch::wasm32::*;
    let vg0 = u8x16_splat(gw[0]);
    let vg1 = u8x16_splat(gw[1]);
    let vg2 = u8x16_splat(gw[2]);
    let vg3 = u8x16_splat(gw[3]);
    let vg4 = u8x16_splat(gw[4]);

    let mut vt0 = v128_load(tc0 as *const v128);
    let mut vt1 = v128_load(tc1 as *const v128);
    let mut vt2 = v128_load(tc2 as *const v128);
    let mut vt3 = v128_load(tc3 as *const v128);
    let mut vt4 = v128_load(tc4 as *const v128);

    let m0 = u8x16_eq(vg0, vt0);
    let m1 = u8x16_eq(vg1, vt1);
    let m2 = u8x16_eq(vg2, vt2);
    let m3 = u8x16_eq(vg3, vt3);
    let m4 = u8x16_eq(vg4, vt4);

    vt0 = v128_andnot(vt0, m0);
    vt1 = v128_andnot(vt1, m1);
    vt2 = v128_andnot(vt2, m2);
    vt3 = v128_andnot(vt3, m3);
    vt4 = v128_andnot(vt4, m4);

    let mut pat = v128_and(m0, u8x16_splat(2));
    pat = u8x16_add(pat, v128_and(m1, u8x16_splat(6)));
    pat = u8x16_add(pat, v128_and(m2, u8x16_splat(18)));
    pat = u8x16_add(pat, v128_and(m3, u8x16_splat(54)));
    pat = u8x16_add(pat, v128_and(m4, u8x16_splat(162)));

    // Yellow i = 0 (weight 1)
    let all_ones = u8x16_splat(0xFF);
    let mut rem = v128_andnot(all_ones, m0);
    let mut hit = v128_and(rem, u8x16_eq(vg0, vt1));
    vt1 = v128_andnot(vt1, hit);
    let mut y = hit;
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg0, vt2));
    vt2 = v128_andnot(vt2, hit);
    y = v128_or(y, hit);
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg0, vt3));
    vt3 = v128_andnot(vt3, hit);
    y = v128_or(y, hit);
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg0, vt4));
    vt4 = v128_andnot(vt4, hit);
    y = v128_or(y, hit);
    pat = u8x16_add(pat, v128_and(y, u8x16_splat(1)));

    // Yellow i = 1 (weight 3)
    rem = v128_andnot(all_ones, m1);
    hit = v128_and(rem, u8x16_eq(vg1, vt0));
    vt0 = v128_andnot(vt0, hit);
    y = hit;
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg1, vt2));
    vt2 = v128_andnot(vt2, hit);
    y = v128_or(y, hit);
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg1, vt3));
    vt3 = v128_andnot(vt3, hit);
    y = v128_or(y, hit);
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg1, vt4));
    vt4 = v128_andnot(vt4, hit);
    y = v128_or(y, hit);
    pat = u8x16_add(pat, v128_and(y, u8x16_splat(3)));

    // Yellow i = 2 (weight 9)
    rem = v128_andnot(all_ones, m2);
    hit = v128_and(rem, u8x16_eq(vg2, vt0));
    vt0 = v128_andnot(vt0, hit);
    y = hit;
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg2, vt1));
    vt1 = v128_andnot(vt1, hit);
    y = v128_or(y, hit);
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg2, vt3));
    vt3 = v128_andnot(vt3, hit);
    y = v128_or(y, hit);
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg2, vt4));
    vt4 = v128_andnot(vt4, hit);
    y = v128_or(y, hit);
    pat = u8x16_add(pat, v128_and(y, u8x16_splat(9)));

    // Yellow i = 3 (weight 27)
    rem = v128_andnot(all_ones, m3);
    hit = v128_and(rem, u8x16_eq(vg3, vt0));
    vt0 = v128_andnot(vt0, hit);
    y = hit;
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg3, vt1));
    vt1 = v128_andnot(vt1, hit);
    y = v128_or(y, hit);
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg3, vt2));
    vt2 = v128_andnot(vt2, hit);
    y = v128_or(y, hit);
    rem = v128_andnot(rem, hit);
    hit = v128_and(rem, u8x16_eq(vg3, vt4));
    y = v128_or(y, hit);
    pat = u8x16_add(pat, v128_and(y, u8x16_splat(27)));

    // Yellow i = 4 (weight 81; vt4 cannot match vg4 since m4 already handled vg4 == vt4)
    rem = v128_andnot(all_ones, m4);
    y = v128_or(
        v128_or(u8x16_eq(vg4, vt0), u8x16_eq(vg4, vt1)),
        v128_or(u8x16_eq(vg4, vt2), u8x16_eq(vg4, vt3)),
    );
    y = v128_and(rem, y);
    pat = u8x16_add(pat, v128_and(y, u8x16_splat(81)));

    v128_store(out_ptr as *mut v128, pat);
}

#[inline]
fn sq(x: u32) -> u32 {
    x * x
}

/// Exact analytical lower bound for a size-k set at cumulative depth `t` (t prior guesses made).
/// For L1 (`obj == 0`), returns remaining-guess total (depth-independent);
/// For L2 (`obj == 1`), returns sum of squared cumulative guesses (t+1)^2, (t+2)^2, (t+3)^2.
#[inline]
fn lb(k: usize, t: u32, obj: u32) -> u32 {
    if k == 0 {
        return 0;
    }
    if obj == OBJ_L1 {
        (3 * k - 2 - (k - 1).min(242)) as u32
    } else {
        let s1 = (k - 1).min(242) as u32;
        let s2 = k.saturating_sub(243) as u32;
        sq(t + 1) + s1 * sq(t + 2) + s2 * sq(t + 3)
    }
}

#[inline]
fn splitmix64(mut z: u64) -> u64 {
    z = z.wrapping_add(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

#[inline]
fn word_zobrist(w: &[u8]) -> u128 {
    let raw: u64 = (w[0] as u64)
        | ((w[1] as u64) << 8)
        | ((w[2] as u64) << 16)
        | ((w[3] as u64) << 24)
        | ((w[4] as u64) << 32);
    let lo = splitmix64(raw ^ 0x9E37_79B9_7F4A_7C15);
    let hi = splitmix64(raw.wrapping_mul(0xBF58_476D_1CE4_E5B9) ^ 0x94D0_49BB_1331_11EB);
    ((hi as u128) << 64) | (lo as u128)
}

/// Distinct 128-bit domain salt for L2 cache keys at cumulative depth `t`.
#[inline]
fn l2_depth_salt(t: u32) -> u128 {
    let lo = splitmix64((t as u64) ^ 0xA5A5_5A5A_F0F0_0F0F);
    let hi = splitmix64((t as u64).wrapping_mul(0xD6E8_FEB8_6659_FD93) ^ 0x517C_C1B7_2722_0A95);
    ((hi as u128) << 64) | (lo as u128)
}

#[inline]
fn pack_word(w: &[u8]) -> u32 {
    let mut out = 0u32;
    for i in 0..5 {
        out |= ((w[i].wrapping_sub(b'A') as u32) & 0x1F) << (i * 5);
    }
    out
}

#[derive(Clone, Copy, PartialEq, Eq)]
struct Entry {
    value: u32,
    meta: u32, // bit 31 = exact, bits 0..25 = packed best word
}

impl Entry {
    #[inline]
    fn exact(value: u32, packed_word: u32) -> Self {
        Self {
            value,
            meta: EXACT_BIT | CANON_BIT | (packed_word & WORD_MASK),
        }
    }

    #[inline]
    fn is_canonical(self) -> bool {
        (self.meta & (EXACT_BIT | CANON_BIT)) == (EXACT_BIT | CANON_BIT)
    }

    #[inline]
    fn lower_bound(value: u32) -> Self {
        Self { value, meta: 0 }
    }

    #[inline]
    fn is_exact(self) -> bool {
        (self.meta & EXACT_BIT) != 0
    }

    #[inline]
    fn best_packed(self) -> u32 {
        self.meta & WORD_MASK
    }

    #[inline]
    fn merge(self, other: Self) -> Self {
        match (self.is_exact(), other.is_exact()) {
            (true, true) => {
                if !self.is_canonical() && other.is_canonical() {
                    other
                } else {
                    self
                }
            }
            (true, false) => self,
            (false, true) => other,
            (false, false) => {
                if other.value > self.value {
                    other
                } else {
                    self
                }
            }
        }
    }
}

#[derive(Default)]
struct IdHasher128(u64);
impl Hasher for IdHasher128 {
    #[inline]
    fn finish(&self) -> u64 {
        self.0
    }
    fn write(&mut self, bytes: &[u8]) {
        if bytes.len() == 16 {
            let lo = u64::from_ne_bytes(bytes[0..8].try_into().unwrap());
            let hi = u64::from_ne_bytes(bytes[8..16].try_into().unwrap());
            self.0 = lo ^ hi.rotate_left(17);
        } else {
            for &b in bytes {
                self.0 = self.0.wrapping_mul(0x100000001b3) ^ (b as u64);
            }
        }
    }
    #[inline]
    fn write_u128(&mut self, k: u128) {
        self.0 = (k as u64) ^ ((k >> 64) as u64).rotate_left(17);
    }
}

#[derive(Default)]
struct IdHasher32(u64);
impl Hasher for IdHasher32 {
    #[inline]
    fn finish(&self) -> u64 {
        self.0
    }
    fn write(&mut self, _: &[u8]) {
        unreachable!()
    }
    #[inline]
    fn write_u32(&mut self, k: u32) {
        self.0 = (k as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15);
    }
}

type MemoMap = HashMap<u128, Entry, BuildHasherDefault<IdHasher128>>;

struct Shard {
    lock: AtomicBool,
    map: UnsafeCell<MemoMap>,
    delta: UnsafeCell<MemoMap>,
}

unsafe impl Sync for Shard {}

impl Shard {
    fn new() -> Self {
        Self {
            lock: AtomicBool::new(false),
            map: UnsafeCell::new(MemoMap::default()),
            delta: UnsafeCell::new(MemoMap::default()),
        }
    }

    #[inline]
    fn acquire(&self) {
        while self
            .lock
            .compare_exchange_weak(false, true, Ordering::Acquire, Ordering::Relaxed)
            .is_err()
        {
            while self.lock.load(Ordering::Relaxed) {
                core::hint::spin_loop();
            }
        }
    }

    #[inline]
    fn release(&self) {
        self.lock.store(false, Ordering::Release);
    }
}

pub struct SharedCache {
    shards: Box<[Shard]>,
    delta_len: AtomicU32,
    track_deltas: AtomicBool,
    export_buf: UnsafeCell<Vec<u8>>,
}

unsafe impl Sync for SharedCache {}

impl SharedCache {
    fn new() -> Self {
        let mut shards = Vec::with_capacity(NUM_SHARDS);
        for _ in 0..NUM_SHARDS {
            shards.push(Shard::new());
        }
        Self {
            shards: shards.into_boxed_slice(),
            delta_len: AtomicU32::new(0),
            track_deltas: AtomicBool::new(true),
            export_buf: UnsafeCell::new(Vec::new()),
        }
    }

    #[inline]
    fn shard(&self, h: u128) -> &Shard {
        &self.shards[((h >> 64) as usize) & SHARD_MASK]
    }

    #[inline]
    fn get(&self, h: u128) -> Option<Entry> {
        let s = self.shard(h);
        s.acquire();
        let res = unsafe { (*s.map.get()).get(&h).copied() };
        s.release();
        res
    }

    #[inline]
    fn insert(&self, h: u128, entry: Entry, persist_delta: bool) {
        let s = self.shard(h);
        s.acquire();
        unsafe {
            let map = &mut *s.map.get();
            let mut changed = false;
            if map.len() >= SHARD_LIMIT && !map.contains_key(&h) {
                if !persist_delta {
                    s.release();
                    return;
                }
                map.clear();
            }
            match map.get_mut(&h) {
                Some(existing) => {
                    let merged = existing.merge(entry);
                    if merged != *existing {
                        *existing = merged;
                        changed = true;
                    }
                }
                None => {
                    map.insert(h, entry);
                    changed = true;
                }
            }
            if changed && persist_delta && self.track_deltas.load(Ordering::Relaxed) {
                let dmap = &mut *s.delta.get();
                let was_absent = !dmap.contains_key(&h);
                dmap.entry(h)
                    .and_modify(|e| *e = e.merge(entry))
                    .or_insert(entry);
                if was_absent {
                    self.delta_len.fetch_add(1, Ordering::Relaxed);
                }
            }
        }
        s.release();
    }

    fn load_bytes(&self, bytes: &[u8]) -> u32 {
        let count = bytes.len() / 24;
        if count == 0 {
            return 0;
        }
        let mut shard_counts = [0usize; NUM_SHARDS];
        for chunk in bytes.chunks_exact(24) {
            let key = u128::from_le_bytes(chunk[0..16].try_into().unwrap());
            shard_counts[((key >> 64) as usize) & SHARD_MASK] += 1;
        }
        for i in 0..NUM_SHARDS {
            if shard_counts[i] > 0 {
                let s = &self.shards[i];
                s.acquire();
                unsafe {
                    let map = &mut *s.map.get();
                    map.reserve(shard_counts[i].min(SHARD_LIMIT.saturating_sub(map.len())));
                }
                s.release();
            }
        }
        for chunk in bytes.chunks_exact(24) {
            let key = u128::from_le_bytes(chunk[0..16].try_into().unwrap());
            let value = u32::from_le_bytes(chunk[16..20].try_into().unwrap());
            let meta = u32::from_le_bytes(chunk[20..24].try_into().unwrap());
            self.insert(key, Entry { value, meta }, false);
        }
        count as u32
    }

    fn export_all_deltas(&self) -> (*const u8, usize) {
        self.delta_len.store(0, Ordering::Relaxed);
        let mut total = 0usize;
        for s in self.shards.iter() {
            s.acquire();
            total += unsafe { (*s.delta.get()).len() };
            s.release();
        }
        let buf = unsafe { &mut *self.export_buf.get() };
        buf.clear();
        buf.reserve(total * 24);
        for s in self.shards.iter() {
            s.acquire();
            unsafe {
                let d = &mut *s.delta.get();
                for (&k, &v) in d.iter() {
                    buf.extend_from_slice(&k.to_le_bytes());
                    buf.extend_from_slice(&v.value.to_le_bytes());
                    buf.extend_from_slice(&v.meta.to_le_bytes());
                }
                d.clear();
            }
            s.release();
        }
        (buf.as_ptr(), buf.len())
    }
}

pub struct Tables {
    n: usize,
    ng: usize,
    obj: u32,
    prior: u32,
    pat_t: Vec<u8>,
    target_guess: Vec<u32>,
    zob: Vec<u128>,
    guess_packed: Vec<u32>,
    packed_to_guess: HashMap<u32, u16, BuildHasherDefault<IdHasher32>>,
    all: Vec<u16>,
    ranked: Vec<(u32, u16)>,
    guess_to_ranked: Vec<u32>,
    probe_guesses: [u16; 3],
    cache: &'static SharedCache,
    owns_cache: bool,
}

const TILE_GUESSES: usize = 512;

pub struct State {
    t: &'static Tables,
    local_l1: MemoMap,
    tile_masks: Box<[u32; TILE_GUESSES * 8]>,
    group_count: Vec<u16>,
    seen: [u32; 243],
    stamp: u32,
    hits: u32,
    misses: u32,
    out: [u32; 6 + MAX_HIST + 243],
    bucket_depths: [u8; 243],
    ranked_bufs: Vec<Vec<(u32, u16)>>,
    part_words: Vec<Vec<u16>>,
    part_meta: Vec<Vec<(u32, u32, u32, bool)>>,
    tree_buf: Vec<u8>,
    tree_seen: std::collections::HashSet<u128>,
}

impl State {
    fn new(t: &'static Tables) -> State {
        let mut ranked_bufs = Vec::with_capacity(MAX_DEPTH);
        let mut part_words = Vec::with_capacity(MAX_DEPTH);
        let mut part_meta = Vec::with_capacity(MAX_DEPTH);
        for d in 0..MAX_DEPTH {
            ranked_bufs.push(Vec::with_capacity(if d < 4 { t.ng } else { 256 }));
            part_words.push(Vec::with_capacity(if d == 0 { t.n } else { 256 }));
            part_meta.push(Vec::with_capacity(243));
        }
        State {
            t,
            local_l1: MemoMap::default(),
            tile_masks: Box::new([0u32; TILE_GUESSES * 8]),
            group_count: vec![0; t.ng],
            seen: [0; 243],
            stamp: 0,
            hits: 0,
            misses: 0,
            out: [0; 6 + MAX_HIST + 243],
            bucket_depths: [1; 243],
            ranked_bufs,
            part_words,
            part_meta,
            tree_buf: Vec::new(),
            tree_seen: std::collections::HashSet::new(),
        }
    }

    #[inline]
    fn ensure_depth(&mut self, depth: usize) {
        while self.ranked_bufs.len() <= depth {
            self.ranked_bufs.push(Vec::new());
            self.part_words.push(Vec::new());
            self.part_meta.push(Vec::new());
        }
    }

    #[inline]
    fn row(&self, g: usize) -> impl Iterator<Item = &'static u8> + Clone {
        self.t.pat_t.chunks_exact(self.t.ng).map(move |guesses| &guesses[g])
    }

    #[inline]
    fn ans_row(&self, a: u16) -> &'static [u8] {
        let ng = self.t.ng;
        &self.t.pat_t[a as usize * ng..(a as usize + 1) * ng]
    }

    #[inline]
    fn key(&self, set: &[u16], cum_t: u32) -> u128 {
        let base = set.iter().fold(0u128, |k, &a| k ^ self.t.zob[a as usize]);
        if self.t.obj == OBJ_L1 {
            base
        } else {
            base ^ l2_depth_salt(cum_t)
        }
    }

    #[inline]
    fn lookup(&mut self, h: u128) -> Option<Entry> {
        let local = self.local_l1.get(&h).copied();
        if let Some(le) = local {
            if le.is_exact() {
                self.hits = self.hits.saturating_add(1);
                return Some(le);
            }
        }
        let shared = self.t.cache.get(h);
        match (local, shared) {
            (Some(l), Some(s)) => {
                self.hits = self.hits.saturating_add(1);
                let merged = l.merge(s);
                if merged != l && merged.is_exact() {
                    self.local_l1.insert(h, merged);
                }
                Some(merged)
            }
            (Some(l), None) => {
                self.hits = self.hits.saturating_add(1);
                Some(l)
            }
            (None, Some(s)) => {
                self.hits = self.hits.saturating_add(1);
                if s.is_exact() {
                    if self.local_l1.len() < LOCAL_LIMIT {
                        self.local_l1.insert(h, s);
                    }
                }
                Some(s)
            }
            (None, None) => {
                self.misses = self.misses.saturating_add(1);
                None
            }
        }
    }

    #[inline]
    fn store(&mut self, h: u128, entry: Entry, k: usize) {
        if entry.is_exact() {
            if self.local_l1.len() >= LOCAL_LIMIT {
                self.local_l1.clear();
            }
            self.local_l1.insert(h, entry);
            self.t.cache.insert(h, entry, true);
        } else {
            let prev_local = self.local_l1.get(&h).copied();
            if let Some(pl) = prev_local {
                if pl.is_exact() || pl.value >= entry.value {
                    return;
                }
            }
            if self.local_l1.len() < LOCAL_LIMIT {
                self.local_l1.insert(h, entry);
            }
            self.t.cache.insert(h, entry, k >= MIN_PERSIST_LB_K);
        }
    }

    /// Returns the CANONICAL perfect member (lowest guess index = most common, then alphabetical)
    /// among all members of `set` that split it into all-distinct patterns.
    fn find_perfect_member(&mut self, set: &[u16]) -> Option<u16> {
        let mut best: Option<u16> = None;
        for &cand in set {
            let g = self.t.target_guess[cand as usize] as usize;
            if let Some(b) = best {
                if g as u16 >= b {
                    continue;
                }
            }
            if self.stamp == u32::MAX {
                self.seen = [0; 243];
                self.stamp = 0;
            }
            self.stamp += 1;
            let s = self.stamp;
            let mut ok = true;
            for &a in set {
                let p = self.ans_row(a)[g] as usize;
                if self.seen[p] == s {
                    ok = false;
                    break;
                }
                self.seen[p] = s;
            }
            if ok {
                best = Some(g as u16);
            }
        }
        best
    }

    /// Fast early-exit search for ANY guess producing 3 distinct patterns on `[a0, a1, a2]`.
    fn find_k3_splitter(&self, a0: u16, a1: u16, a2: u16) -> Option<u16> {
        let ng = self.t.ng;
        let (r0, r1, r2) = (self.ans_row(a0), self.ans_row(a1), self.ans_row(a2));
        #[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
        {
            use core::arch::wasm32::*;
            let (p0, p1, p2) = (r0.as_ptr(), r1.as_ptr(), r2.as_ptr());
            let mut g = 0usize;
            let simd_end = ng & !15;
            unsafe {
                while g < simd_end {
                    let v0 = v128_load(p0.add(g) as *const v128);
                    let v1 = v128_load(p1.add(g) as *const v128);
                    let v2 = v128_load(p2.add(g) as *const v128);
                    let dup = v128_or(v128_or(u8x16_eq(v0, v1), u8x16_eq(v0, v2)), u8x16_eq(v1, v2));
                    let mask = u8x16_bitmask(dup) as u32;
                    if mask != 0xFFFF {
                        let lane = (!mask).trailing_zeros() as usize;
                        return Some((g + lane) as u16);
                    }
                    g += 16;
                }
            }
            for i in g..ng {
                if r0[i] != r1[i] && r0[i] != r2[i] && r1[i] != r2[i] {
                    return Some(i as u16);
                }
            }
            None
        }
        #[cfg(not(all(target_arch = "wasm32", target_feature = "simd128")))]
        {
            for i in 0..ng {
                if r0[i] != r1[i] && r0[i] != r2[i] && r1[i] != r2[i] {
                    return Some(i as u16);
                }
            }
            None
        }
    }

    /// Fast early-exit search for ANY guess producing 4 distinct patterns on `[a0, a1, a2, a3]`.
    fn find_k4_splitter(&self, a0: u16, a1: u16, a2: u16, a3: u16) -> Option<u16> {
        let ng = self.t.ng;
        let (r0, r1, r2, r3) = (self.ans_row(a0), self.ans_row(a1), self.ans_row(a2), self.ans_row(a3));
        #[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
        {
            use core::arch::wasm32::*;
            let (p0, p1, p2, p3) = (r0.as_ptr(), r1.as_ptr(), r2.as_ptr(), r3.as_ptr());
            let mut g = 0usize;
            let simd_end = ng & !15;
            unsafe {
                while g < simd_end {
                    let v0 = v128_load(p0.add(g) as *const v128);
                    let v1 = v128_load(p1.add(g) as *const v128);
                    let v2 = v128_load(p2.add(g) as *const v128);
                    let v3 = v128_load(p3.add(g) as *const v128);
                    let d1 = u8x16_eq(v1, v0);
                    let d2 = v128_or(u8x16_eq(v2, v0), u8x16_eq(v2, v1));
                    let d3 = v128_or(v128_or(u8x16_eq(v3, v0), u8x16_eq(v3, v1)), u8x16_eq(v3, v2));
                    let dup = v128_or(v128_or(d1, d2), d3);
                    let mask = u8x16_bitmask(dup) as u32;
                    if mask != 0xFFFF {
                        let lane = (!mask).trailing_zeros() as usize;
                        return Some((g + lane) as u16);
                    }
                    g += 16;
                }
            }
            for i in g..ng {
                let (x0, x1, x2, x3) = (r0[i], r1[i], r2[i], r3[i]);
                if x1 != x0 && x2 != x0 && x2 != x1 && x3 != x0 && x3 != x1 && x3 != x2 {
                    return Some(i as u16);
                }
            }
            None
        }
        #[cfg(not(all(target_arch = "wasm32", target_feature = "simd128")))]
        {
            for i in 0..ng {
                let (x0, x1, x2, x3) = (r0[i], r1[i], r2[i], r3[i]);
                if x1 != x0 && x2 != x0 && x2 != x1 && x3 != x0 && x3 != x1 && x3 != x2 {
                    return Some(i as u16);
                }
            }
            None
        }
    }

    /// Closed-form exact cost + CANONICAL best guess (most common, then alphabetical) for ANY 3-element subset.
    #[inline]
    fn exact_k3(&self, a0: u16, a1: u16, a2: u16, cum_t: u32, want_best_g: bool) -> (u32, u16) {
        let g0 = self.t.target_guess[a0 as usize] as usize;
        let g1 = self.t.target_guess[a1 as usize] as usize;
        let g2 = self.t.target_guess[a2 as usize] as usize;
        let t0 = self.ans_row(a1)[g0] != self.ans_row(a2)[g0];
        let t1 = self.ans_row(a0)[g1] != self.ans_row(a2)[g1];
        let t2 = self.ans_row(a0)[g2] != self.ans_row(a1)[g2];
        if t0 || t1 || t2 {
            let v = if self.t.obj == OBJ_L1 { 5 } else { sq(cum_t + 1) + 2 * sq(cum_t + 2) };
            let mut best = u16::MAX;
            if t0 { best = best.min(g0 as u16); }
            if t1 { best = best.min(g1 as u16); }
            if t2 { best = best.min(g2 as u16); }
            return (v, best);
        }
        let min_mem = (g0.min(g1).min(g2)) as u16;
        if self.t.obj == OBJ_L1 && !want_best_g {
            return (6, min_mem);
        }
        let splitter = self.find_k3_splitter(a0, a1, a2);
        if self.t.obj == OBJ_L1 {
            // Every member costs 6 here, and so does every 3-way splitter: canonical = lowest index.
            (6, splitter.map_or(min_mem, |s| s.min(min_mem)))
        } else if let Some(gs) = splitter {
            (3 * sq(cum_t + 2), gs)
        } else {
            (sq(cum_t + 1) + sq(cum_t + 2) + sq(cum_t + 3), min_mem)
        }
    }

    /// Exact cost of guessing `g` on a tiny set (k <= 4) at cumulative depth `cum_t`.
    /// Returns `None` for non-splitting guesses (never optimal).
    fn guess_value_small(&mut self, set: &[u16], g: usize, cum_t: u32) -> Option<u32> {
        let k = set.len();
        let obj = self.t.obj;
        let next_t = cum_t + 1;
        let mut pats = [0u8; 4];
        for (i, &a) in set.iter().enumerate() {
            pats[i] = self.t.pat_t[a as usize * self.t.ng + g];
        }
        let mut used = [false; 4];
        let mut total = 0u32;
        for i in 0..k {
            if used[i] {
                continue;
            }
            let mut grp = [0u16; 4];
            let mut c = 0usize;
            for j in i..k {
                if !used[j] && pats[j] == pats[i] {
                    used[j] = true;
                    grp[c] = set[j];
                    c += 1;
                }
            }
            if pats[i] == SOLVED {
                total += if obj == OBJ_L1 { 1 } else { sq(cum_t + 1) };
                continue;
            }
            if c == k {
                return None;
            }
            let sub = match c {
                1 | 2 => lb(c, next_t, obj),
                3 => self.exact_k3(grp[0], grp[1], grp[2], next_t, false).0,
                _ => unreachable!(),
            };
            total += if obj == OBJ_L1 { sub + c as u32 } else { sub };
        }
        Some(total)
    }

    /// Canonical best guess for a tiny set (k <= 4) with known optimal value: lowest index achieving it.
    fn canonical_scan_small(&mut self, set: &[u16], cum_t: u32, target: u32) -> u16 {
        for g in 0..self.t.ng {
            if self.guess_value_small(set, g, cum_t) == Some(target) {
                return g as u16;
            }
        }
        self.t.target_guess[set[0] as usize] as u16
    }

    /// Closed-form exact cost (+ best guess if `want_best_g`) for `k == 4`.
    /// Always returns `Some` for L1; returns `Some` for ~98% of sets in L2.
    #[inline]
    fn try_exact_k4(
        &mut self,
        a0: u16,
        a1: u16,
        a2: u16,
        a3: u16,
        cum_t: u32,
        want_best_g: bool,
    ) -> Option<(u32, u16)> {
        let arr = [a0, a1, a2, a3];
        let mut perfect_mem: Option<u16> = None;
        let mut best_mem_3way: Option<u16> = None;
        for i in 0..4 {
            let gi = self.t.target_guess[arr[i] as usize] as usize;
            let p1 = self.ans_row(arr[(i + 1) & 3])[gi];
            let p2 = self.ans_row(arr[(i + 2) & 3])[gi];
            let p3 = self.ans_row(arr[(i + 3) & 3])[gi];
            if p1 != p2 && p1 != p3 && p2 != p3 {
                perfect_mem = Some(perfect_mem.map_or(gi as u16, |b| b.min(gi as u16)));
            } else if !(p1 == p2 && p2 == p3) {
                best_mem_3way = Some(best_mem_3way.map_or(gi as u16, |b| b.min(gi as u16)));
            }
        }
        if let Some(pg) = perfect_mem {
            let v = if self.t.obj == OBJ_L1 {
                7
            } else {
                sq(cum_t + 1) + 3 * sq(cum_t + 2)
            };
            return Some((v, pg));
        }
        if let Some(mem_g) = best_mem_3way {
            if self.t.obj == OBJ_L1 {
                if !want_best_g {
                    return Some((8, mem_g));
                }
                // Qualifying members and 4-way splitters all cost 8: canonical = lowest index.
                let gs = self.find_k4_splitter(a0, a1, a2, a3);
                return Some((8, gs.map_or(mem_g, |s| s.min(mem_g))));
            } else {
                return Some(if let Some(gs) = self.find_k4_splitter(a0, a1, a2, a3) {
                    (4 * sq(cum_t + 2), gs)
                } else {
                    (4 * sq(cum_t + 2) + 2, mem_g)
                });
            }
        }
        if self.t.obj == OBJ_L1 {
            if let Some(gs) = self.find_k4_splitter(a0, a1, a2, a3) {
                return Some((8, gs));
            }
            self.group_counts_k4(a0, a1, a2, a3);
            let mut max_m = 0u16;
            for &m in self.group_count.iter() {
                if m > max_m {
                    max_m = m;
                }
            }
            let v = if max_m >= 3 { 9 } else { 10 };
            if !want_best_g {
                return Some((v, self.t.target_guess[a0 as usize] as u16));
            }
            // Rare deep tier: several guess shapes can tie, so scan for the lowest index achieving `v`.
            let g = self.canonical_scan_small(&arr, cum_t, v);
            return Some((v, g));
        }
        None
    }

    /// Computes raw distinct pattern counts `m` per guess (WITHOUT the +1 for g in set).
    fn group_counts_raw(&mut self, set: &[u16]) {
        let k = set.len();
        match k {
            3 => self.group_counts_k3(set[0], set[1], set[2]),
            4 => self.group_counts_k4(set[0], set[1], set[2], set[3]),
            5 => self.group_counts_k5(set[0], set[1], set[2], set[3], set[4]),
            6 => self.group_counts_k6(set[0], set[1], set[2], set[3], set[4], set[5]),
            7 => self.group_counts_small::<7>(set),
            8 => self.group_counts_small::<8>(set),
            9 => self.group_counts_small::<9>(set),
            10 => self.group_counts_small::<10>(set),
            11 => self.group_counts_small::<11>(set),
            12 => self.group_counts_small::<12>(set),
            _ => self.group_counts_tiled(set),
        }
    }

    #[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
    fn group_counts_small<const K: usize>(&mut self, set: &[u16]) {
        use core::arch::wasm32::*;
        let ng = self.t.ng;
        let mut rows = [core::ptr::null::<u8>(); K];
        for i in 0..K {
            rows[i] = self.ans_row(set[i]).as_ptr();
        }
        let out = self.group_count.as_mut_ptr();
        let k_vec = u8x16_splat(K as u8);
        let mut g = 0usize;
        let simd_end = ng & !15;
        unsafe {
            while g < simd_end {
                let mut vals = [k_vec; K];
                for i in 0..K {
                    vals[i] = v128_load(rows[i].add(g) as *const v128);
                }
                let mut d = k_vec;
                for i in 1..K {
                    let mut eq_any = u8x16_eq(vals[i], vals[0]);
                    for j in 1..i {
                        eq_any = v128_or(eq_any, u8x16_eq(vals[i], vals[j]));
                    }
                    d = u8x16_add(d, eq_any);
                }
                v128_store(out.add(g) as *mut v128, u16x8_extend_low_u8x16(d));
                v128_store(out.add(g + 8) as *mut v128, u16x8_extend_high_u8x16(d));
                g += 16;
            }
            while g < ng {
                let mut p = [0u8; K];
                for i in 0..K {
                    p[i] = *rows[i].add(g);
                }
                let mut c = K as u16;
                for i in 1..K {
                    let mut dup = false;
                    for j in 0..i {
                        if p[i] == p[j] {
                            dup = true;
                            break;
                        }
                    }
                    if dup {
                        c -= 1;
                    }
                }
                *out.add(g) = c;
                g += 1;
            }
        }
    }

    #[cfg(all(target_arch = "x86_64", target_feature = "avx2"))]
    fn group_counts_small<const K: usize>(&mut self, set: &[u16]) {
        use core::arch::x86_64::*;
        let ng = self.t.ng;
        let mut rows = [core::ptr::null::<u8>(); K];
        for i in 0..K {
            rows[i] = self.ans_row(set[i]).as_ptr();
        }
        let out = self.group_count.as_mut_ptr();
        let mut g = 0usize;
        let simd_end = ng & !31;
        unsafe {
            let k_vec = _mm256_set1_epi8(K as i8);
            while g < simd_end {
                let mut vals = [k_vec; K];
                for i in 0..K {
                    vals[i] = _mm256_loadu_si256(rows[i].add(g) as *const __m256i);
                }
                let mut d = k_vec;
                for i in 1..K {
                    let mut eq_any = _mm256_cmpeq_epi8(vals[i], vals[0]);
                    for j in 1..i {
                        eq_any = _mm256_or_si256(eq_any, _mm256_cmpeq_epi8(vals[i], vals[j]));
                    }
                    // eq_any lanes are 0xFF (-1) on duplicate, 0 on distinct -> add subtracts 1!
                    d = _mm256_add_epi8(d, eq_any);
                }
                let lo128 = _mm256_castsi256_si128(d);
                let hi128 = _mm256_extracti128_si256::<1>(d);
                _mm256_storeu_si256(out.add(g) as *mut __m256i, _mm256_cvtepu8_epi16(lo128));
                _mm256_storeu_si256(out.add(g + 16) as *mut __m256i, _mm256_cvtepu8_epi16(hi128));
                g += 32;
            }
            while g < ng {
                let mut p = [0u8; K];
                for i in 0..K {
                    p[i] = *rows[i].add(g);
                }
                let mut c = K as u16;
                for i in 1..K {
                    if p[..i].contains(&p[i]) {
                        c -= 1;
                    }
                }
                *out.add(g) = c;
                g += 1;
            }
        }
    }

    #[cfg(all(
        not(all(target_arch = "wasm32", target_feature = "simd128")),
        not(all(target_arch = "x86_64", target_feature = "avx2"))
    ))]
    fn group_counts_small<const K: usize>(&mut self, set: &[u16]) {
        let ng = self.t.ng;
        for g in 0..ng {
            let mut p = [0u8; K];
            for i in 0..K {
                p[i] = self.t.pat_t[set[i] as usize * ng + g];
            }
            let mut c = K as u16;
            for i in 1..K {
                if p[..i].contains(&p[i]) {
                    c -= 1;
                }
            }
            self.group_count[g] = c;
        }
    }

    /// L1-cache-resident tiled bitmask counter (16 KB tile stays 100% in L1 cache!).
    fn group_counts_tiled(&mut self, set: &[u16]) {
        let ng = self.t.ng;
        let pat_t = self.t.pat_t.as_ptr();
        let tm = self.tile_masks.as_mut_ptr();
        let out = self.group_count.as_mut_ptr();
        let mut g_start = 0usize;
        while g_start < ng {
            let tile_len = (ng - g_start).min(TILE_GUESSES);
            unsafe {
                core::ptr::write_bytes(tm, 0, tile_len * 8);
                for &a in set {
                    let row = pat_t.add(a as usize * ng + g_start);
                    for idx in 0..tile_len {
                        let p = *row.add(idx) as usize;
                        *tm.add((idx << 3) | (p >> 5)) |= 1u32 << (p & 31);
                    }
                }
                #[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
                {
                    use core::arch::wasm32::*;
                    for idx in 0..tile_len {
                        let base = tm.add(idx << 3);
                        let v0 = v128_load(base as *const v128);
                        let v1 = v128_load(base.add(4) as *const v128);
                        let s8 = u8x16_add(u8x16_popcnt(v0), u8x16_popcnt(v1));
                        let s16 = u16x8_extadd_pairwise_u8x16(s8);
                        let s32 = u32x4_extadd_pairwise_u16x8(s16);
                        let c = u32x4_extract_lane::<0>(s32)
                            + u32x4_extract_lane::<1>(s32)
                            + u32x4_extract_lane::<2>(s32)
                            + u32x4_extract_lane::<3>(s32);
                        *out.add(g_start + idx) = c as u16;
                    }
                }
                #[cfg(not(all(target_arch = "wasm32", target_feature = "simd128")))]
                {
                    for idx in 0..tile_len {
                        let base = idx << 3;
                        let mut c = 0u32;
                        for w in 0..8 {
                            c += (*tm.add(base + w)).count_ones();
                        }
                        *out.add(g_start + idx) = c as u16;
                    }
                }
            }
            g_start += tile_len;
        }
    }

    #[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
    fn group_counts_k3(&mut self, a0: u16, a1: u16, a2: u16) {
        use core::arch::wasm32::*;
        let ng = self.t.ng;
        let (r0, r1, r2) = (self.ans_row(a0).as_ptr(), self.ans_row(a1).as_ptr(), self.ans_row(a2).as_ptr());
        let out = self.group_count.as_mut_ptr();
        let three = u8x16_splat(3);
        let mut g = 0usize;
        let simd_end = ng & !15;
        unsafe {
            while g < simd_end {
                let v0 = v128_load(r0.add(g) as *const v128);
                let v1 = v128_load(r1.add(g) as *const v128);
                let v2 = v128_load(r2.add(g) as *const v128);
                let d = u8x16_add(u8x16_add(three, u8x16_eq(v0, v1)), v128_or(u8x16_eq(v0, v2), u8x16_eq(v1, v2)));
                v128_store(out.add(g) as *mut v128, u16x8_extend_low_u8x16(d));
                v128_store(out.add(g + 8) as *mut v128, u16x8_extend_high_u8x16(d));
                g += 16;
            }
            while g < ng {
                let (p0, p1, p2) = (*r0.add(g), *r1.add(g), *r2.add(g));
                *out.add(g) = 3 - (p0 == p1) as u16 - (p0 == p2 || p1 == p2) as u16;
                g += 1;
            }
        }
    }

    #[cfg(not(all(target_arch = "wasm32", target_feature = "simd128")))]
    fn group_counts_k3(&mut self, a0: u16, a1: u16, a2: u16) {
        self.group_counts_small::<3>(&[a0, a1, a2]);
    }

    #[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
    fn group_counts_k4(&mut self, a0: u16, a1: u16, a2: u16, a3: u16) {
        use core::arch::wasm32::*;
        let ng = self.t.ng;
        let (r0, r1, r2, r3) = (
            self.ans_row(a0).as_ptr(), self.ans_row(a1).as_ptr(),
            self.ans_row(a2).as_ptr(), self.ans_row(a3).as_ptr(),
        );
        let out = self.group_count.as_mut_ptr();
        let four = u8x16_splat(4);
        let mut g = 0usize;
        let simd_end = ng & !15;
        unsafe {
            while g < simd_end {
                let v0 = v128_load(r0.add(g) as *const v128);
                let v1 = v128_load(r1.add(g) as *const v128);
                let v2 = v128_load(r2.add(g) as *const v128);
                let v3 = v128_load(r3.add(g) as *const v128);
                let d1 = u8x16_eq(v1, v0);
                let d2 = v128_or(u8x16_eq(v2, v0), u8x16_eq(v2, v1));
                let d3 = v128_or(v128_or(u8x16_eq(v3, v0), u8x16_eq(v3, v1)), u8x16_eq(v3, v2));
                let d = u8x16_add(u8x16_add(u8x16_add(four, d1), d2), d3);
                v128_store(out.add(g) as *mut v128, u16x8_extend_low_u8x16(d));
                v128_store(out.add(g + 8) as *mut v128, u16x8_extend_high_u8x16(d));
                g += 16;
            }
            while g < ng {
                let (p0, p1, p2, p3) = (*r0.add(g), *r1.add(g), *r2.add(g), *r3.add(g));
                *out.add(g) = 4 - (p1 == p0) as u16 - (p2 == p0 || p2 == p1) as u16 - (p3 == p0 || p3 == p1 || p3 == p2) as u16;
                g += 1;
            }
        }
    }

    #[cfg(not(all(target_arch = "wasm32", target_feature = "simd128")))]
    fn group_counts_k4(&mut self, a0: u16, a1: u16, a2: u16, a3: u16) {
        self.group_counts_small::<4>(&[a0, a1, a2, a3]);
    }

    #[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
    fn group_counts_k5(&mut self, a0: u16, a1: u16, a2: u16, a3: u16, a4: u16) {
        use core::arch::wasm32::*;
        let ng = self.t.ng;
        let (r0, r1, r2, r3, r4) = (
            self.ans_row(a0).as_ptr(), self.ans_row(a1).as_ptr(),
            self.ans_row(a2).as_ptr(), self.ans_row(a3).as_ptr(),
            self.ans_row(a4).as_ptr(),
        );
        let out = self.group_count.as_mut_ptr();
        let five = u8x16_splat(5);
        let mut g = 0usize;
        let simd_end = ng & !15;
        unsafe {
            while g < simd_end {
                let v0 = v128_load(r0.add(g) as *const v128);
                let v1 = v128_load(r1.add(g) as *const v128);
                let v2 = v128_load(r2.add(g) as *const v128);
                let v3 = v128_load(r3.add(g) as *const v128);
                let v4 = v128_load(r4.add(g) as *const v128);
                let d1 = u8x16_eq(v1, v0);
                let d2 = v128_or(u8x16_eq(v2, v0), u8x16_eq(v2, v1));
                let d3 = v128_or(v128_or(u8x16_eq(v3, v0), u8x16_eq(v3, v1)), u8x16_eq(v3, v2));
                let d4 = v128_or(v128_or(u8x16_eq(v4, v0), u8x16_eq(v4, v1)), v128_or(u8x16_eq(v4, v2), u8x16_eq(v4, v3)));
                let d = u8x16_add(u8x16_add(u8x16_add(u8x16_add(five, d1), d2), d3), d4);
                v128_store(out.add(g) as *mut v128, u16x8_extend_low_u8x16(d));
                v128_store(out.add(g + 8) as *mut v128, u16x8_extend_high_u8x16(d));
                g += 16;
            }
            while g < ng {
                let (p0, p1, p2, p3, p4) = (*r0.add(g), *r1.add(g), *r2.add(g), *r3.add(g), *r4.add(g));
                *out.add(g) = 5 - (p1 == p0) as u16 - (p2 == p0 || p2 == p1) as u16 - (p3 == p0 || p3 == p1 || p3 == p2) as u16 - (p4 == p0 || p4 == p1 || p4 == p2 || p4 == p3) as u16;
                g += 1;
            }
        }
    }

    #[cfg(not(all(target_arch = "wasm32", target_feature = "simd128")))]
    fn group_counts_k5(&mut self, a0: u16, a1: u16, a2: u16, a3: u16, a4: u16) {
        self.group_counts_small::<5>(&[a0, a1, a2, a3, a4]);
    }

    #[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
    fn group_counts_k6(&mut self, a0: u16, a1: u16, a2: u16, a3: u16, a4: u16, a5: u16) {
        use core::arch::wasm32::*;
        let ng = self.t.ng;
        let (r0, r1, r2, r3, r4, r5) = (
            self.ans_row(a0).as_ptr(), self.ans_row(a1).as_ptr(),
            self.ans_row(a2).as_ptr(), self.ans_row(a3).as_ptr(),
            self.ans_row(a4).as_ptr(), self.ans_row(a5).as_ptr(),
        );
        let out = self.group_count.as_mut_ptr();
        let six = u8x16_splat(6);
        let mut g = 0usize;
        let simd_end = ng & !15;
        unsafe {
            while g < simd_end {
                let v0 = v128_load(r0.add(g) as *const v128);
                let v1 = v128_load(r1.add(g) as *const v128);
                let v2 = v128_load(r2.add(g) as *const v128);
                let v3 = v128_load(r3.add(g) as *const v128);
                let v4 = v128_load(r4.add(g) as *const v128);
                let v5 = v128_load(r5.add(g) as *const v128);
                let d1 = u8x16_eq(v1, v0);
                let d2 = v128_or(u8x16_eq(v2, v0), u8x16_eq(v2, v1));
                let d3 = v128_or(v128_or(u8x16_eq(v3, v0), u8x16_eq(v3, v1)), u8x16_eq(v3, v2));
                let d4 = v128_or(v128_or(u8x16_eq(v4, v0), u8x16_eq(v4, v1)), v128_or(u8x16_eq(v4, v2), u8x16_eq(v4, v3)));
                let d5 = v128_or(v128_or(v128_or(u8x16_eq(v5, v0), u8x16_eq(v5, v1)), u8x16_eq(v5, v2)), v128_or(u8x16_eq(v5, v3), u8x16_eq(v5, v4)));
                let d = u8x16_add(u8x16_add(u8x16_add(u8x16_add(u8x16_add(six, d1), d2), d3), d4), d5);
                v128_store(out.add(g) as *mut v128, u16x8_extend_low_u8x16(d));
                v128_store(out.add(g + 8) as *mut v128, u16x8_extend_high_u8x16(d));
                g += 16;
            }
            while g < ng {
                let (p0, p1, p2, p3, p4, p5) = (*r0.add(g), *r1.add(g), *r2.add(g), *r3.add(g), *r4.add(g), *r5.add(g));
                *out.add(g) = 6 - (p1 == p0) as u16 - (p2 == p0 || p2 == p1) as u16 - (p3 == p0 || p3 == p1 || p3 == p2) as u16 - (p4 == p0 || p4 == p1 || p4 == p2 || p4 == p3) as u16 - (p5 == p0 || p5 == p1 || p5 == p2 || p5 == p3 || p5 == p4) as u16;
                g += 1;
            }
        }
    }

    #[cfg(not(all(target_arch = "wasm32", target_feature = "simd128")))]
    fn group_counts_k6(&mut self, a0: u16, a1: u16, a2: u16, a3: u16, a4: u16, a5: u16) {
        self.group_counts_small::<6>(&[a0, a1, a2, a3, a4, a5]);
    }

    /// Exact 1-ply bound of a single guess `g` on `set` when `k > 243` (computes exact `excess` over 243).
    fn exact_large_bound_of_guess(&self, set: &[u16], g: usize, cum_t: u32) -> u32 {
        let k = set.len();
        let mut counts = [0u16; 248];
        let row = self.row(g);
        if k == self.t.n {
            for &p in row {
                unsafe {
                    *counts.get_unchecked_mut(p as usize) += 1;
                }
            }
        } else {
            for &a in set {
                unsafe {
                    let p = self.ans_row(a)[g] as usize;
                    *counts.get_unchecked_mut(p) += 1;
                }
            }
        }
        let sol = counts[SOLVED as usize] as u32;
        counts[SOLVED as usize] = 0;
        let (m, excess) = summarize_and_clear_counts(&mut counts);
        let k_u32 = k as u32;
        if self.t.obj == OBJ_L1 {
            3 * k_u32 - 2 * sol - m + excess
        } else {
            let t1 = cum_t + 1;
            sol * sq(t1) + (k_u32 - sol) * sq(t1 + 2) - m * (2 * t1 + 3) + excess * (2 * t1 + 5)
        }
    }

    fn fill_ranked_guesses(
        &mut self,
        set: &[u16],
        cum_t: u32,
        cutoff: u32,
        prefer_members: bool,
        skip_g: u16,
        counts_ready: bool,
        out: &mut Vec<(u32, u16)>,
    ) {
        out.clear();
        let k = set.len();
        let obj = self.t.obj;
        if k <= 243 {
            if !counts_ready {
                self.group_counts_raw(set);
            }
            if obj == OBJ_L1 {
                let k3 = 3 * k as u32;
                let min_c = if cutoff > k3 {
                    2u16
                } else {
                    ((k3 + 1 - cutoff).max(2)).min(u16::MAX as u32) as u16
                };
                if min_c as usize > k + 1 {
                    return;
                }
                if prefer_members {
                    let min_b = (2 * k - 1) as u32;
                    let max_b = (k3 - min_c as u32) as usize;
                    let span = (max_b + 1).saturating_sub(min_b as usize);
                    let mut b_counts = [0u32; 246];
                    for &a in set {
                        self.group_count[self.t.target_guess[a as usize] as usize] |= 0x8000;
                    }
                    let mut total_kept = 0usize;
                    for (g, &raw) in self.group_count.iter().enumerate() {
                        if g as u16 == skip_g {
                            continue;
                        }
                        let is_mem = (raw & 0x8000) != 0;
                        let c = (raw & 0x7FFF) + (is_mem as u16);
                        if c >= min_c {
                            let b = (k3 - c as u32) - min_b;
                            b_counts[b as usize] += 1;
                            total_kept += 1;
                        }
                    }
                    if total_kept == 0 {
                        return;
                    }
                    let mut offsets = [0u32; 246];
                    let mut acc = 0u32;
                    for i in 0..span {
                        offsets[i] = acc;
                        acc += b_counts[i];
                    }
                    out.resize(total_kept, (0, 0));
                    for &a in set {
                        let g = self.t.target_guess[a as usize] as usize;
                        if g as u16 == skip_g {
                            continue;
                        }
                        let raw = self.group_count[g];
                        let c = (raw & 0x7FFF) + 1;
                        if c >= min_c {
                            let b = k3 - c as u32;
                            let idx = (b - min_b) as usize;
                            let pos = offsets[idx] as usize;
                            offsets[idx] += 1;
                            out[pos] = (b, g as u16);
                        }
                    }
                    for (g, &raw) in self.group_count.iter().enumerate() {
                        if g as u16 != skip_g && (raw & 0x8000) == 0 && raw >= min_c {
                            let b = k3 - raw as u32;
                            let idx = (b - min_b) as usize;
                            let pos = offsets[idx] as usize;
                            offsets[idx] += 1;
                            out[pos] = (b, g as u16);
                        }
                    }
                    return;
                } else {
                    for &a in set {
                        self.group_count[self.t.target_guess[a as usize] as usize] |= 0x8000;
                    }
                    for (g, &raw) in self.group_count.iter().enumerate() {
                        if g as u16 == skip_g {
                            continue;
                        }
                        let c = (raw & 0x7FFF) + (((raw & 0x8000) != 0) as u16);
                        if c >= min_c {
                            out.push((k3 - c as u32, g as u16));
                        }
                    }
                    out.sort_unstable();
                    return;
                }
            } else {
                let sq2 = sq(cum_t + 2);
                let sq3 = sq(cum_t + 3);
                let member_bonus = 2 * cum_t + 3;
                for &a in set {
                    self.group_count[self.t.target_guess[a as usize] as usize] |= 0x8000;
                }
                if prefer_members {
                    for (g, &raw) in self.group_count.iter().enumerate() {
                        if g as u16 == skip_g {
                            continue;
                        }
                        let is_mem = (raw & 0x8000) != 0;
                        let m = (raw & 0x7FFF) as u32;
                        if m > 1 || is_mem {
                            let mut b = m * sq2 + (k as u32 - m) * sq3;
                            if is_mem {
                                b -= member_bonus;
                            }
                            if b < cutoff {
                                out.push(((b << 1) | (!is_mem as u32), g as u16));
                            }
                        }
                    }
                    out.sort_unstable();
                    for item in out.iter_mut() {
                        item.0 >>= 1;
                    }
                } else {
                    for (g, &raw) in self.group_count.iter().enumerate() {
                        if g as u16 == skip_g {
                            continue;
                        }
                        let is_mem = (raw & 0x8000) != 0;
                        let m = (raw & 0x7FFF) as u32;
                        if m > 1 || is_mem {
                            let mut b = m * sq2 + (k as u32 - m) * sq3;
                            if is_mem {
                                b -= member_bonus;
                            }
                            if b < cutoff {
                                out.push((b, g as u16));
                            }
                        }
                    }
                    out.sort_unstable();
                }
                return;
            }
        }

        // k > 243: Use L1-cache-tiled `group_counts_tiled` FIRST, and ONLY touch `row(g)` when
        // `m_tot < k - 242` AND optimistic `excess = 0` bound `< cutoff`!
        if !counts_ready {
            self.group_counts_tiled(set);
        }
        for &a in set {
            self.group_count[self.t.target_guess[a as usize] as usize] |= 0x8000;
        }
        let no_excess_min_m = k.saturating_sub(242) as u32;
        let k_u32 = k as u32;
        let k3 = 3 * k_u32;
        let t1 = cum_t + 1;
        let sq1 = sq(t1);
        let sq2_next = sq(t1 + 2);
        let bonus_next = 2 * t1 + 3;

        for g in 0..self.t.ng {
            if g as u16 == skip_g {
                continue;
            }
            let raw = self.group_count[g];
            let is_mem = (raw & 0x8000) != 0;
            let m_tot = (raw & 0x7FFF) as u32;
            let sol = is_mem as u32;
            let m = m_tot - sol;
            if m + sol <= 1 && sol == 0 {
                continue;
            }
            let opt_bound = if obj == OBJ_L1 {
                k3 - 2 * sol - m
            } else {
                sol * sq1 + (k_u32 - sol) * sq2_next - m * bonus_next
            };
            if opt_bound >= cutoff {
                continue;
            }
            let bound = if m_tot >= no_excess_min_m {
                opt_bound
            } else {
                self.exact_large_bound_of_guess(set, g, cum_t)
            };
            if bound < cutoff {
                if prefer_members && bound < (u32::MAX >> 1) {
                    out.push(((bound << 1) | ((!is_mem) as u32), g as u16));
                } else {
                    out.push((bound, g as u16));
                }
            }
        }
        out.sort_unstable();
        if prefer_members {
            for item in out.iter_mut() {
                if item.0 < u32::MAX {
                    item.0 >>= 1;
                }
            }
        }
    }

    /// Populate `self.group_count` AND find the single best 1-ply candidate `(best_b, best_g)` in one linear pass!
    fn find_best_1ply_guess(&mut self, set: &[u16], cum_t: u32) -> (u32, u16) {
        let k = set.len();
        let obj = self.t.obj;
        self.group_counts_raw(set);
        for &a in set {
            self.group_count[self.t.target_guess[a as usize] as usize] |= 0x8000;
        }
        if k <= 243 {
            if obj == OBJ_L1 {
                let k3 = 3 * k as u32;
                let mut best_key = u32::MAX;
                let mut best_g = u16::MAX;
                for (g, &raw) in self.group_count.iter().enumerate() {
                    let is_mem = (raw & 0x8000) != 0;
                    let c = (raw & 0x7FFF) + (is_mem as u16);
                    if c > 1 {
                        let b = k3 - c as u32;
                        let key = (b << 1) | ((!is_mem) as u32);
                        if key < best_key {
                            best_key = key;
                            best_g = g as u16;
                        }
                    }
                }
                return if best_g == u16::MAX {
                    (lb(k, cum_t, obj), 0)
                } else {
                    (best_key >> 1, best_g)
                };
            } else {
                let sq2 = sq(cum_t + 2);
                let sq3 = sq(cum_t + 3);
                let member_bonus = 2 * cum_t + 3;
                let mut best_key = u32::MAX;
                let mut best_g = u16::MAX;
                for (g, &raw) in self.group_count.iter().enumerate() {
                    let is_mem = (raw & 0x8000) != 0;
                    let m = (raw & 0x7FFF) as u32;
                    if m > 1 || is_mem {
                        let mut b = m * sq2 + (k as u32 - m) * sq3;
                        if is_mem {
                            b -= member_bonus;
                        }
                        let key = (b << 1) | ((!is_mem) as u32);
                        if key < best_key {
                            best_key = key;
                            best_g = g as u16;
                        }
                    }
                }
                return if best_g == u16::MAX {
                    (k as u32 * sq3, 0)
                } else {
                    (best_key >> 1, best_g)
                };
            }
        }

        // k > 243: find min optimistic bound first, then verify excess on at most the handful of contenders!
        let no_excess_min_m = k.saturating_sub(242) as u32;
        let k_u32 = k as u32;
        let k3 = 3 * k_u32;
        let t1 = cum_t + 1;
        let sq1 = sq(t1);
        let sq2_next = sq(t1 + 2);
        let bonus_next = 2 * t1 + 3;

        let mut seed_opt_key = u32::MAX;
        let mut seed_g = 0usize;
        for (g, &raw) in self.group_count.iter().enumerate() {
            let is_mem = (raw & 0x8000) != 0;
            let m_tot = (raw & 0x7FFF) as u32;
            let sol = is_mem as u32;
            let m = m_tot - sol;
            if m + sol <= 1 && sol == 0 {
                continue;
            }
            let opt_b = if obj == OBJ_L1 {
                k3 - 2 * sol - m
            } else {
                sol * sq1 + (k_u32 - sol) * sq2_next - m * bonus_next
            };
            let key = (opt_b << 1) | ((!is_mem) as u32);
            if key < seed_opt_key {
                seed_opt_key = key;
                seed_g = g;
            }
        }
        if seed_opt_key == u32::MAX {
            return (lb(k, cum_t, obj), 0);
        }
        let seed_raw = self.group_count[seed_g];
        let seed_is_mem = (seed_raw & 0x8000) != 0;
        let seed_b = if ((seed_raw & 0x7FFF) as u32) >= no_excess_min_m {
            seed_opt_key >> 1
        } else {
            self.exact_large_bound_of_guess(set, seed_g, cum_t)
        };
        let mut best_b = seed_b;
        let mut best_key = (seed_b << 1) | ((!seed_is_mem) as u32);
        let mut best_g = seed_g as u16;

        // If `seed_b` had excess > 0, check ONLY the rare guesses whose `opt_b <= best_b`!
        if best_b > (seed_opt_key >> 1) {
            for g in 0..self.t.ng {
                if g == seed_g {
                    continue;
                }
                let raw = self.group_count[g];
                let is_mem = (raw & 0x8000) != 0;
                let m_tot = (raw & 0x7FFF) as u32;
                let sol = is_mem as u32;
                let m = m_tot - sol;
                if m + sol <= 1 && sol == 0 {
                    continue;
                }
                let opt_b = if obj == OBJ_L1 {
                    k3 - 2 * sol - m
                } else {
                    sol * sq1 + (k_u32 - sol) * sq2_next - m * bonus_next
                };
                if ((opt_b << 1) | ((!is_mem) as u32)) >= best_key {
                    continue;
                }
                let b = if m_tot >= no_excess_min_m {
                    opt_b
                } else {
                    self.exact_large_bound_of_guess(set, g, cum_t)
                };
                let key = (b << 1) | ((!is_mem) as u32);
                if key < best_key {
                    best_b = b;
                    best_key = key;
                    best_g = g as u16;
                }
            }
        }
        (best_b, best_g)
    }

    fn ply1(&mut self, set: &[u16], cum_t: u32, _depth: usize) -> u32 {
        self.find_best_1ply_guess(set, cum_t).0
    }

    /// Floor cost if NO member of `set` achieves `k` distinct patterns (3 <= k <= 243).
    #[inline]
    fn no_perfect_member_floor(&self, k: usize, cum_t: u32) -> u32 {
        if self.t.obj == OBJ_L1 {
            (2 * k) as u32
        } else {
            k as u32 * sq(cum_t + 2)
        }
    }

    #[inline]
    fn eval_guess(
        &mut self,
        set: &[u16],
        g: usize,
        root_bound: u32,
        beta: u32,
        cum_t: u32,
        depth: usize,
    ) -> u32 {
        self.eval_guess_mode(set, g, root_bound, beta, cum_t, depth, false)
    }

    fn eval_guess_mode(
        &mut self,
        set: &[u16],
        g: usize,
        root_bound: u32,
        beta: u32,
        cum_t: u32,
        depth: usize,
        bound_only: bool,
    ) -> u32 {
        self.ensure_depth(depth);
        let mut words_buf = std::mem::take(&mut self.part_words[depth]);
        let mut meta_buf = std::mem::take(&mut self.part_meta[depth]);
        meta_buf.clear();

        let obj = self.t.obj;
        let next_t = cum_t + 1;
        let mut counts = [0u16; 243];
        let mut starts = [0u32; 243];
        {
            let row = self.row(g);
            if set.len() == self.t.n {
                for &p in row.clone() {
                    counts[p as usize] += 1;
                }
            } else {
                for &a in set {
                    counts[self.ans_row(a)[g] as usize] += 1;
                }
            }
            let mut total_words = 0u32;
            for p in 0..243usize {
                let c = counts[p];
                if p != SOLVED as usize && c > 2 {
                    starts[p] = total_words;
                    meta_buf.push((lb(c as usize, next_t, obj), total_words, c as u32, false));
                    total_words += c as u32;
                }
            }
            words_buf.resize(total_words as usize, 0);
            let mut cursor = starts;
            if set.len() == self.t.n {
                for (a, &p_u8) in row.enumerate() {
                    let p = p_u8 as usize;
                    if p != SOLVED as usize && counts[p] > 2 {
                        let pos = cursor[p] as usize;
                        words_buf[pos] = a as u16;
                        cursor[p] = (pos + 1) as u32;
                    }
                }
            } else {
                for &a in set {
                    let p = self.ans_row(a)[g] as usize;
                    if p != SOLVED as usize && counts[p] > 2 {
                        let pos = cursor[p] as usize;
                        words_buf[pos] = a;
                        cursor[p] = (pos + 1) as u32;
                    }
                }
            }
        }

        let mut acc = root_bound;
        let mut early = false;

        // Pass 1A: Ultra-cheap O(1) closed-form k=3, k=4 + hash cache hits + small perfect-member floor (ZERO ply1 12,930-guess scans!)
        for item in meta_buf.iter_mut() {
            let (l, off, len, _) = *item;
            let k_grp = len as usize;
            let grp = &words_buf[off as usize..(off + len) as usize];
            if k_grp == 3 {
                let (v3, _) = self.exact_k3(grp[0], grp[1], grp[2], next_t, false);
                acc += v3 - l;
                item.0 = v3;
                item.3 = true;
            } else if k_grp == 4 {
                if let Some((v4, _)) = self.try_exact_k4(grp[0], grp[1], grp[2], grp[3], next_t, false) {
                    acc += v4 - l;
                    item.0 = v4;
                    item.3 = true;
                }
            }
            if !item.3 {
                let h = self.key(grp, next_t);
                if let Some(e) = self.lookup(h) {
                    acc += e.value - l;
                    item.0 = e.value;
                    // Bit 31 of `item.2` marks "already had cached bound (skip ply1 in Pass 1B)"; `item.3` marks exact!
                    item.2 |= 0x8000_0000;
                    item.3 = e.is_exact();
                } else if k_grp <= 24 {
                    if let Some(pg) = self.find_perfect_member(grp) {
                        self.store(h, Entry::exact(l, self.t.guess_packed[pg as usize]), k_grp);
                        item.3 = true;
                    } else {
                        let f2 = self.no_perfect_member_floor(k_grp, next_t);
                        acc += f2 - l;
                        item.0 = f2;
                    }
                }
            }
            if acc >= beta {
                early = true;
                break;
            }
        }

        if !early {
            meta_buf.sort_unstable_by_key(|&(_, _, len_flags, _)| std::cmp::Reverse(len_flags & 0x7FFF_FFFF));

            // Fast O(k) dead-Pass-1B check: probe 3 complementary letter-disjoint top splitters (`probe_guesses`).
            // Because `ply1(grp) = min_g bound_1ply(grp, g) <= min_{p in probes} bound_1ply(grp, p)`,
            // `ub_gains[idx]` is a 100% exact mathematical upper bound on how much `ply1(grp)` can exceed `cur_b`.
            // As soon as `acc + rem_ub_gain < beta`, Pass 1B CANNOT possibly reach `beta` -> skip straight to Pass 2!
            let probes = self.t.probe_guesses;
            let mut ub_gains = [0u32; 243];
            let mut rem_ub_gain = 0u32;
            let use_ub_cutoff = !bound_only && beta < INF && self.t.ng > 0;
            if use_ub_cutoff {
                for (idx, item) in meta_buf.iter().enumerate() {
                    let (cur_b, off, len_flags, is_exact) = *item;
                    if is_exact || (len_flags & 0x8000_0000) != 0 {
                        continue;
                    }
                    let len = len_flags & 0x7FFF_FFFF;
                    let grp = &words_buf[off as usize..(off + len) as usize];
                    let u0 = self.exact_large_bound_of_guess(grp, probes[0] as usize, next_t);
                    let u1 = self.exact_large_bound_of_guess(grp, probes[1] as usize, next_t);
                    let u2 = self.exact_large_bound_of_guess(grp, probes[2] as usize, next_t);
                    let ub = u0.min(u1).min(u2);
                    let gain = ub.saturating_sub(cur_b);
                    ub_gains[idx] = gain;
                    rem_ub_gain = rem_ub_gain.saturating_add(gain);
                }
            }

            // Pass 1B: 1-ply scan ONLY on groups that missed cache and aren't exact (while Pass 1B can still prune!)
            for (idx, item) in meta_buf.iter_mut().enumerate() {
                let (cur_b, off, len_flags, is_exact) = *item;
                if is_exact || (len_flags & 0x8000_0000) != 0 {
                    item.2 &= 0x7FFF_FFFF;
                    continue;
                }
                let len = len_flags & 0x7FFF_FFFF;
                item.2 = len;
                if use_ub_cutoff && acc.saturating_add(rem_ub_gain) < beta {
                    continue;
                }
                let k_grp = len as usize;
                let grp = &words_buf[off as usize..(off + len) as usize];
                let b = self.ply1(grp, next_t, depth + 1).max(cur_b);
                let h = self.key(grp, next_t);
                self.store(h, Entry::lower_bound(b), k_grp);
                acc += b - cur_b;
                if use_ub_cutoff {
                    rem_ub_gain = rem_ub_gain.saturating_sub(ub_gains[idx]);
                }
                item.0 = b;
                if acc >= beta {
                    early = true;
                    break;
                }
            }
        }

        if !early && !bound_only {
            // Pass 2: Recursive exact solve ONLY on remaining non-exact groups
            for &(l, off, len_flags, is_exact) in &meta_buf {
                if is_exact {
                    continue;
                }
                let len = len_flags & 0x7FFF_FFFF;
                let grp = &words_buf[off as usize..(off + len) as usize];
                acc += self.solve(grp, beta - acc + l, next_t, depth + 1) - l;
                if acc >= beta {
                    break;
                }
            }
        }

        self.part_words[depth] = words_buf;
        self.part_meta[depth] = meta_buf;
        acc
    }

    /// Fast partition-balance score (`sum(c^2) + max_c * k`) so unbounded searches evaluate
    /// a balanced high-entropy splitter FIRST instead of falling into a giant-blob trap!
    fn guess_balance_score(&self, set: &[u16], g: usize) -> u64 {
        let mut counts = [0u16; 243];
        for &a in set {
            unsafe {
                let p = self.ans_row(a)[g] as usize;
                *counts.get_unchecked_mut(p) += 1;
            }
        }
        counts[SOLVED as usize] = 0;
        let mut sum_sq = 0u64;
        let mut max_c = 0u64;
        for &c in &counts {
            if c > 0 {
                let cu = c as u64;
                sum_sq += cu * cu;
                if cu > max_c {
                    max_c = cu;
                }
            }
        }
        sum_sq + max_c * (set.len() as u64)
    }

    fn solve(&mut self, set: &[u16], beta: u32, cum_t: u32, depth: usize) -> u32 {
        let k = set.len();
        let obj = self.t.obj;
        if k <= 2 {
            return lb(k, cum_t, obj);
        }
        if k == 3 {
            return self.exact_k3(set[0], set[1], set[2], cum_t, false).0.min(beta);
        }
        if k == 4 {
            if let Some((v4, _)) = self.try_exact_k4(set[0], set[1], set[2], set[3], cum_t, false) {
                return v4.min(beta);
            }
        }
        let floor = lb(k, cum_t, obj);
        if floor >= beta {
            return floor;
        }
        let h = self.key(set, cum_t);
        let mut known_lb = floor;
        let prev = self.lookup(h);
        if let Some(e) = prev {
            if e.is_exact() || e.value >= beta {
                return e.value;
            }
            known_lb = e.value;
        }

        let floor2 = self.no_perfect_member_floor(k, cum_t);
        if k <= 32 && known_lb < floor2 {
            if let Some(g) = self.find_perfect_member(set) {
                self.store(h, Entry::exact(floor, self.t.guess_packed[g as usize]), k);
                return floor;
            }
            known_lb = floor2;
            if known_lb >= beta {
                if prev.map_or(true, |e| !e.is_exact() && known_lb > e.value) {
                    self.store(h, Entry::lower_bound(known_lb), k);
                }
                return known_lb;
            }
        }

        self.ensure_depth(depth);
        let mut best = beta;
        let mut best_g = u16::MAX;
        let mut pre_seed_g = u16::MAX;
        let mut pre_seed_b = u32::MAX;

        // When `k > 243` and `beta` is loose (e.g. `INF`), evaluate ONE balanced high-entropy splitter FIRST
        // so `best` becomes tight BEFORE `fill_ranked_guesses` filters 12,930 `exact_large_bound_of_guess` calls!
        let loose_cap = if obj == OBJ_L1 {
            (3 * k + (k >> 1)) as u32
        } else {
            (k as u32).saturating_mul(sq(cum_t + 3))
        };
        if k > 243 && beta > loose_cap {
            self.group_counts_tiled(set);
            let mut top_m = [(0u16, 0u16); 24];
            let mut min_pos = 0usize;
            for (g, &m_raw) in self.group_count.iter().enumerate() {
                let m = m_raw & 0x7FFF;
                if m > top_m[min_pos].0 {
                    top_m[min_pos] = (m, g as u16);
                    min_pos = 0;
                    for i in 1..24 {
                        if top_m[i].0 < top_m[min_pos].0 {
                            min_pos = i;
                        }
                    }
                }
            }
            let mut best_bal = u64::MAX;
            let mut sg = 0usize;
            for &(m, g) in &top_m {
                if m > 1 {
                    let bal = self.guess_balance_score(set, g as usize);
                    if bal < best_bal {
                        best_bal = bal;
                        sg = g as usize;
                    }
                }
            }
            if best_bal < u64::MAX {
                let sb = self.exact_large_bound_of_guess(set, sg, cum_t);
                pre_seed_b = sb;
                if sb < best {
                    let sv = self.eval_guess(set, sg, sb, best, cum_t, depth);
                    if sv < best {
                        best = sv;
                        best_g = sg as u16;
                    }
                    pre_seed_g = sg as u16;
                }
            }
        }

        let mut ranked = std::mem::take(&mut self.ranked_bufs[depth]);
        self.fill_ranked_guesses(set, cum_t, best, true, pre_seed_g, false, &mut ranked);

        let min_b0 = match (ranked.first(), pre_seed_b < u32::MAX) {
            (Some(&(b0, _)), true) => b0.min(pre_seed_b),
            (Some(&(b0, _)), false) => b0,
            (None, true) => pre_seed_b,
            (None, false) => u32::MAX,
        };
        if min_b0 < u32::MAX && min_b0 > known_lb {
            known_lb = min_b0;
        }
        if ranked.is_empty() || best <= known_lb {
            if best < beta {
                let pre_accepted = best_g == pre_seed_g && pre_seed_g != u16::MAX;
                let cg = self.resolve_canonical(set, cum_t, depth, best, best_g, &mut ranked, pre_accepted);
                self.ranked_bufs[depth] = ranked;
                self.store(h, Entry::exact(best, self.t.guess_packed[cg as usize]), k);
                return best;
            } else {
                self.ranked_bufs[depth] = ranked;
                if prev.map_or(true, |e| !e.is_exact() && beta > e.value) {
                    self.store(h, Entry::lower_bound(beta), k);
                }
                return beta;
            }
        }

        // For medium/large subsets (`48 <= k <= 243`) with loose `best`, evaluate the most balanced
        // splitter among the top 24 1-ply contenders FIRST so we never fall into a giant-blob trap!
        let mut skipped_idx = usize::MAX;
        if k >= 48 && pre_seed_g == u16::MAX && ranked.len() > 1 && best > loose_cap {
            let win = ranked.len().min(24);
            let mut best_bal = u64::MAX;
            let mut pick = 0usize;
            for idx in 0..win {
                let bal = self.guess_balance_score(set, ranked[idx].1 as usize);
                if bal < best_bal {
                    best_bal = bal;
                    pick = idx;
                }
            }
            if pick > 0 {
                let (sb, sg) = ranked[pick];
                if sb < best {
                    let sv = self.eval_guess(set, sg as usize, sb, best, cum_t, depth);
                    if sv < best {
                        best = sv;
                        best_g = sg;
                    }
                    skipped_idx = pick;
                }
            }
        }

        if best > known_lb {
            for (idx, &(b, g)) in ranked.iter().enumerate() {
                if b >= best {
                    break;
                }
                if idx == skipped_idx {
                    continue;
                }
                let v = self.eval_guess(set, g as usize, b, best, cum_t, depth);
                if v < best {
                    best = v;
                    best_g = g;
                    if best <= known_lb {
                        break;
                    }
                }
            }
        }

        if best < beta {
            let pre_accepted = best_g == pre_seed_g && pre_seed_g != u16::MAX;
            let cg = self.resolve_canonical(set, cum_t, depth, best, best_g, &mut ranked, pre_accepted);
            self.ranked_bufs[depth] = ranked;
            self.store(h, Entry::exact(best, self.t.guess_packed[cg as usize]), k);
            best
        } else {
            self.ranked_bufs[depth] = ranked;
            if prev.map_or(true, |e| !e.is_exact() && beta > e.value) {
                self.store(h, Entry::lower_bound(beta), k);
            }
            beta
        }
    }

    /// Tie-break: given the exact optimal value `value` of `set` and one guess `found_g` achieving it,
    /// return the lowest-index guess achieving `value` (dictionary is sorted most-common-first, then A-Z).
    /// `ranked` must hold every candidate with 1-ply bound <= `value` unless `needs_refill`.
    fn resolve_canonical(
        &mut self,
        set: &[u16],
        cum_t: u32,
        depth: usize,
        value: u32,
        found_g: u16,
        ranked: &mut Vec<(u32, u16)>,
        needs_refill: bool,
    ) -> u16 {
        if needs_refill || found_g == u16::MAX {
            self.fill_ranked_guesses(set, cum_t, value.saturating_add(1), true, u16::MAX, false, ranked);
        }
        let mut cands: Vec<(u16, u32)> = ranked
            .iter()
            .filter(|&&(b, g)| b <= value && g < found_g)
            .map(|&(b, g)| (g, b))
            .collect();
        if cands.is_empty() {
            return found_g;
        }
        cands.sort_unstable();
        let sub_depth = depth + 1;
        self.ensure_depth(sub_depth);
        for (g, b) in cands {
            let v = self.eval_guess(set, g as usize, b, value + 1, cum_t, sub_depth);
            if v == value {
                return g;
            }
        }
        found_g
    }

    /// Canonical best guess (lowest index among all optimal guesses) for `set` at depth `cum_t`.
    fn canonical_best_g(&mut self, set: &[u16], cum_t: u32) -> usize {
        let k = set.len();
        match k {
            0 => 0,
            1 => self.t.target_guess[set[0] as usize] as usize,
            2 => {
                let a = self.t.target_guess[set[0] as usize];
                let b = self.t.target_guess[set[1] as usize];
                a.min(b) as usize
            }
            3 => self.exact_k3(set[0], set[1], set[2], cum_t, true).1 as usize,
            _ => {
                if k == 4 {
                    if let Some((_, g)) = self.try_exact_k4(set[0], set[1], set[2], set[3], cum_t, true) {
                        return g as usize;
                    }
                }
                let h = self.key(set, cum_t);
                let cached = self.local_l1.get(&h).copied().or_else(|| self.t.cache.get(h));
                if let Some(e) = cached {
                    if e.is_canonical() {
                        if let Some(&g) = self.t.packed_to_guess.get(&e.best_packed()) {
                            return g as usize;
                        }
                    }
                }
                let value = match cached {
                    Some(e) if e.is_exact() => e.value,
                    _ => self.solve(set, INF, cum_t, 0),
                };
                // `solve` stores a canonical entry when it actually searched; re-check.
                let h2 = self.local_l1.get(&h).copied().or_else(|| self.t.cache.get(h));
                if let Some(e) = h2 {
                    if e.is_canonical() {
                        if let Some(&g) = self.t.packed_to_guess.get(&e.best_packed()) {
                            return g as usize;
                        }
                    }
                }
                // Legacy (non-canonical) exact entry: resolve the tie-break with the known value.
                let base_depth = MAX_DEPTH;
                self.ensure_depth(base_depth + 1);
                let mut ranked = std::mem::take(&mut self.ranked_bufs[base_depth]);
                let g = self.resolve_canonical(set, cum_t, base_depth, value, u16::MAX, &mut ranked, true);
                self.ranked_bufs[base_depth] = ranked;
                if g != u16::MAX {
                    self.store(h, Entry::exact(value, self.t.guess_packed[g as usize]), k);
                    g as usize
                } else {
                    self.t.target_guess[set[0] as usize] as usize
                }
            }
        }
    }

    fn partition_alloc(&self, set: &[u16], g: usize) -> Vec<(u8, Vec<u16>)> {
        let mut counts = [0u16; 243];
        for &a in set {
            counts[self.ans_row(a)[g] as usize] += 1;
        }
        let mut slot = [u16::MAX; 243];
        let mut groups: Vec<(u8, Vec<u16>)> = Vec::new();
        for &a in set {
            let p = self.ans_row(a)[g] as usize;
            if slot[p] == u16::MAX {
                slot[p] = groups.len() as u16;
                groups.push((p as u8, Vec::with_capacity(counts[p] as usize)));
            }
            groups[slot[p] as usize].1.push(a);
        }
        groups
    }

    // Return the actual maximum turn reached, before histogram clipping.
    // At the root retain one absolute height for each feedback branch.
    fn histogram(&mut self, set: &[u16], g: usize, depth: usize, hist: &mut [u32; MAX_HIST]) -> usize {
        let bump = |d: usize, hist: &mut [u32; MAX_HIST]| {
            hist[d.min(MAX_HIST - 1)] += 1;
            d
        };
        let next_t = self.t.prior + depth as u32 + 1;
        let mut deepest = depth;
        for (p, grp) in self.partition_alloc(set, g) {
            let height = match grp.len() {
                _ if p == SOLVED => bump(depth + 1, hist),
                1 => bump(depth + 2, hist),
                2 => {
                    bump(depth + 2, hist);
                    bump(depth + 3, hist)
                }
                3 => {
                    let (_, best_g) = self.exact_k3(grp[0], grp[1], grp[2], next_t, true);
                    self.histogram(&grp, best_g as usize, depth + 1, hist)
                }
                _ => {
                    let best_g = self.canonical_best_g(&grp, next_t);
                    self.histogram(&grp, best_g, depth + 1, hist)
                }
            };
            if depth == 0 {
                self.bucket_depths[p as usize] = height.min(u8::MAX as usize) as u8;
            }
            deepest = deepest.max(height);
        }
        deepest
    }
}

#[inline]
fn summarize_and_clear_counts(counts: &mut [u16; 248]) -> (u32, u32) {
    #[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
    {
        use core::arch::wasm32::*;
        let ptr = counts.as_mut_ptr();
        let zero = u16x8_splat(0);
        let one = u16x8_splat(1);
        let cap = u16x8_splat(243);
        let mut m_vec = zero;
        let mut ex_vec = zero;
        unsafe {
            for chunk in 0..31 {
                let p = ptr.add(chunk * 8) as *mut v128;
                let v = v128_load(p);
                let nz = v128_and(u16x8_gt(v, zero), one);
                m_vec = u16x8_add(m_vec, nz);
                ex_vec = u16x8_add(ex_vec, u16x8_sub_sat(v, cap));
                v128_store(p, zero);
            }
        }
        let m32 = u32x4_extadd_pairwise_u16x8(m_vec);
        let ex32 = u32x4_extadd_pairwise_u16x8(ex_vec);
        let m = u32x4_extract_lane::<0>(m32)
            + u32x4_extract_lane::<1>(m32)
            + u32x4_extract_lane::<2>(m32)
            + u32x4_extract_lane::<3>(m32);
        let excess = u32x4_extract_lane::<0>(ex32)
            + u32x4_extract_lane::<1>(ex32)
            + u32x4_extract_lane::<2>(ex32)
            + u32x4_extract_lane::<3>(ex32);
        (m, excess)
    }
    #[cfg(not(all(target_arch = "wasm32", target_feature = "simd128")))]
    {
        let mut m = 0u32;
        let mut excess = 0u32;
        for i in 0..243 {
            let c = counts[i];
            if c > 0 {
                m += 1;
                if c > 243 {
                    excess += (c - 243) as u32;
                }
                counts[i] = 0;
            }
        }
        (m, excess)
    }
}

#[no_mangle]
pub extern "C" fn alloc(size: usize) -> *mut u8 {
    let mut v = vec![0u8; size];
    let p = v.as_mut_ptr();
    std::mem::forget(v);
    p
}

#[no_mangle]
pub extern "C" fn dealloc(ptr: *mut u8, size: usize) {
    if !ptr.is_null() && size > 0 {
        unsafe {
            drop(Vec::from_raw_parts(ptr, size, size));
        }
    }
}

#[no_mangle]
pub extern "C" fn new_cache() -> *mut SharedCache {
    Box::into_raw(Box::new(SharedCache::new()))
}

#[no_mangle]
pub extern "C" fn set_cache_track_deltas(c: *const SharedCache, enabled: u32) {
    if !c.is_null() {
        unsafe {
            (&*c).track_deltas.store(enabled != 0, Ordering::Relaxed);
        }
    }
}

#[no_mangle]
pub extern "C" fn load_cache(c: *const SharedCache, ptr: *mut u8, byte_len: usize) -> u32 {
    if c.is_null() || ptr.is_null() || byte_len < 24 {
        dealloc(ptr, byte_len);
        return 0;
    }
    let bytes = unsafe { std::slice::from_raw_parts(ptr, byte_len) };
    let loaded = unsafe { (&*c).load_bytes(bytes) };
    dealloc(ptr, byte_len);
    loaded
}

#[no_mangle]
pub extern "C" fn cache_delta_count(c: *const SharedCache) -> u32 {
    if c.is_null() {
        0
    } else {
        unsafe { (&*c).delta_len.load(Ordering::Relaxed) }
    }
}

#[no_mangle]
pub extern "C" fn export_cache_delta(c: *const SharedCache) -> usize {
    if c.is_null() {
        0
    } else {
        unsafe { (&*c).export_all_deltas().1 }
    }
}

#[no_mangle]
pub extern "C" fn export_cache_ptr(c: *const SharedCache) -> *const u8 {
    unsafe { (*(&*c).export_buf.get()).as_ptr() }
}

/// Build the shared tables for a position, optionally attaching an existing persistent `SharedCache`.
#[no_mangle]
pub extern "C" fn build_tables_with_cache(
    n: usize,
    ng: usize,
    targets_ptr: *const u8,
    guesses_ptr: *const u8,
    target_guess_ptr: *const u32,
    obj: u32,
    prior: u32,
    shared_cache: *const SharedCache,
) -> *const Tables {
    let targets = unsafe { std::slice::from_raw_parts(targets_ptr, n * 5) };
    let guesses = unsafe { std::slice::from_raw_parts(guesses_ptr, ng * 5) };
    let target_guess = unsafe { std::slice::from_raw_parts(target_guess_ptr, n) }.to_vec();

    let (cache_ref, owns_cache): (&'static SharedCache, bool) = if shared_cache.is_null() {
        (Box::leak(Box::new(SharedCache::new())), true)
    } else {
        (unsafe { &*shared_cache }, false)
    };

    let padded_n = (n + 15) & !15;
    let mut t_col0 = vec![0u8; padded_n];
    let mut t_col1 = vec![0u8; padded_n];
    let mut t_col2 = vec![0u8; padded_n];
    let mut t_col3 = vec![0u8; padded_n];
    let mut t_col4 = vec![0u8; padded_n];
    let mut target_words: Vec<[u8; 5]> = Vec::with_capacity(n);
    for a in 0..n {
        let s = &targets[a * 5..a * 5 + 5];
        t_col0[a] = s[0];
        t_col1[a] = s[1];
        t_col2[a] = s[2];
        t_col3[a] = s[3];
        t_col4[a] = s[4];
        target_words.push([s[0], s[1], s[2], s[3], s[4]]);
    }

    // Keep only the answer-major SIMD table. Transpose a small tile at a time.
    const TILE: usize = 64;
    let mut pat_t = vec![0u8; ng * n];
    let mut tile = vec![0u8; TILE * n];
    let mut ranked = Vec::with_capacity(ng);
    let mut counts = [0u16; 248];
    let k_u32 = n as u32;
    let k3 = 3 * k_u32;
    let t1 = prior + 1;
    let sq1 = sq(t1);
    let sq2_next = sq(t1 + 2);
    let bonus_next = 2 * t1 + 3;
    let excess_mult_l2 = 2 * t1 + 5;

    for g in 0..ng {
        let s = &guesses[g * 5..g * 5 + 5];
        let gw = [s[0], s[1], s[2], s[3], s[4]];
        let offset = (g % TILE) * n;
        let pat_row = &mut tile[offset..offset + n];

        #[cfg(all(target_arch = "wasm32", target_feature = "simd128"))]
        {
            let simd_end = n & !15;
            let mut a = 0usize;
            unsafe {
                while a < simd_end {
                    pattern_x16_simd(
                        &gw,
                        t_col0.as_ptr().add(a),
                        t_col1.as_ptr().add(a),
                        t_col2.as_ptr().add(a),
                        t_col3.as_ptr().add(a),
                        t_col4.as_ptr().add(a),
                        pat_row.as_mut_ptr().add(a),
                    );
                    a += 16;
                }
            }
            for idx in simd_end..n {
                pat_row[idx] = pattern_fast(&gw, &target_words[idx]);
            }
        }
        #[cfg(not(all(target_arch = "wasm32", target_feature = "simd128")))]
        {
            for a in 0..n {
                pat_row[a] = pattern_fast(&gw, &target_words[a]);
            }
        }

        // Compute root 1-ply rank right here while `pat_row` is hot in L1 cache (eliminates 31M second pass!)
        if n > 0 {
            for &p in pat_row.iter() {
                unsafe {
                    *counts.get_unchecked_mut(p as usize) += 1;
                }
            }
            let sol = counts[SOLVED as usize] as u32;
            counts[SOLVED as usize] = 0;
            let (m, excess) = summarize_and_clear_counts(&mut counts);
            if m + sol > 1 || sol > 0 {
                let bound = if obj == OBJ_L1 {
                    k3 - 2 * sol - m + excess
                } else {
                    sol * sq1 + (k_u32 - sol) * sq2_next - m * bonus_next + excess * excess_mult_l2
                };
                ranked.push((bound, g as u16));
            }
        }
        if (g + 1) % TILE == 0 || g + 1 == ng {
            let first = g - g % TILE;
            for a in 0..n {
                let dst = &mut pat_t[a * ng + first..a * ng + g + 1];
                for (i, p) in dst.iter_mut().enumerate() {
                    *p = tile[i * n + a];
                }
            }
        }
    }
    ranked.sort_unstable();

    let zob: Vec<u128> = (0..n)
        .map(|a| word_zobrist(&targets[a * 5..a * 5 + 5]))
        .collect();
    let guess_packed: Vec<u32> = (0..ng)
        .map(|g| pack_word(&guesses[g * 5..g * 5 + 5]))
        .collect();
    let mut packed_to_guess = HashMap::with_capacity_and_hasher(ng, Default::default());
    for (idx, &pw) in guess_packed.iter().enumerate() {
        packed_to_guess.insert(pw, idx as u16);
    }

    let mut guess_to_ranked = vec![u32::MAX; ng];
    for (pos, &(_, g)) in ranked.iter().enumerate() {
        guess_to_ranked[g as usize] = pos as u32;
    }

    let letter_bits = |g_idx: usize| -> u32 {
        let mut m = 0u32;
        for i in 0..5 {
            let c = guesses[g_idx * 5 + i].wrapping_sub(b'A');
            if c < 26 {
                m |= 1u32 << c;
            }
        }
        m
    };
    let p0 = ranked.first().map_or(0u16, |&(_, g)| g);
    let m0 = if ng > 0 { letter_bits(p0 as usize) } else { 0 };
    let mut p1 = ranked.get(1).map_or(p0, |&(_, g)| g);
    for &(_, g) in ranked.iter().take(512) {
        if (letter_bits(g as usize) & m0) == 0 {
            p1 = g;
            break;
        }
    }
    let m01 = m0 | (if ng > 0 { letter_bits(p1 as usize) } else { 0 });
    let mut p2 = ranked.get(2).map_or(p1, |&(_, g)| g);
    for &(_, g) in ranked.iter().take(1024) {
        if (letter_bits(g as usize) & m01) == 0 {
            p2 = g;
            break;
        }
    }
    let probe_guesses = [p0, p1, p2];

    dealloc(targets_ptr as *mut u8, n * 5);
    dealloc(guesses_ptr as *mut u8, ng * 5);
    dealloc(target_guess_ptr as *mut u8, n * 4);

    Box::into_raw(Box::new(Tables {
        n,
        ng,
        obj,
        prior,
        pat_t,
        target_guess,
        zob,
        guess_packed,
        packed_to_guess,
        all: (0..n as u16).collect(),
        ranked,
        guess_to_ranked,
        probe_guesses,
        cache: cache_ref,
        owns_cache,
    }))
}

#[no_mangle]
pub extern "C" fn build_tables(
    n: usize,
    ng: usize,
    targets: *const u8,
    guesses: *const u8,
    target_guess: *const u32,
    obj: u32,
    prior: u32,
) -> *const Tables {
    build_tables_with_cache(n, ng, targets, guesses, target_guess, obj, prior, core::ptr::null())
}

#[no_mangle]
pub extern "C" fn free_tables(t: *mut Tables) {
    if !t.is_null() {
        unsafe {
            let boxed = Box::from_raw(t);
            if boxed.owns_cache {
                drop(Box::from_raw(boxed.cache as *const SharedCache as *mut SharedCache));
            }
        }
    }
}

#[no_mangle]
pub extern "C" fn free_worker(w: *mut State) {
    if !w.is_null() {
        unsafe {
            drop(Box::from_raw(w));
        }
    }
}

#[no_mangle]
pub extern "C" fn table_delta_count(t: *const Tables) -> u32 {
    if t.is_null() {
        0
    } else {
        unsafe { (*t).cache.delta_len.load(Ordering::Relaxed) }
    }
}

#[no_mangle]
pub extern "C" fn load_table_cache(t: *const Tables, ptr: *mut u8, byte_len: usize) -> u32 {
    if ptr.is_null() || byte_len < 24 {
        dealloc(ptr, byte_len);
        return 0;
    }
    let bytes = unsafe { std::slice::from_raw_parts(ptr, byte_len) };
    let loaded = unsafe { (&(*t).cache).load_bytes(bytes) };
    dealloc(ptr, byte_len);
    loaded
}

#[no_mangle]
pub extern "C" fn export_table_delta(t: *const Tables) -> usize {
    unsafe { (&(*t).cache).export_all_deltas().1 }
}

#[no_mangle]
pub extern "C" fn export_table_ptr(t: *const Tables) -> *const u8 {
    unsafe { (*(&(*t).cache).export_buf.get()).as_ptr() }
}

#[no_mangle]
pub extern "C" fn table_count(t: *const Tables) -> u32 {
    unsafe { (*t).ranked.len() as u32 }
}

#[no_mangle]
pub extern "C" fn ranked_pos_of_guess(t: *const Tables, g: usize) -> u32 {
    unsafe { (&(*t).guess_to_ranked).get(g).copied().unwrap_or(u32::MAX) }
}

#[no_mangle]
pub extern "C" fn ranked_guess_at(t: *const Tables, i: usize) -> u32 {
    unsafe { (&(*t).ranked).get(i).map_or(u32::MAX, |&(_, g)| g as u32) }
}

#[no_mangle]
pub extern "C" fn new_worker(t: *const Tables) -> *mut State {
    Box::leak(Box::new(State::new(unsafe { &*t })))
}

#[no_mangle]
pub extern "C" fn out_ptr(w: *const State) -> *const u32 {
    unsafe { (*w).out.as_ptr() }
}

#[no_mangle]
pub extern "C" fn bucket_depths_ptr(w: *const State) -> *const u8 {
    unsafe { (*w).bucket_depths.as_ptr() }
}

fn write_result_out(st: &mut State, g: usize, obj_val: u32) {
    let mut hist = [0u32; MAX_HIST];
    let all = &st.t.all;
    st.bucket_depths.fill(1); // An unused branch ends immediately after the opener.
    st.histogram(all, g, 0, &mut hist);
    let len = hist.iter().rposition(|&c| c > 0).map_or(0, |d| d + 1);
    let mut l1_total = 0u32;
    for (d, &c) in hist[..len].iter().enumerate() {
        l1_total += (d as u32) * c;
    }
    st.out[1] = obj_val;
    st.out[2] = l1_total;
    st.out[3] = len as u32;
    st.out[4] = st.hits;
    st.out[5] = st.misses;
    st.out[6..6 + MAX_HIST].copy_from_slice(&hist);
}

/// Evaluate the i-th first guess (in `(bound, g)` order) against `(cutoff, cutoff_g)`.
/// Returns 0 if exhausted, 1 if pruned, 2 if accepted.
/// Output buffer: `[guess, obj_val, l1_total, hist_len, hits, misses, hist...]`.
#[no_mangle]
pub extern "C" fn eval(w: *mut State, i: usize, cutoff: u32, cutoff_g: u32) -> u32 {
    let st = unsafe { &mut *w };
    let cutoff = cutoff.min(INF);
    let (b, g) = st.t.ranked[i];
    let g_u32 = g as u32;
    let beta = if cutoff < INF && g_u32 < cutoff_g {
        cutoff + 1
    } else {
        cutoff
    };
    st.hits = 0;
    st.misses = 0;
    st.out[0] = g_u32;
    if b >= beta {
        st.out[4] = 0;
        st.out[5] = 0;
        return 0;
    }
    let all = &st.t.all;
    let prior = st.t.prior;
    let v = st.eval_guess(all, g as usize, b, beta, prior, 0);
    st.out[4] = st.hits;
    st.out[5] = st.misses;
    if v >= beta {
        return 1;
    }
    write_result_out(st, g as usize, v);
    2
}

/// Evaluate ANY specific guess index `g` exactly (even if it does NOT split `all`!).
/// Used for lazy per-page alphabetical browsing across all ~12,930 valid guesses.
#[no_mangle]
pub extern "C" fn eval_guess_id(w: *mut State, g: usize) -> u32 {
    let st = unsafe { &mut *w };
    st.hits = 0;
    st.misses = 0;
    st.out[0] = g as u32;
    let all = &st.t.all;
    let prior = st.t.prior;
    let pos = st.t.guess_to_ranked[g];
    if pos != u32::MAX {
        let (b, _) = st.t.ranked[pos as usize];
        let v = st.eval_guess(all, g, b, INF, prior, 0);
        write_result_out(st, g, v);
        2
    } else {
        // Non-splitting guess (leaves all `n` answers unchanged, costing +1 wasted guess):
        let next_t = prior + 1;
        let sub_val = st.solve(all, INF, next_t, 0);
        let obj_val = if st.t.obj == OBJ_L1 {
            sub_val + st.t.n as u32
        } else {
            sub_val
        };
        write_result_out(st, g, obj_val);
        2
    }
}

/// Inspect guess `g`'s root partition: immediately accumulates all trivial buckets (`SOLVED` and `c <= 2`)
/// into `[g, base_obj, base_l1, hist_len, num_buckets, 0, hist[0..16], pat_0, pat_1, ...]` (sorted largest bucket first)
/// so the caller can fan out `pat_0..pat_{num_buckets-1}` across ALL CPU cores in parallel!
#[no_mangle]
pub extern "C" fn split_guess_buckets(w: *mut State, g: usize) -> u32 {
    let st = unsafe { &mut *w };
    let n = st.t.n;
    let prior = st.t.prior;
    let obj = st.t.obj;
    let row = st.row(g);
    let mut counts = [0u16; 243];
    for &p in row {
        counts[p as usize] += 1;
    }

    let mut hist = [0u32; MAX_HIST];
    let mut base_obj = 0u32;
    let mut heavy: Vec<(u16, u8)> = Vec::new();
    for p in 0..243usize {
        let c = counts[p];
        if c == 0 {
            continue;
        }
        if p == SOLVED as usize {
            hist[1] += c as u32;
            base_obj += if obj == OBJ_L1 {
                c as u32
            } else {
                (c as u32) * sq(prior + 1)
            };
        } else if c == 1 {
            hist[2] += 1;
            base_obj += if obj == OBJ_L1 { 2 } else { sq(prior + 2) };
        } else if c == 2 {
            hist[2] += 1;
            hist[3] += 1;
            base_obj += if obj == OBJ_L1 {
                5
            } else {
                sq(prior + 2) + sq(prior + 3)
            };
        } else {
            heavy.push((c, p as u8));
        }
    }
    heavy.sort_unstable_by(|a, b| b.0.cmp(&a.0));

    let len = hist.iter().rposition(|&c| c > 0).map_or(0, |d| d + 1);
    let mut base_l1 = 0u32;
    for (d, &c) in hist[..len].iter().enumerate() {
        base_l1 += (d as u32) * c;
    }

    st.out[0] = g as u32;
    st.out[1] = base_obj;
    st.out[2] = base_l1;
    st.out[3] = len as u32;
    st.out[4] = heavy.len() as u32;
    st.out[5] = n as u32;
    st.out[6..6 + MAX_HIST].copy_from_slice(&hist);
    for (idx, &(_, pat_code)) in heavy.iter().enumerate() {
        st.out[6 + MAX_HIST + idx] = pat_code as u32;
    }
    heavy.len() as u32
}

/// Look up the exact optimal guess and reconstruct its exact histogram directly from closed-form (`n <= 4`)
/// or the persistent subtree cache (`SharedCache` / `local_l1`) WITHOUT running a full root search.
/// Returns `2` on an exact hit (populating `out`: `[best_g, obj_val, l1_total, hist_len, hits, misses, hist...]`),
/// or `0` if the current position is not yet solved in the subtree cache.
#[no_mangle]
pub extern "C" fn lookup_position_best(w: *mut State) -> u32 {
    let st = unsafe { &mut *w };
    let n = st.t.n;
    if n == 0 {
        return 0;
    }
    st.hits = 0;
    st.misses = 0;
    let prior = st.t.prior;
    let obj = st.t.obj;
    if n == 1 {
        let best_g = st.t.target_guess[0] as usize;
        let v = if obj == OBJ_L1 { 1 } else { sq(prior + 1) };
        st.out[0] = best_g as u32;
        write_result_out(st, best_g, v);
        return 2;
    }
    if n == 2 {
        let best_g = (st.t.target_guess[0].min(st.t.target_guess[1])) as usize;
        let v = lb(2, prior, obj);
        st.out[0] = best_g as u32;
        write_result_out(st, best_g, v);
        return 2;
    }
    if n == 3 {
        let (v3, best_g) = st.exact_k3(0, 1, 2, prior, true);
        st.out[0] = best_g as u32;
        write_result_out(st, best_g as usize, v3);
        return 2;
    }
    if n == 4 {
        if let Some((v4, best_g)) = st.try_exact_k4(0, 1, 2, 3, prior, true) {
            st.out[0] = best_g as u32;
            write_result_out(st, best_g as usize, v4);
            return 2;
        }
    }
    let h = st.key(&st.t.all, prior);
    if let Some(e) = st.local_l1.get(&h).copied().or_else(|| st.t.cache.get(h)) {
        if e.is_exact() {
            let all = &st.t.all;
            let best_g = st.canonical_best_g(all, prior);
            st.hits = 1;
            st.out[0] = best_g as u32;
            write_result_out(st, best_g, e.value);
            return 2;
        }
    }
    0
}

fn solve_bucket_into_out(st: &mut State, tag: u32, grp: &[u16], is_solved: bool) -> u32 {
    let c = grp.len();
    let prior = st.t.prior;
    let next_t = prior + 1;
    let mut hist = [0u32; MAX_HIST];
    let bucket_obj: u32;

    if c == 0 {
        bucket_obj = 0;
    } else if is_solved {
        hist[1] = c as u32;
        bucket_obj = if st.t.obj == OBJ_L1 {
            c as u32
        } else {
            (c as u32) * sq(prior + 1)
        };
    } else if c == 1 {
        hist[2] = 1;
        bucket_obj = if st.t.obj == OBJ_L1 { 2 } else { sq(prior + 2) };
    } else if c == 2 {
        hist[2] = 1;
        hist[3] = 1;
        bucket_obj = if st.t.obj == OBJ_L1 {
            5
        } else {
            sq(prior + 2) + sq(prior + 3)
        };
    } else {
        let sub_val = st.solve(grp, INF, next_t, 0);
        let best_g = st.canonical_best_g(grp, next_t);
        st.histogram(grp, best_g, 1, &mut hist);
        bucket_obj = if st.t.obj == OBJ_L1 {
            sub_val + c as u32
        } else {
            sub_val
        };
    }

    let len = hist.iter().rposition(|&cnt| cnt > 0).map_or(0, |d| d + 1);
    let mut bucket_l1 = 0u32;
    for (d, &cnt) in hist[..len].iter().enumerate() {
        bucket_l1 += (d as u32) * cnt;
    }

    st.out[0] = tag;
    st.out[1] = bucket_obj;
    st.out[2] = bucket_l1;
    st.out[3] = len as u32;
    st.out[4] = st.hits;
    st.out[5] = st.misses;
    st.out[6..6 + MAX_HIST].copy_from_slice(&hist);
    2
}

/// Solve a single bucket `pat_code` (`c >= 3`) of root guess `g` and write its contribution to `out`:
/// `[pat_code, bucket_obj, bucket_l1, hist_len, hits, misses, hist[0..16]]`.
#[no_mangle]
pub extern "C" fn eval_guess_bucket(w: *mut State, g: usize, pat_code: u32) -> u32 {
    eval_guess_bucket_impl(w, g, pat_code)
}

impl State {
    /// Walk the canonical optimal decision tree below `set` (already guessed into at `cum_t`)
    /// and append every k >= 5 node as a 24-byte canonical cache record.
    fn export_tree_rec(&mut self, set: &[u16], cum_t: u32) {
        if set.len() < 5 {
            return;
        }
        let g = self.canonical_best_g(set, cum_t);
        let h = self.key(set, cum_t);
        if self.tree_seen.insert(h) {
            if let Some(e) = self.local_l1.get(&h).copied().or_else(|| self.t.cache.get(h)) {
                if e.is_canonical() {
                    self.tree_buf.extend_from_slice(&h.to_le_bytes());
                    self.tree_buf.extend_from_slice(&e.value.to_le_bytes());
                    self.tree_buf.extend_from_slice(&e.meta.to_le_bytes());
                }
            }
        }
        for (p, grp) in self.partition_alloc(set, g) {
            if p != SOLVED {
                self.export_tree_rec(&grp, cum_t + 1);
            }
        }
    }
}

/// Append the canonical decision tree of root guess `g` (over all answers) to the worker's tree buffer.
/// Returns the buffer length in bytes; read it via `tree_buf_ptr`.
#[no_mangle]
pub extern "C" fn export_decision_tree(w: *mut State, g: usize) -> usize {
    let st = unsafe { &mut *w };
    let prior = st.t.prior;
    let all = st.t.all.clone();
    for (p, grp) in st.partition_alloc(&all, g) {
        if p != SOLVED {
            st.export_tree_rec(&grp, prior + 1);
        }
    }
    st.tree_buf.len()
}

#[no_mangle]
pub extern "C" fn tree_buf_ptr(w: *const State) -> *const u8 {
    unsafe { (*w).tree_buf.as_ptr() }
}

fn eval_guess_bucket_impl(w: *mut State, g: usize, pat_code: u32) -> u32 {
    let st = unsafe { &mut *w };
    st.hits = 0;
    st.misses = 0;
    let p_target = pat_code as u8;
    let row = st.row(g);
    let mut grp: Vec<u16> = Vec::new();
    for (a, &p) in row.enumerate() {
        if p == p_target {
            grp.push(a as u16);
        }
    }
    solve_bucket_into_out(st, pat_code, &grp, p_target == SOLVED)
}

/// Solve an arbitrary subset `subset_ptr[0..len]` of answer indices as a child bucket of a root guess
/// (used for lazy single-bucket delta updates when words are added/removed, and deduplicated Turn-1 precomputation).
/// Caller retains ownership of `subset_ptr` so a single scratch buffer can be reused across calls.
#[no_mangle]
pub extern "C" fn eval_subset_bucket(
    w: *mut State,
    subset_ptr: *const u16,
    len: usize,
    is_solved: u32,
) -> u32 {
    let st = unsafe { &mut *w };
    st.hits = 0;
    st.misses = 0;
    let grp = if len == 0 || subset_ptr.is_null() {
        &[][..]
    } else {
        unsafe { std::slice::from_raw_parts(subset_ptr, len) }
    };
    solve_bucket_into_out(st, len as u32, grp, is_solved != 0)
}
