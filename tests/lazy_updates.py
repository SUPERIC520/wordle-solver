"""Run with Python, Playwright and Chromium. No server or user browser data is used."""

from pathlib import Path

from playwright.sync_api import sync_playwright


SOLVER = Path(__file__).resolve().parents[1] / "wordle solver.html"

NAVIGATION = """() => {
    sortMode = 'l2';
    const words = getEligibleWords();
    const last = Math.ceil(words.length / PAGE_SIZE);
    const firstRank = (last - 1) * PAGE_SIZE + 1;
    wordListDisplay.replaceChildren(...words.slice(0, PAGE_SIZE).map(buildPendingRow));
    goToPage(last);
    // Inspect synchronously, before workers can return the first result.
    if (currentPage !== last || wordListDisplay.querySelector('.word-row') ||
        !wordListDisplay.textContent.includes('Searching for ranks ' + firstRank + '–' + words.length))
        throw Error('Last-page search did not replace the previous rows immediately');
    for (const mode of ['l1', 'l2', 'common', 'alpha', 'entropy']) {
        document.querySelector('.sort-tab[data-sort="' + mode + '"]').click();
        if (sortMode !== mode || currentPage !== last || Number(pageJumpInput.value) !== last)
            throw Error('Page selection lost when switching to ' + mode);
    }
    return {last, firstRank};
}"""


# Test the actual scheduler under out-of-order completion and frequent ties.
PAGES = """() => {
    destroyPool();
    let seed = 53, pages = 0, skipped = 0;
    const rnd = n => {
        seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0;
        return seed % n;
    };
    const cmp = (a, b) => a.objVal - b.objVal || a.g - b.g;
    for (let test = 0; test < 400; test++) {
        const n = 1 + rnd(191);
        const rows = Array.from({length: n}, (_, g) => {
            const objVal = rnd(50);
            return {g, objVal, lb: Math.max(0, objVal - rnd(12)), ub: objVal + rnd(12)};
        });
        const target = rows.slice().sort(cmp);
        for (let start = 0; start < n; start += PAGE_SIZE) {
            const end = Math.min(n, start + PAGE_SIZE);
            const candidates = rows.map(c => ({...c})).sort((a,b) => a.lb - b.lb || a.g - b.g);
            const j = {kind: 'lazy-turn1-frontier', obj: 1, neededK: end, candidates,
                rankOffset: 0, candCursor: 0, doneCount: 0};
            initPageTracking(j, start);
            const busy = [], workers = rnd(9) + 1;
            while (busy.length || j.candCursor < n) {
                while (busy.length < workers && j.candCursor < n) {
                    const c = candidates[j.candCursor++];
                    if (!c.skipped) busy.push(c);
                }
                if (!busy.length) break;
                const [c] = busy.splice(rnd(busy.length), 1);
                finalizeLazyTurn1Guess(j, {g: c.g, objVal: c.objVal, total: 0, hist: [0]});
            }
            collectPageRows(j);
            const got = j.top.slice(start - j.rankOffset, end - j.rankOffset).map(c => c.g);
            const want = target.slice(start, end).map(c => c.g);
            if (got.join() !== want.join() || j.doneCount + j.skipped !== n)
                throw Error('Incorrect window for trial ' + test + ', start ' + start);
            skipped += j.skipped;
            pages++;
        }
    }
    return {pages, skipped};
}"""

