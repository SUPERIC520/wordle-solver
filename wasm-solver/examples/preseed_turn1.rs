use std::collections::HashMap;
use std::fs;
use std::path::Path;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;
use std::time::Instant;

#[path = "../src/lib.rs"]
mod solver;

fn alpha_cmp(a: &str, b: &str) -> std::cmp::Ordering {
    a.cmp(b)
}

#[inline]
fn pattern_code(g: &[u8; 5], t: &[u8; 5]) -> u8 {
    let (mut g0, mut g1, mut g2, mut g3, mut g4) = (g[0], g[1], g[2], g[3], g[4]);
    let (mut t0, mut t1, mut t2, mut t3, mut t4) = (t[0], t[1], t[2], t[3], t[4]);
    let (mut p0, mut p1, mut p2, mut p3, mut p4) = (0u8, 0u8, 0u8, 0u8, 0u8);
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

#[inline]
fn splitmix64(mut z: u64) -> u64 {
    z = z.wrapping_add(0x9E37_79B9_7F4A_7C15);
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

#[inline]
fn word_hash128(w: &[u8; 5]) -> u128 {
    let raw: u64 = (w[0] as u64)
        | ((w[1] as u64) << 8)
        | ((w[2] as u64) << 16)
        | ((w[3] as u64) << 24)
        | ((w[4] as u64) << 32);
    let lo = splitmix64(raw ^ 0x9E37_79B9_7F4A_7C15);
    let hi = splitmix64(raw.wrapping_mul(0xBF58_476D_1CE4_E5B9) ^ 0x94D0_49BB_1331_11EB);
    ((hi as u128) << 64) | (lo as u128)
}

fn load_dictionary(base_dir: &Path) -> (Vec<String>, Vec<String>) {
    let ans_raw = fs::read_to_string(base_dir.join("wordle-valid-answers.txt")).expect("answers");
    let mut answers: Vec<String> = ans_raw
        .split_whitespace()
        .map(|s| s.trim().to_uppercase())
        .filter(|w| w.len() == 5 && w.bytes().all(|b| b.is_ascii_alphabetic()))
        .collect();
    answers.sort_by(|a, b| alpha_cmp(a, b));
    answers.dedup();

    let g_raw = fs::read_to_string(base_dir.join("wordle-valid-guesses.txt")).expect("guesses");
    let guesses_extra: Vec<String> = g_raw
        .split_whitespace()
        .map(|s| s.trim().to_uppercase())
        .filter(|w| w.len() == 5 && w.bytes().all(|b| b.is_ascii_alphabetic()))
        .collect();

    let mut freq_map: HashMap<String, i64> = HashMap::new();
    if let Ok(f_raw) = fs::read_to_string(base_dir.join("wordle-word-frequencies.txt")) {
        for line in f_raw.lines() {
            let mut parts = line.split_whitespace();
            if let (Some(w), Some(v)) = (parts.next(), parts.next()) {
                if let Ok(fv) = v.parse::<f64>() {
                    // Exact 24-bit fixed-point integer matching build.py (`round(fv * 100000)`)
                    let q = (fv * 100000.0).round() as i64;
                    freq_map.insert(w.to_uppercase(), q.clamp(0, 0xFFFFFF));
                }
            }
        }
    }

    let mut union_words = answers.clone();
    union_words.extend(guesses_extra);
    union_words.sort();
    union_words.dedup();

    // Exact same `commonCmp` order as JS `fullDictionary`: descending integer frequency, then alphabetical!
    union_words.sort_by(|a, b| {
        let fa = *freq_map.get(a).unwrap_or(&200_000);
        let fb = *freq_map.get(b).unwrap_or(&200_000);
        fb.cmp(&fa).then_with(|| a.cmp(b))
    });

    (answers, union_words)
}

fn to_flat_bytes(words: &[String]) -> Vec<u8> {
    let mut out = Vec::with_capacity(words.len() * 5);
    for w in words {
        out.extend_from_slice(w.as_bytes());
    }
    out
}

#[derive(Clone, Copy, Default)]
struct BucketRes {
    obj_val: u32,
    l1_total: u32,
    hist8: [u16; 8],
    max_d: usize,
}

fn precompute_obj(
    obj: u32,
    answers: &[String],
    full_dict: &[String],
    seed_cache_bytes: &[u8],
    out_turn1_path: &Path,
) -> (Vec<u8>, String) {
    let t0 = Instant::now();
    let n = answers.len();
    let ng = full_dict.len();
    let dict_idx: HashMap<&str, u32> = full_dict
        .iter()
        .enumerate()
        .map(|(i, w)| (w.as_str(), i as u32))
        .collect();
    let target_guess: Vec<u32> = answers.iter().map(|w| dict_idx[w.as_str()]).collect();

    let ans_arr: Vec<[u8; 5]> = answers.iter().map(|w| w.as_bytes().try_into().unwrap()).collect();
    let dict_arr: Vec<[u8; 5]> = full_dict.iter().map(|w| w.as_bytes().try_into().unwrap()).collect();
    let ans_zob: Vec<u128> = ans_arr.iter().map(word_hash128).collect();

    // Deduplicate all root buckets (c >= 3, p != 242) across all 12,930 Turn-1 guesses!
    let mut unique_map: HashMap<u128, u32> = HashMap::with_capacity(262_144);
    let mut unique_subsets: Vec<Vec<u16>> = Vec::with_capacity(200_000);
    let mut base_obj = vec![0u32; ng];
    let mut base_l1 = vec![0u32; ng];
    let mut base_hist = vec![[0u16; 8]; ng];
    let mut guess_buckets: Vec<Vec<u32>> = vec![Vec::new(); ng];
    let mut total_heavy_refs = 0usize;

    for g in 0..ng {
        let gw = &dict_arr[g];
        let mut counts = [0u16; 243];
        let mut pat_row = vec![0u8; n];
        for a in 0..n {
            let p = pattern_code(gw, &ans_arr[a]);
            pat_row[a] = p;
            counts[p as usize] += 1;
        }
        let mut starts = [0u16; 243];
        let mut heavy_total = 0u16;
        for p in 0..243usize {
            let c = counts[p];
            if c == 0 {
                continue;
            }
            if p == 242 {
                base_hist[g][0] += c;
                base_l1[g] += c as u32;
                base_obj[g] += c as u32; // prior = 0 -> 1^2 = 1
            } else if c == 1 {
                base_hist[g][1] += 1;
                base_l1[g] += 2;
                base_obj[g] += if obj == 0 { 2 } else { 4 };
            } else if c == 2 {
                base_hist[g][1] += 1;
                base_hist[g][2] += 1;
                base_l1[g] += 5;
                base_obj[g] += if obj == 0 { 5 } else { 13 };
            } else {
                starts[p] = heavy_total;
                heavy_total += c;
            }
        }
        if heavy_total > 0 {
            let mut cursor = starts;
            let mut flat = vec![0u16; heavy_total as usize];
            for a in 0..n {
                let p = pat_row[a] as usize;
                if p != 242 && counts[p] >= 3 {
                    let pos = cursor[p] as usize;
                    flat[pos] = a as u16;
                    cursor[p] += 1;
                }
            }
            for p in 0..242usize {
                let c = counts[p];
                if c >= 3 {
                    let st = starts[p] as usize;
                    let grp = &flat[st..st + c as usize];
                    let zk = grp.iter().fold(0u128, |acc, &a| acc ^ ans_zob[a as usize]);
                    let uid = if let Some(&existing) = unique_map.get(&zk) {
                        debug_assert_eq!(unique_subsets[existing as usize].as_slice(), grp);
                        existing
                    } else {
                        let id = unique_subsets.len() as u32;
                        unique_subsets.push(grp.to_vec());
                        unique_map.insert(zk, id);
                        id
                    };
                    guess_buckets[g].push(uid);
                    total_heavy_refs += 1;
                }
            }
        }
    }

    let num_unique = unique_subsets.len();
    // Phase 1: small subsets (|S| <= 96) ascending to warm SharedCache fast (< 25s).
    // Phase 2: large subsets (|S| > 96) DESCENDING (Longest-Processing-Time-First) so zero tail stragglers occur
    //          and large subtrees populate SharedCache for medium subsets!
    let mut solve_order: Vec<u32> = (0..num_unique as u32).collect();
    solve_order.sort_by_key(|&uid| {
        let len = unique_subsets[uid as usize].len();
        if len <= 96 {
            (0usize, len)
        } else {
            (1usize, usize::MAX - len)
        }
    });

    let cache = solver::new_cache();
    solver::set_cache_track_deltas(cache, 0);
    if !seed_cache_bytes.is_empty() {
        let p = solver::alloc(seed_cache_bytes.len());
        unsafe {
            std::ptr::copy_nonoverlapping(seed_cache_bytes.as_ptr(), p, seed_cache_bytes.len());
        }
        solver::load_cache(cache, p, seed_cache_bytes.len());
    }

    let ans_bytes = to_flat_bytes(answers);
    let dict_bytes = to_flat_bytes(full_dict);
    let p_ans = solver::alloc(ans_bytes.len());
    let p_dict = solver::alloc(dict_bytes.len());
    let p_tg = solver::alloc(target_guess.len() * 4) as *mut u32;
    unsafe {
        std::ptr::copy_nonoverlapping(ans_bytes.as_ptr(), p_ans, ans_bytes.len());
        std::ptr::copy_nonoverlapping(dict_bytes.as_ptr(), p_dict, dict_bytes.len());
        std::ptr::copy_nonoverlapping(target_guess.as_ptr(), p_tg, target_guess.len());
    }
    let tables = solver::build_tables_with_cache(n, ng, p_ans, p_dict, p_tg, obj, 0, cache);

    if std::env::args().any(|a| a == "--bench") {
        let worker = solver::new_worker(tables);
        for target_sz in [150usize, 300, 600, 1000, 1477] {
            if let Some(grp) = unique_subsets.iter().find(|s| s.len() >= target_sz) {
                let tb = Instant::now();
                solver::eval_subset_bucket(worker, grp.as_ptr(), grp.len(), 0);
                let out_s = unsafe { std::slice::from_raw_parts(solver::out_ptr(worker), 22) };
                println!(
                    "  [bench obj={}] |S|={} -> obj={}, l1={} in {:.3}s (hits={}, misses={})",
                    obj,
                    grp.len(),
                    out_s[1],
                    out_s[2],
                    tb.elapsed().as_secs_f64(),
                    out_s[4],
                    out_s[5]
                );
            }
        }
        solver::free_worker(worker);
        solver::free_tables(tables as *mut solver::Tables);
        return (Vec::new(), String::new());
    }

    let threads = std::thread::available_parallelism()
        .map(|p| p.get())
        .unwrap_or(8);
    println!(
        "[obj={}] Deduplicated {} heavy root buckets across {} guesses -> {} unique subsets ({:.1}% saved). Solving on {} threads...",
        obj,
        total_heavy_refs,
        ng,
        num_unique,
        100.0 * (1.0 - num_unique as f64 / total_heavy_refs.max(1) as f64),
        threads
    );

    let next_idx = AtomicUsize::new(0);
    let done_cnt = AtomicUsize::new(0);
    let results: Vec<Mutex<BucketRes>> = (0..num_unique)
        .map(|_| Mutex::new(BucketRes::default()))
        .collect();
    let tables_addr = tables as usize;

    std::thread::scope(|s| {
        for _ in 0..threads {
            let order_ref = &solve_order;
            let subsets_ref = &unique_subsets;
            let next_ref = &next_idx;
            let done_ref = &done_cnt;
            let res_ref = &results;
            s.spawn(move || {
                let t_ptr = tables_addr as *const solver::Tables;
                let worker = solver::new_worker(t_ptr);
                loop {
                    let idx = next_ref.fetch_add(1, Ordering::Relaxed);
                    if idx >= num_unique {
                        break;
                    }
                    let uid = order_ref[idx] as usize;
                    let grp = &subsets_ref[uid];
                    solver::eval_subset_bucket(worker, grp.as_ptr(), grp.len(), 0);
                    let out_slice =
                        unsafe { std::slice::from_raw_parts(solver::out_ptr(worker), 22) };
                    let b_obj = out_slice[1];
                    let b_l1 = out_slice[2];
                    let hist_len = out_slice[3] as usize;
                    let mut h8 = [0u16; 8];
                    let mut max_d = 0usize;
                    for d in 1..hist_len {
                        let c = out_slice[6 + d] as u16;
                        if c > 0 {
                            max_d = d;
                            if d <= 8 {
                                h8[d - 1] = c;
                            } else {
                                h8[7] = h8[7].saturating_add(c);
                            }
                        }
                    }
                    *res_ref[uid].lock().unwrap() = BucketRes {
                        obj_val: b_obj,
                        l1_total: b_l1,
                        hist8: h8,
                        max_d,
                    };

                    let d_now = done_ref.fetch_add(1, Ordering::Relaxed) + 1;
                    let step = if d_now < 400_000 { 40_000 } else { 5_000 };
                    if d_now % step == 0 || d_now == num_unique {
                        let cur_sz = grp.len();
                        println!(
                            "  [obj={}] {}/{} unique subsets ({:.1}%, |S|={}) in {:.1}s",
                            obj,
                            d_now,
                            num_unique,
                            100.0 * d_now as f64 / num_unique as f64,
                            cur_sz,
                            t0.elapsed().as_secs_f64()
                        );
                    }
                }
                solver::free_worker(worker);
            });
        }
    });

    let unlocked: Vec<BucketRes> = results.into_iter().map(|m| m.into_inner().unwrap()).collect();
    let mut global_max_d = 0usize;
    let mut out_bytes = Vec::with_capacity(ng * 24);
    let mut summary: Vec<(u32, u32, usize, [u16; 8])> = Vec::with_capacity(ng);

    for g in 0..ng {
        let mut obj_val = base_obj[g];
        let mut l1_tot = base_l1[g];
        let mut h8 = base_hist[g];
        for &uid in &guess_buckets[g] {
            let br = &unlocked[uid as usize];
            obj_val += br.obj_val;
            l1_tot += br.l1_total;
            if br.max_d > global_max_d {
                global_max_d = br.max_d;
            }
            for d in 0..8 {
                h8[d] += br.hist8[d];
            }
        }

        // Exact integer invariants check (zero drift, 100% lossless!)
        let sum_n: u32 = h8.iter().map(|&c| c as u32).sum();
        assert_eq!(sum_n, n as u32, "Histogram sum mismatch for {}", full_dict[g]);
        if global_max_d <= 8 {
            let check_l1: u32 = h8
                .iter()
                .enumerate()
                .map(|(i, &c)| ((i as u32) + 1) * (c as u32))
                .sum();
            assert_eq!(check_l1, l1_tot, "L1 sum mismatch for {}", full_dict[g]);
            if obj == 0 {
                assert_eq!(obj_val, l1_tot, "L1 obj mismatch for {}", full_dict[g]);
            } else {
                let check_l2: u32 = h8
                    .iter()
                    .enumerate()
                    .map(|(i, &c)| {
                        let d = (i as u32) + 1;
                        d * d * (c as u32)
                    })
                    .sum();
                assert_eq!(check_l2, obj_val, "L2 sum mismatch for {}", full_dict[g]);
            }
        }

        let mut rec = [0u8; 24];
        rec[0..4].copy_from_slice(&obj_val.to_le_bytes());
        rec[4..8].copy_from_slice(&l1_tot.to_le_bytes());
        for d in 0..8 {
            rec[8 + d * 2..10 + d * 2].copy_from_slice(&h8[d].to_le_bytes());
        }
        out_bytes.extend_from_slice(&rec);
        summary.push((obj_val, l1_tot, g, h8));
    }

    summary.sort_by_key(|&(ov, l1, g, _)| (ov, l1, g));
    println!(
        "[obj={}] Global max depth across all {} openers = {} (<=8 lossless: {}). Top 5:",
        obj,
        ng,
        global_max_d,
        global_max_d <= 8
    );
    for &(ov, l1, g, h8) in summary.iter().take(5) {
        println!(
            "    {} -> obj={}, l1={}, hist={:?}",
            full_dict[g], ov, l1, h8
        );
    }
    if let Some(&(ov, l1, g, h8)) = summary.last() {
        println!(
            "  Worst opener: {} -> obj={}, l1={}, hist={:?}",
            full_dict[g], ov, l1, h8
        );
    }

    fs::write(out_turn1_path, &out_bytes).expect("write turn1 bin");
    println!(
        "[obj={}] Wrote {} ({} bytes) in {:.2}s!",
        obj,
        out_turn1_path.display(),
        out_bytes.len(),
        t0.elapsed().as_secs_f64()
    );

    // Canonical decision trees for the top-20 openers (baked into the HTML for instant Guess 2+).
    let worker = solver::new_worker(tables);
    let mut tree_len = 0usize;
    for &(_, _, g, _) in summary.iter().take(20) {
        tree_len = solver::export_decision_tree(worker, g);
    }
    let tree_bytes =
        unsafe { std::slice::from_raw_parts(solver::tree_buf_ptr(worker), tree_len).to_vec() };
    solver::free_worker(worker);
    println!(
        "[obj={}] Exported {} canonical top-20 decision-tree nodes.",
        obj,
        tree_bytes.len() / 24
    );

    let mut top_json = Vec::new();
    for &(ov, l1, g, h8) in summary.iter().take(20) {
        let last = h8.iter().rposition(|&c| c > 0).map_or(0, |i| i + 1);
        let mut hist = vec![0u32];
        hist.extend(h8[..last].iter().map(|&c| c as u32));
        let hist_s: Vec<String> = hist.iter().map(|v| v.to_string()).collect();
        top_json.push(format!(
            "{{\"word\":\"{}\",\"g\":{},\"objVal\":{},\"total\":{},\"hist\":[{}]}}",
            full_dict[g],
            g,
            ov,
            l1,
            hist_s.join(",")
        ));
    }
    let threads_used = std::thread::available_parallelism().map(|p| p.get()).unwrap_or(8);
    let opening_json = format!(
        "{{\"total\":{},\"elapsed_secs\":{:.3},\"threads\":{},\"n\":{},\"top\":[{}]}}",
        ng,
        t0.elapsed().as_secs_f64(),
        threads_used,
        n,
        top_json.join(",")
    );

    solver::free_tables(tables as *mut solver::Tables);
    (tree_bytes, opening_json)
}

fn merge_tree_file(path: &Path, fresh: &[u8]) {
    let mut map: HashMap<[u8; 16], [u8; 8]> = HashMap::new();
    let mut order: Vec<[u8; 16]> = Vec::new();
    let old = fs::read(path).unwrap_or_default();
    for chunk in old.chunks_exact(24).chain(fresh.chunks_exact(24)) {
        let k: [u8; 16] = chunk[0..16].try_into().unwrap();
        let v: [u8; 8] = chunk[16..24].try_into().unwrap();
        if map.insert(k, v).is_none() {
            order.push(k);
        }
    }
    let mut out = Vec::with_capacity(order.len() * 24);
    for k in &order {
        out.extend_from_slice(k);
        out.extend_from_slice(&map[k]);
    }
    fs::write(path, &out).expect("write tree bin");
    println!("Merged canonical nodes into {} ({} nodes).", path.display(), order.len());
}

fn main() {
    let base_dir = Path::new(env!("CARGO_MANIFEST_DIR")).parent().unwrap();
    let (answers, full_dict) = load_dictionary(base_dir);
    println!(
        "Loaded {} answers, {} total dictionary words.",
        answers.len(),
        full_dict.len()
    );

    let pre1 = fs::read(base_dir.join("preseeded-exact-tree.bin")).unwrap_or_default();
    let pre2 = fs::read(base_dir.join("preseeded-exact-tree-l2.bin")).unwrap_or_default();

    let marker = base_dir.join("preseeded-turn1-version.txt");
    let canon_ok = fs::read_to_string(&marker).map_or(false, |s| s.trim() == "canon-v1");
    let force = !canon_ok || std::env::args().any(|a| a == "--force" || a == "--bench");
    let expected_bytes = full_dict.len() * 24;
    let is_done = |p: &Path| -> bool {
        if force {
            return false;
        }
        if let Ok(bytes) = fs::read(p) {
            if bytes.len() == expected_bytes {
                let mut sum0 = 0u32;
                for d in 0..8 {
                    sum0 += u16::from_le_bytes([bytes[8 + d * 2], bytes[9 + d * 2]]) as u32;
                }
                return sum0 == answers.len() as u32;
            }
        }
        false
    };

    let l1_path = base_dir.join("preseeded-turn1-all-l1.bin");
    if is_done(&l1_path) {
        println!("[obj=0] {} already up-to-date ({} bytes); skipping.", l1_path.display(), expected_bytes);
    } else {
        let (tree, json) = precompute_obj(0, &answers, &full_dict, &pre1, &l1_path);
        merge_tree_file(&base_dir.join("preseeded-exact-tree.bin"), &tree);
        fs::write(base_dir.join("preseeded-opening.json"), json).expect("write opening json");
    }

    let l2_path = base_dir.join("preseeded-turn1-all-l2.bin");
    if is_done(&l2_path) {
        println!("[obj=1] {} already up-to-date ({} bytes); skipping.", l2_path.display(), expected_bytes);
    } else {
        let (tree, json) = precompute_obj(1, &answers, &full_dict, &pre2, &l2_path);
        merge_tree_file(&base_dir.join("preseeded-exact-tree-l2.bin"), &tree);
        fs::write(base_dir.join("preseeded-opening-l2.json"), json).expect("write opening json");
    }
    if !std::env::args().any(|a| a == "--bench") {
        fs::write(&marker, "canon-v1\n").expect("write marker");
    }
}