# The reference executes the embedded worker's full-word WASM path on every
# guess with a fresh cache. Only the answer set is reduced to keep this fast.
VERSIONS = """async () => {
    destroyPool();
    const worker = document.getElementById('exact-worker-src').textContent;
    const module = getPlainWasmModule();
    const words = ids => ids.map(i => fullDictionary[i]);
    const turns = hist => hist.reduce((sum, c, d) => sum + c*d, 0);
    function full(ids, obj) {
        let last;
        const self = {postMessage(m) { last = m; }};
        new Function('self', worker)(self);
        self.onmessage({data: {type: 'init', module, targets: letters(ids.map(i => fullDictCodes[i])),
            guesses: letters(fullDictCodes), targetGuess: Uint32Array.from(ids), obj, prior: 0}});
        if (last.type !== 'ready') throw Error(last.error);
        return fullDictionary.map((_, g) => {
            self.onmessage({data: {type: 'eval-id', g, jobId: 1}});
            if (last.type !== 'result-id') throw Error(last.type);
            return last;
        });
    }
    const ids = remainingAnswers.filter((_, i) => i % 78 === 0).map(w => fullDictIndex.get(w));
    const base = ids.slice(0, -3);
    preseededTurn1.baseAnswers = words(base);
    preseededTurn1.baseAnswerSet = new Set(words(base));
    preseededTurn1.dictHash = fnvHash(fullDictionary.join(','));
    let checked = 0, tightened = 0, local = 0, closer = 0;
    for (const obj of [0, 1]) {
        const bytes = new Uint8Array(fullDictionary.length * 24);
        const dv = new DataView(bytes.buffer);
        for (const [g, row] of full(base, obj).entries()) {
            dv.setUint32(g*24, row.objVal, true);
            dv.setUint32(g*24 + 4, turns(row.hist), true);
            for (let t = 1; t < row.hist.length; t++)
                dv.setUint16(g*24 + 6 + 2*t, row.hist[t], true);
        }
        preseededTurn1[obj ? 'l2Bytes' : 'l1Bytes'] = bytes;
        for (const answers of [ids, base.slice(3), ids.slice(3), ids.slice(2), ids.slice(1)]) {
            destroyPool();
            posRankedSet = null;
            posExactL1.clear();
            posExactL2.clear();
            posAllCached = {l1: false, l2: false};
            posNonSplit = {l1: null, l2: null};
            remainingAnswers = words(answers);
            remainingCodes = toCodes(remainingAnswers);
            const now = full(answers, obj);
            const ctx = buildLazyTurn1Context(obj);
            const bounds = lazyPageWindow(ctx, fullDictionary, 0, fullDictionary.length, true);
            const counts = new Uint32Array(243);
            if (bounds.candidates.length !== now.length) throw Error('Missing candidates');
            for (const {g,lb,ub} of bounds.candidates) {
                const refs = references(ctx, g, true);
                const initial = referenceBounds(ctx, g, refs.at(-1), counts);
                if (lb > now[g].objVal || ub < now[g].objVal) throw Error('Invalid interval ' + g);
                if (lb > initial.lb || ub < initial.ub) tightened++;
                if (refs.some(r => r.delta.size < ctx.original.size)) closer++;
                if (refs.some(r => r.record && referenceBounds(ctx, g, r, counts).ub <
                    referenceBounds(ctx, g, {...r, record: {...r.record, heights: []}}, counts).ub)) local++;
            }
            if (!startLazyTurn1ListJob(obj, fullDictionary, fullDictionary.slice(0, PAGE_SIZE), false))
                throw Error('Rejected baseline');
            const deadline = performance.now() + 60000;
            while (activeJob || pool?.readyCount < pool?.workers.length) {
                if (performance.now() > deadline) throw Error('Search timeout');
                await new Promise(resolve => setTimeout(resolve, 10));
            }
            for (const [g,w] of fullDictionary.entries()) {
                const row = getExactMetric(w, obj);
                const history = turnHistory.maps[obj].get(g);
                const rec = history[0];
                if (!rec.heights.every((h,p) => !h || h === now[g].heights[p]))
                    throw Error('Invalid bucket depth ' + w);
                if (history.length > 2 || !sameVersion(rec.version, currentVersion()))
                    throw Error('Invalid answer version ' + w);
                if (row.objVal !== now[g].objVal || row.hist.join() !== now[g].hist.join()
                    || row.total !== turns(now[g].hist)) throw Error('Invalid result ' + w);
                checked++;
            }
        }
    }
    await saveHistory();
    const restored = await idbGet('turn_history_v1');
    if (!sameVersion(restored.maps[1].get(0)[0].version, currentVersion()))
        throw Error('Version failed to persist');
    return {checked, tightened, local, closer};
}"""


def main():
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True, executable_path=pw.chromium.executable_path)
        page = browser.new_page()
        page.context.set_offline(True)
        page.add_init_script("Object.defineProperty(navigator, 'hardwareConcurrency', {value: 4})")
        page.goto(SOLVER.as_uri())
        page.wait_for_function("!bootstrapPending")
        print(page.evaluate(NAVIGATION))
        page.reload()
        page.wait_for_function("!bootstrapPending")
        for test in (PAGES, VERSIONS):
            result = page.evaluate(test)
            print(result)
            if not all(result.values()):
                raise AssertionError("A test path did not run")
        browser.close()


if __name__ == "__main__":
    main()
