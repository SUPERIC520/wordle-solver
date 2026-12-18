import os
import sys
import json
import base64
import zlib
from http.server import HTTPServer, SimpleHTTPRequestHandler
import webbrowser

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ANSWERS_FILE = os.path.join(BASE_DIR, "wordle-valid-answers.txt")
GUESSES_FILE = os.path.join(BASE_DIR, "wordle-valid-guesses.txt")
FREQS_FILE = os.path.join(BASE_DIR, "wordle-word-frequencies.txt")
OUTPUT_HTML = os.path.join(BASE_DIR, "wordle solver.html")
WASM_FILE = os.path.join(BASE_DIR, "wasm-solver", "target", "wasm32-unknown-unknown", "release", "wasm_solver.wasm")
SHARED_WASM_FILE = os.path.join(BASE_DIR, "wasm-solver", "target-shared", "wasm32-unknown-unknown", "release", "wasm_solver.wasm")
PRESEEDED_TREE_FILE = os.path.join(BASE_DIR, "preseeded-exact-tree.bin")
PRESEEDED_TREE_L2_FILE = os.path.join(BASE_DIR, "preseeded-exact-tree-l2.bin")
PRESEEDED_OPENING_FILE = os.path.join(BASE_DIR, "preseeded-opening.json")
PRESEEDED_OPENING_L2_FILE = os.path.join(BASE_DIR, "preseeded-opening-l2.json")
PRESEEDED_TURN1_L1_FILE = os.path.join(BASE_DIR, "preseeded-turn1-all-l1.bin")
PRESEEDED_TURN1_L2_FILE = os.path.join(BASE_DIR, "preseeded-turn1-all-l2.bin")


def sync_answers_from_existing_html():
    """If OUTPUT_HTML was updated directly from the browser more recently than ANSWERS_FILE,
    merge any newly saved default answers back into ANSWERS_FILE before building."""
    if not (os.path.exists(OUTPUT_HTML) and os.path.exists(ANSWERS_FILE)):
        return
    try:
        if os.path.getmtime(OUTPUT_HTML) <= os.path.getmtime(ANSWERS_FILE) + 1.0:
            return
        with open(OUTPUT_HTML, "r", encoding="utf-8") as f:
            html_src = f.read()
        start_tag = "/*__ANSWERS_DATA_START__*/"
        end_tag = "/*__ANSWERS_DATA_END__*/"
        i = html_src.find(start_tag)
        if i < 0:
            return
        j = html_src.find(end_tag, i + len(start_tag))
        if j < 0:
            return
        raw_str = json.loads(html_src[i + len(start_tag):j].strip())
        html_words = set(w for w in raw_str.upper().split() if len(w) == 5 and w.isalpha())
        if not html_words:
            return
        with open(ANSWERS_FILE, "r", encoding="utf-8") as f:
            txt_words = set(w for w in f.read().upper().split() if len(w) == 5 and w.isalpha())
        added = sorted(html_words - txt_words)
        if added:
            merged = sorted(txt_words | html_words)
            with open(ANSWERS_FILE, "w", encoding="utf-8", newline="\n") as f:
                f.write("\n".join(merged) + "\n")
            print(f"Synced {len(added)} default word(s) from '{os.path.basename(OUTPUT_HTML)}' into '{os.path.basename(ANSWERS_FILE)}': {', '.join(added)}")
    except Exception as e:
        print(f"Note: skipped HTML->TXT sync check: {e}")


def read_word_lists():
    try:
        with open(ANSWERS_FILE, "r", encoding="utf-8") as f:
            answers_list = sorted(set(w for w in f.read().upper().split() if len(w) == 5 and w.isalpha()))
        with open(GUESSES_FILE, "r", encoding="utf-8") as f:
            guesses_list = sorted(set(w for w in f.read().upper().split() if len(w) == 5 and w.isalpha()))
        freq_map = {}
        if os.path.exists(FREQS_FILE):
            with open(FREQS_FILE, "r", encoding="utf-8") as f:
                for line in f:
                    parts = line.strip().split()
                    if len(parts) >= 2:
                        try:
                            freq_map[parts[0].upper()] = float(parts[1])
                        except ValueError:
                            pass
        all_dict_words = sorted(set(answers_list) | set(guesses_list))
        freq_bytes = bytearray(len(all_dict_words) * 3)
        for idx, w in enumerate(all_dict_words):
            val = max(0, min(0xFFFFFF, int(round(freq_map.get(w, 2.0) * 100000))))
            off = idx * 3
            freq_bytes[off] = val & 0xFF
            freq_bytes[off + 1] = (val >> 8) & 0xFF
            freq_bytes[off + 2] = (val >> 16) & 0xFF
        freqs_b64 = base64.b64encode(bytes(freq_bytes)).decode("ascii")
        return " ".join(answers_list), " ".join(guesses_list), freqs_b64
    except FileNotFoundError as e:
        print(f"Error: {e}")
        print("Make sure 'wordle-valid-answers.txt' and 'wordle-valid-guesses.txt' are in this directory.")
        sys.exit(1)


html_template = r"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
    <meta name="apple-mobile-web-app-capable" content="yes">
    <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
    <meta name="apple-mobile-web-app-title" content="wordle solver">
    <meta name="theme-color" content="#121213">
    <title>wordle solver</title>
    <style id="app-styles">
        :root {
            --bg-color: #121213;
            --surface: #1e1e1f;
            --surface-alt: #262628;
            --border: #2e2e31;
            --text-color: #ffffff;
            --muted: #8a8c90;
            --gray: #3a3a3c;
            --yellow: #b59f3b;
            --green: #538d4e;
            --red: #c93b3b;
        }
        * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
        ::-webkit-scrollbar { width: 8px; height: 8px; }
        ::-webkit-scrollbar-track { background: #161617; }
        ::-webkit-scrollbar-thumb { background: #3a3a3c; border-radius: 4px; }
        ::-webkit-scrollbar-thumb:hover { background: #525256; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Oxygen, Ubuntu, Cantarell, sans-serif;
            background-color: var(--bg-color);
            color: var(--text-color);
            display: flex;
            flex-direction: column;
            align-items: center;
            padding: calc(1.25rem + env(safe-area-inset-top)) calc(1rem + env(safe-area-inset-right)) calc(2.5rem + env(safe-area-inset-bottom)) calc(1rem + env(safe-area-inset-left));
            margin: 0;
            min-height: 100vh;
            user-select: none;
            touch-action: manipulation;
        }
        input, textarea, code, select { user-select: text; }
        h1 { margin: 0 0 0.35rem 0; text-align: center; font-size: 1.85rem; letter-spacing: 0.02em; }
        p.subtitle { color: var(--muted); margin: 0 0 1.2rem 0; text-align: center; max-width: 660px; font-size: 0.9rem; line-height: 1.4; }

        .db-bar {
            display: flex;
            justify-content: space-between;
            align-items: center;
            width: 100%;
            max-width: 980px;
            margin-bottom: 1.2rem;
            background: var(--surface);
            padding: 0.7rem 1.1rem;
            border-radius: 8px;
            gap: 0.85rem;
            flex-wrap: wrap;
            border: 1px solid var(--border);
        }
        .db-stats { display: flex; align-items: center; gap: 0.55rem; font-size: 0.9rem; flex-wrap: wrap; }
        .badge-custom { background-color: var(--green); color: #fff; padding: 2px 8px; border-radius: 12px; font-size: 0.78rem; font-weight: bold; }
        .badge-engine {
            background: rgba(74, 246, 38, 0.12);
            color: #6df552;
            border: 1px solid rgba(74, 246, 38, 0.3);
            padding: 3px 9px;
            border-radius: 12px;
            font-size: 0.78rem;
            font-weight: 600;
        }
        .badge-mode { padding: 3px 10px; border-radius: 12px; font-size: 0.78rem; font-weight: bold; letter-spacing: 0.4px; }
        .badge-mode-normal { background-color: #2a2a2c; color: #a0a0a0; border: 1px solid var(--gray); }
        .badge-mode-backup { background-color: var(--yellow); color: #121213; animation: pulse-glow 1.5s infinite alternate; }
        @keyframes pulse-glow {
            0% { filter: drop-shadow(0 0 2px var(--yellow)); opacity: 0.9; }
            100% { filter: drop-shadow(0 0 7px var(--yellow)); opacity: 1; }
        }
        .db-actions { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }
        .btn-tool {
            background: #2a2a2c; color: #e0e0e0; border: 1px solid var(--gray);
            padding: 7px 13px; font-size: 0.85rem; border-radius: 5px;
            cursor: pointer; font-weight: 600; transition: 0.15s; min-height: unset;
        }
        .btn-tool:hover { background: #3a3a3c; color: #fff; }
        .btn-promote {
            background-color: var(--green); color: #ffffff; border: 1px solid rgba(141, 230, 133, 0.35);
            padding: 7px 13px; font-size: 0.84rem; border-radius: 5px;
            cursor: pointer; font-weight: 700; transition: 0.15s; min-height: unset; white-space: nowrap;
        }
        .btn-promote:hover { filter: brightness(1.15); }
        .btn-link-inline {
            background: transparent; color: #8de685; border: none; padding: 0 4px;
            min-height: unset; font-size: 0.78rem; font-weight: 600; cursor: pointer; text-decoration: underline;
        }
        .btn-link-inline:hover { color: #b8ffad; filter: none; }
        .banner-actions { display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap; }

        .toast {
            position: fixed; bottom: calc(20px + env(safe-area-inset-bottom)); right: 20px;
            background: #222522; color: #d8ffd0; border: 1px solid var(--green);
            padding: 10px 16px; border-radius: 6px; font-size: 0.88rem;
            box-shadow: 0 6px 20px rgba(0, 0, 0, 0.45);
            opacity: 0; transform: translateY(10px); pointer-events: none;
            transition: opacity 0.2s, transform 0.2s; z-index: 100; max-width: 380px;
        }
        .toast.visible { opacity: 1; transform: translateY(0); }
        .toast.error { background: #2c1d1d; color: #ffd0d0; border-color: var(--red); }

        .db-panel {
            width: 100%; max-width: 980px; background: #1a1a1c;
            border: 1px solid var(--gray); border-radius: 8px; padding: 1.15rem; margin-bottom: 1.2rem;
        }
        .db-panel-header {
            display: flex; justify-content: space-between; align-items: center;
            border-bottom: 1px solid var(--gray); padding-bottom: 0.5rem; margin-bottom: 0.75rem;
        }
        .db-panel-header h3 { margin: 0; font-size: 1.05rem; }
        .btn-close { background: transparent; border: none; color: #888; font-size: 1.35rem; cursor: pointer; padding: 0 6px; line-height: 1; }
        .btn-close:hover { color: #fff; }
        .db-description { color: #a8a8a8; font-size: 0.85rem; margin: 0 0 0.85rem 0; line-height: 1.45; }
        .db-path-row {
            display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; flex-wrap: wrap;
            background: #121213; border: 1px solid var(--border); border-radius: 5px;
            padding: 0.45rem 0.75rem; margin-bottom: 0.85rem; font-size: 0.8rem; color: var(--muted);
        }
        .db-add-row { display: flex; gap: 0.5rem; align-items: center; margin-bottom: 0.85rem; flex-wrap: wrap; }
        .db-add-row input[type="text"] {
            background: #121213; border: 1px solid var(--gray); color: white; font-size: 1rem;
            text-transform: uppercase; text-align: left; flex: 1; min-width: 200px;
            padding: 0.5rem 0.75rem; letter-spacing: 0.08rem; border-radius: 4px;
        }
        .custom-words-container {
            display: flex; flex-wrap: wrap; gap: 0.45rem; max-height: 140px; overflow-y: auto;
            margin-bottom: 0.85rem; padding: 0.6rem; background: #121213;
            border-radius: 4px; border: 1px solid var(--border);
        }
        .custom-word-chip {
            background: #2a2a2c; border: 1px solid var(--gray); border-radius: 4px; padding: 3px 8px;
            font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 0.92rem;
            display: inline-flex; align-items: center; gap: 6px;
        }
        .custom-word-chip button { background: transparent; border: none; color: #ff6b6b; cursor: pointer; font-size: 1rem; padding: 0; line-height: 1; }
        .custom-word-chip button:hover { color: #ff3333; }

        .layout-container { display: flex; gap: 1.5rem; width: 100%; max-width: 980px; align-items: flex-start; justify-content: center; }
        .main-panel { flex: 2; display: flex; flex-direction: column; align-items: center; width: 100%; max-width: 680px; }
        .history-panel {
            flex: 1; background: var(--surface); border: 1px solid var(--border);
            padding: 1.2rem; border-radius: 8px; width: 100%; min-width: 230px; min-height: 180px;
        }
        .history-panel h2 { margin-top: 0; font-size: 1.08rem; border-bottom: 1px solid var(--gray); padding-bottom: 0.5rem; margin-bottom: 1rem; }
        .history-list { display: flex; flex-direction: column; gap: 0.65rem; }
        .history-item { display: flex; gap: 0.3rem; justify-content: center; }
        .history-tile {
            width: 36px; height: 36px; display: flex; justify-content: center; align-items: center;
            font-size: 1.15rem; font-weight: bold; text-transform: uppercase; border-radius: 4px; color: white;
        }
        .history-empty { color: #666; font-size: 0.88rem; text-align: center; padding: 1.2rem 0; }

        .banner {
            width: 100%; border-radius: 8px; padding: 0.95rem 1.15rem; margin-bottom: 1.1rem;
            display: flex; align-items: center; justify-content: space-between; gap: 1rem;
        }
        .solved-banner { border: 2px solid var(--green); background: rgba(83, 141, 78, 0.2); }
        .solved-banner.not-in-answers { border-color: var(--yellow); background: rgba(181, 159, 59, 0.2); }
        .banner-content { display: flex; flex-direction: column; gap: 0.2rem; text-align: left; }
        .banner-title { font-size: 1.08rem; font-weight: bold; }
        .banner-subtitle { font-size: 0.84rem; color: #b6b6b6; }
        .highlight-word { color: #5cf55a; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace; font-size: 1.28rem; letter-spacing: 2px; }
        .not-in-answers .highlight-word { color: #ffd93d; }
        .btn-add-word-action {
            background-color: var(--green); color: white; border: none; padding: 9px 16px;
            font-size: 0.94rem; font-weight: bold; border-radius: 5px; cursor: pointer; white-space: nowrap; transition: 0.15s;
        }
        .btn-add-word-action:hover { filter: brightness(1.18); }
        .backup-banner {
            background: rgba(181, 159, 59, 0.15); border-left: 4px solid var(--yellow); border-radius: 4px;
            padding: 0.8rem 1rem; margin-bottom: 1.1rem; font-size: 0.9rem; line-height: 1.4; color: #f0f0f0; text-align: left; width: 100%;
        }

        .input-section { display: flex; flex-direction: column; align-items: center; gap: 0.9rem; margin-bottom: 1.65rem; width: 100%; }
        #word-input {
            background: #171718; border: 2px solid var(--gray); color: white; font-size: 1.85rem;
            text-transform: uppercase; text-align: center; width: 260px; padding: 0.45rem;
            border-radius: 6px; letter-spacing: 0.5rem; outline: none; transition: border-color 0.15s;
        }
        #word-input:focus { border-color: var(--green); }
        .tiles { display: flex; gap: 0.5rem; }
        .tile {
            width: 58px; height: 58px; display: flex; justify-content: center; align-items: center;
            font-size: 1.9rem; font-weight: bold; text-transform: uppercase; background-color: var(--gray);
            cursor: pointer; border-radius: 5px; transition: transform 0.08s ease;
        }
        .tile:active { transform: scale(0.95); }
        .tile-hint { font-size: 0.78rem; color: var(--muted); margin-top: -0.35rem; }
        .button-group { display: flex; gap: 0.7rem; margin-top: 0.3rem; }
        button {
            border: none; padding: 10px 18px; font-size: 1rem; border-radius: 5px;
            cursor: pointer; font-weight: bold; transition: 0.15s; min-height: 40px;
        }
        .btn-submit { background-color: var(--green); color: white; }
        .btn-reset { background-color: var(--gray); color: white; }
        .btn-danger { background-color: #7c2b2b; color: #fff; }
        button:disabled { background-color: #262628; color: #555; cursor: not-allowed; }
        button:hover:not(:disabled) { filter: brightness(1.12); }

        .results-section { width: 100%; background: var(--surface); border: 1px solid var(--border); padding: 1.25rem; border-radius: 8px; }
        .results-header {
            display: flex; justify-content: space-between; align-items: center;
            border-bottom: 1px solid var(--gray); padding-bottom: 0.6rem; margin-bottom: 0.65rem;
            font-size: 0.9rem; flex-wrap: wrap; gap: 0.6rem;
        }
        .results-header-left { display: flex; align-items: center; gap: 0.55rem; flex-wrap: wrap; }
        .turn-pill { background: #2a2a2e; border: 1px solid var(--gray); color: #d4d4d8; padding: 2px 8px; border-radius: 10px; font-size: 0.76rem; font-weight: 600; }
        .sort-tabs {
            display: inline-flex;
            background: #141415;
            border: 1px solid var(--gray);
            border-radius: 6px;
            padding: 2px;
            gap: 2px;
        }
        .sort-tab {
            background: transparent;
            color: #a8abb2;
            border: none;
            padding: 4px 8px;
            min-height: unset;
            font-size: 0.76rem;
            font-weight: 600;
            border-radius: 4px;
            cursor: pointer;
            transition: 0.12s;
        }
        .sort-tab:hover { color: #fff; background: #262629; filter: none; }
        .sort-tab.active { background: var(--green); color: #fff; }
        .pager-bar {
            display: flex;
            justify-content: space-between;
            align-items: center;
            gap: 0.6rem;
            flex-wrap: wrap;
            margin: 0.65rem 0;
            font-size: 0.8rem;
            color: var(--muted);
        }
        .pager-controls {
            display: flex;
            align-items: center;
            gap: 0.4rem;
        }
        .pager-btn {
            background: #2a2a2c;
            color: #e0e0e0;
            border: 1px solid var(--gray);
            padding: 4px 10px;
            min-height: unset;
            font-size: 0.8rem;
            border-radius: 4px;
            cursor: pointer;
            font-weight: 600;
        }
        .pager-btn:disabled { opacity: 0.4; cursor: not-allowed; }
        .page-input {
            background: #141415;
            border: 1px solid var(--gray);
            color: #fff;
            width: 56px;
            text-align: center;
            padding: 3px 5px;
            border-radius: 4px;
            font-size: 0.8rem;
        }
        .pagination-nav {
            display: flex;
            justify-content: center;
            align-items: center;
            gap: 0.25rem;
            flex-wrap: wrap;
            margin-top: 1rem;
            padding-top: 0.35rem;
            user-select: none;
        }
        .pg-item {
            background: transparent;
            color: #c7c9ce;
            border: none;
            min-width: 34px;
            height: 34px;
            padding: 0 7px;
            min-height: unset;
            border-radius: 999px;
            font-size: 0.9rem;
            font-weight: 500;
            cursor: pointer;
            display: inline-flex;
            align-items: center;
            justify-content: center;
            transition: background 0.12s, color 0.12s;
            font-variant-numeric: tabular-nums;
        }
        .pg-item:hover:not(:disabled):not(.active) {
            background: #2b2b2f;
            color: #ffffff;
            filter: none;
        }
        .pg-item.active {
            background: #38383c;
            color: #ffffff;
            font-weight: 700;
            cursor: default;
        }
        .pg-item.pg-arrow {
            font-size: 1.05rem;
            font-weight: 700;
            color: #d4d6db;
            min-width: 32px;
        }
        .pg-item:disabled {
            opacity: 0.32;
            cursor: not-allowed;
        }
        .pg-ellipsis {
            background: transparent;
            border: none;
            color: #8a8c90;
            min-width: 28px;
            height: 34px;
            padding: 0 4px;
            min-height: unset;
            border-radius: 6px;
            font-size: 0.9rem;
            cursor: pointer;
            display: inline-flex;
            align-items: center;
            justify-content: center;
        }
        .pg-ellipsis:hover {
            background: #2b2b2f;
            color: #fff;
            filter: none;
        }
        .pg-inline-jump {
            background: #141415;
            border: 1px solid var(--green);
            color: #fff;
            width: 58px;
            height: 30px;
            text-align: center;
            border-radius: 6px;
            font-size: 0.84rem;
            outline: none;
        }
        .filter-pill {
            background: rgba(83, 141, 78, 0.22);
            border: 1px solid var(--green);
            color: #9bf593;
            padding: 2px 8px;
            border-radius: 10px;
            font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
            font-size: 0.76rem;
        }
        .score-pending { color: #7a7d84; font-size: 0.8rem; font-style: italic; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; }
        .score-rms { color: #7fd4ff; font-weight: 700; }
        .score-entropy { color: #c084fc; font-weight: 700; }
        .results-subbar {
            display: flex; justify-content: space-between; align-items: center;
            margin-bottom: 0.85rem; gap: 0.6rem; flex-wrap: wrap; font-size: 0.8rem;
        }
        .dist-legend { display: flex; align-items: center; gap: 0.5rem; color: var(--muted); font-size: 0.73rem; flex-wrap: wrap; }
        .legend-item { display: inline-flex; align-items: center; gap: 4px; }
        .legend-dot { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }
        #resources { color: var(--muted); font-size: 0.8rem; margin: 0 0 0.85rem; }
        #resources summary { cursor: pointer; }
        #worker-stats { white-space: pre-line; line-height: 1.6; margin-top: 0.4rem; font-variant-numeric: tabular-nums; }
        #status { color: #b8bac0; }
        #status a { color: #6df552; text-decoration: none; font-weight: 600; }
        #status a:hover { text-decoration: underline; }
        #word-list { display: flex; flex-direction: column; gap: 0.5rem; }
        .word-row {
            display: flex; justify-content: space-between; align-items: center; background: var(--surface-alt);
            padding: 10px 14px; border-radius: 5px; font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
            font-size: 1.08rem; cursor: pointer; transition: background 0.12s; border: 1px solid transparent; gap: 0.75rem;
        }
        .word-row:hover { background: #323236; }
        .word-row.optimal-row { border-color: var(--green); background: rgba(83, 141, 78, 0.18); }
        .word-row.optimal-row:hover { background: rgba(83, 141, 78, 0.28); }
        .word-left { display: flex; align-items: center; gap: 0.45rem; flex-wrap: wrap; }
        .score-box { display: flex; flex-direction: column; align-items: flex-end; gap: 3px; min-width: 195px; }
        .score-primary { display: flex; align-items: baseline; gap: 0.45rem; font-size: 0.92rem; white-space: nowrap; }
        .score-avg { color: #5cf55a; font-weight: 700; }
        .win-ok { color: #8de685; font-size: 0.8rem; font-weight: 600; }
        .win-warn { color: #ff7b72; font-size: 0.8rem; font-weight: 700; }
        .score-tail { color: #a8abb2; font-size: 0.73rem; white-space: nowrap; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; }
        .score-tail .worst-fail { color: #ff7b72; font-weight: 600; }
        .dist-bar { display: flex; width: 170px; height: 7px; border-radius: 3px; overflow: hidden; background: #161617; }
        .dist-bar span { display: block; height: 100%; }
        .candidate-tag { font-size: 0.74rem; padding: 2px 6px; border-radius: 3px; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; font-weight: normal; }
        .candidate-tag-optimal { color: #ffffff; background: var(--green); font-weight: bold; }
        .candidate-tag-normal { color: #a8a8a8; }
        .candidate-tag-backup { color: #ffd93d; background: rgba(181, 159, 59, 0.25); border: 1px solid rgba(181, 159, 59, 0.4); font-weight: bold; }
        .freq-tag {
            color: #9ca3af;
            background: rgba(255, 255, 255, 0.05);
            border: 1px solid rgba(255, 255, 255, 0.1);
            font-size: 0.72rem;
            padding: 1px 6px;
            border-radius: 4px;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            font-variant-numeric: tabular-nums;
        }
        .btn-sm-add {
            background-color: var(--green); color: white; border: none; padding: 4px 8px; min-height: unset;
            font-size: 0.74rem; border-radius: 3px; cursor: pointer; font-weight: bold; margin-left: 4px;
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
        }
        .btn-sm-add:hover { filter: brightness(1.18); }

        @media (max-width: 780px) {
            .layout-container { flex-direction: column; align-items: center; }
            .history-panel { width: 100%; max-width: 680px; }
            .db-bar { flex-direction: column; align-items: flex-start; }
            .banner { flex-direction: column; align-items: flex-start; }
            .word-row { flex-direction: column; align-items: flex-start; }
            .score-box { align-items: flex-start; width: 100%; min-width: unset; }
            .dist-bar { width: 100%; max-width: 240px; }
            .tile { width: 52px; height: 52px; font-size: 1.7rem; }
        }
    </style>
</head>
<body>

    <h1>wordle solver</h1>
    <p class="subtitle">Universal single-file exact solver: Rust SIMD128 WebAssembly across all CPU cores, self-contained HTML default word list &amp; lazy tree cache, and cumulative final-score statistics.</p>

    <div class="db-bar">
        <div class="db-stats">
            <span>Valid Answers: <strong id="total-answers-count">--</strong></span>
            <span id="custom-badge" class="badge-custom" style="display:none;">+<span id="custom-answers-count">0</span> custom</span>
            <span id="pool-mode-badge" class="badge-mode badge-mode-normal">Standard Pool</span>
            <span id="engine-badge" class="badge-engine">Rust WASM SIMD</span>
        </div>
        <div class="db-actions">
            <button type="button" class="btn-tool" onclick="toggleDbPanel()">Manage Database</button>
        </div>
    </div>

    <div id="db-panel" class="db-panel" style="display:none;">
        <div class="db-panel-header">
            <h3>Valid Answers Database</h3>
            <button class="btn-close" onclick="toggleDbPanel()">&times;</button>
        </div>
        <p class="db-description">
            Custom word additions and search trees are staged locally in IndexedDB. Click <strong>Add as Default</strong> to bake all custom words permanently into this <code>.html</code> file's default list so they carry across every browser and device.
        </p>
        <div class="db-path-row">
            <span>Default Answers: <strong id="default-answers-count">--</strong> &middot; Tree cache: <strong id="tree-nodes-count">0</strong> nodes</span>
            <span id="html-target-status">HTML File: <strong id="html-link-label">Select on save</strong> <button type="button" id="relink-html-btn" class="btn-link-inline" style="display:none;" onclick="addCustomWordsAsDefault(true)">Save As...</button></span>
        </div>
        <div class="db-add-row">
            <input type="text" id="manual-word-input" placeholder="ADD WORD(S) e.g. SALET CRANE">
            <button type="button" class="btn-submit" style="padding: 8px 14px; font-size: 0.92rem;" onclick="addManualWord()">Add Answer(s)</button>
        </div>
        <div style="font-size: 0.84rem; color: #8a8c90; margin-bottom: 0.4rem;">Custom Added Words (<span id="custom-count-panel">0</span>):</div>
        <div id="custom-words-list" class="custom-words-container">
            <em style="color:#666; font-size:0.84rem; padding: 4px;">No custom words added yet.</em>
        </div>
        <div style="display: flex; justify-content: space-between; align-items: center; margin-top: 0.5rem; flex-wrap: wrap; gap: 0.5rem;">
            <div style="display: flex; align-items: center; gap: 0.5rem; flex-wrap: wrap;">
                <button type="button" id="add-as-default-btn" class="btn-submit" style="font-size:0.84rem; padding: 5px 13px; min-height: unset;" onclick="addCustomWordsAsDefault(false)" disabled>Add as Default</button>
                <button type="button" id="clear-custom-btn" class="btn-reset" style="font-size:0.84rem; padding: 5px 11px; min-height: unset;" onclick="clearCustomAnswers()">Reset to Defaults</button>
            </div>
            <span id="db-feedback" style="color: #5cf55a; font-size:0.84rem;"></span>
        </div>
    </div>

    <div class="layout-container">
        <div class="main-panel">
            <div id="solved-banner" class="banner solved-banner" style="display: none;"></div>
            <div id="backup-banner" class="backup-banner" style="display: none;"></div>

            <div class="input-section">
                <input type="text" id="word-input" maxlength="5" placeholder="GUESS" autocomplete="off" autocorrect="off" autocapitalize="characters" spellcheck="false">
                <div class="tiles" id="tiles">
                    <div class="tile" data-state="0"></div>
                    <div class="tile" data-state="0"></div>
                    <div class="tile" data-state="0"></div>
                    <div class="tile" data-state="0"></div>
                    <div class="tile" data-state="0"></div>
                </div>
                <div class="tile-hint">Type letters to filter guesses (use <code>*</code> as wildcard) &middot; Tap tiles to cycle Gray &rarr; Yellow &rarr; Green</div>
                <div class="button-group">
                    <button class="btn-reset" onclick="resetGame()">Reset</button>
                    <button class="btn-reset" id="undo-btn" onclick="undoLastGuess()" disabled>Undo</button>
                    <button class="btn-submit" id="submit-btn" onclick="processUserInput()">Apply</button>
                </div>
            </div>

            <div class="results-section">
                <div class="results-header">
                    <div class="results-header-left">
                        <strong id="count">Possible answers left: --</strong>
                        <span id="turn-pill" class="turn-pill">Guess 1</span>
                        <span id="filter-pill" class="filter-pill" style="display:none;"></span>
                    </div>
                    <div class="sort-tabs" role="tablist" aria-label="Sort all valid guesses">
                        <button type="button" class="sort-tab" data-sort="common" onclick="setSortMode('common')">Common</button>
                        <button type="button" class="sort-tab" data-sort="alpha" onclick="setSortMode('alpha')">Alphabetical</button>
                        <button type="button" class="sort-tab active" data-sort="l1" onclick="setSortMode('l1')">Avg (L1)</button>
                        <button type="button" class="sort-tab" data-sort="l2" onclick="setSortMode('l2')">Least Squares (L2)</button>
                        <button type="button" class="sort-tab" data-sort="entropy" onclick="setSortMode('entropy')">Entropy</button>
                    </div>
                </div>
                <div class="results-subbar">
                    <span id="status">Loading solver...</span>
                    <div class="dist-legend" title="Cumulative total guesses to solve">
                        <span class="legend-item"><span class="legend-dot" style="background:#3ca34d"></span>1–2</span>
                        <span class="legend-item"><span class="legend-dot" style="background:#538d4e"></span>3</span>
                        <span class="legend-item"><span class="legend-dot" style="background:#b59f3b"></span>4</span>
                        <span class="legend-item"><span class="legend-dot" style="background:#d47d34"></span>5</span>
                        <span class="legend-item"><span class="legend-dot" style="background:#c84b38"></span>6</span>
                        <span class="legend-item"><span class="legend-dot" style="background:#8f1d2c"></span>&gt;6</span>
                    </div>
                </div>
                <details id="resources">
                    <summary>Worker activity and memory</summary>
                    <div id="worker-stats"></div>
                </details>
                <div id="pager-top" class="pager-bar" style="display:none;">
                    <span id="pager-summary">--</span>
                    <div class="pager-controls">
                        <button type="button" class="pager-btn" id="prev-page-btn" onclick="changePage(-1)">&larr; Prev</button>
                        <span>Page</span>
                        <input type="number" id="page-jump-input" class="page-input" min="1" value="1" onchange="jumpToPage(this.value)">
                        <span id="page-total-label">/ 1</span>
                        <button type="button" class="pager-btn" id="next-page-btn" onclick="changePage(1)">Next &rarr;</button>
                    </div>
                </div>
                <div id="word-list"></div>
                <nav id="pager-bottom" class="pagination-nav" aria-label="Page navigation" style="display:none;"></nav>
            </div>
        </div>

        <div class="history-panel">
            <h2>Guess History</h2>
            <div class="history-list" id="history-list">
                <div class="history-empty">No guesses entered yet.</div>
            </div>
        </div>
    </div>

    <div id="toast" class="toast"></div>

    <script type="text/plain" id="clean-body-shell">__CLEAN_BODY_SHELL_PLACEHOLDER__</script>
    <script type="text/plain" id="exact-worker-src">
        const WASM_STACK = 4 << 20;
        let wasm = null, wasmMem = null, wasmCache = 0, wasmTables = 0, wasmState = 0, isSharedWorker = false;
        let subsetPtr = 0, subsetCap = 0;

        function readBucketDepths() {
            if (!wasm.bucket_depths_ptr) return null;
            return new Uint8Array(wasmMem.buffer, wasm.bucket_depths_ptr(wasmState), 243).slice();
        }

        function readSubtreeBest() {
            if (!wasmState || !wasm.lookup_position_best) return null;
            const status = wasm.lookup_position_best(wasmState);
            if (status !== 2) return null;
            const out = new Uint32Array(wasmMem.buffer, wasm.out_ptr(wasmState), 22);
            const histLen = out[3];
            return {
                g: out[0],
                objVal: out[1],
                total: out[2],
                heights: readBucketDepths(),
                hist: Array.from(out.slice(6, 6 + histLen))
            };
        }

        function wasmCopy(bytes) {
            const p = wasm.alloc(bytes.length);
            new Uint8Array(wasmMem.buffer, p, bytes.length).set(bytes);
            return p;
        }
        function wasmBuildTables(m, cachePtr) {
            return wasm.build_tables_with_cache(
                m.targets.length / 5,
                m.guesses.length / 5,
                wasmCopy(m.targets),
                wasmCopy(m.guesses),
                wasmCopy(new Uint8Array(m.targetGuess.buffer)),
                m.obj || 0,
                m.prior || 0,
                cachePtr || 0
            );
        }
        function loadCacheInto(cacheBytes) {
            if (!cacheBytes || cacheBytes.byteLength < 24) return;
            const p = wasmCopy(cacheBytes);
            if (wasmCache) wasm.load_cache(wasmCache, p, cacheBytes.byteLength);
            else wasm.load_table_cache(wasmTables, p, cacheBytes.byteLength);
        }
        function maybeTakeLiveDelta(minEntries) {
            if (isSharedWorker || !wasmCache) return null;
            if (wasm.cache_delta_count(wasmCache) < minEntries) return null;
            const len = wasm.export_cache_delta(wasmCache);
            if (len <= 0) return null;
            const ptr = wasm.export_cache_ptr(wasmCache);
            const copy = new Uint8Array(len);
            copy.set(new Uint8Array(wasmMem.buffer, ptr, len));
            return copy;
        }
        function postWithLiveDelta(msg, minEntries) {
            const liveDelta = maybeTakeLiveDelta(minEntries);
            msg.memoryBytes = wasmMem.buffer.byteLength;
            if (liveDelta) {
                msg.liveDelta = liveDelta;
                self.postMessage(msg, [liveDelta.buffer]);
            } else {
                self.postMessage(msg);
            }
        }
        function mapSeeds(seedGuessIndices) {
            if (!seedGuessIndices || !seedGuessIndices.length) return [];
            const out = [];
            for (let i = 0; i < seedGuessIndices.length; i++) {
                const pos = wasm.ranked_pos_of_guess(wasmTables, seedGuessIndices[i]);
                if (pos !== 0xffffffff) out.push(pos);
            }
            return out;
        }
        function exportRankedOrder() {
            const cnt = wasm.table_count(wasmTables);
            const arr = new Uint16Array(cnt);
            for (let i = 0; i < cnt; i++) arr[i] = wasm.ranked_guess_at(wasmTables, i);
            return arr;
        }

        self.onmessage = (e) => {
            const m = e.data;
            if (m.type === 'init-shared' || m.type === 'attach') {
                try {
                    isSharedWorker = true;
                    wasm = new WebAssembly.Instance(m.module, { env: { memory: m.memory } }).exports;
                    wasmMem = m.memory;
                    const tlsBytes = wasm.__tls_size.value + wasm.__tls_align.value;
                    if (m.type === 'attach') {
                        wasm.__stack_pointer.value = m.stackTop;
                        wasm.__wasm_init_tls(m.tls);
                        wasmTables = m.tables;
                    } else {
                        wasm.__wasm_init_tls(wasm.alloc(tlsBytes));
                        wasmTables = wasmBuildTables(m, 0);
                        loadCacheInto(m.cacheBytes);
                        const slots = Array.from({ length: m.extra }, () => ({
                            stackTop: (wasm.alloc(WASM_STACK) + WASM_STACK) & ~15,
                            tls: wasm.alloc(tlsBytes),
                        }));
                        self.postMessage({
                            type: 'tables',
                            reqId: m.reqId,
                            tables: wasmTables,
                            slots,
                            rankedOrder: exportRankedOrder(),
                            seedPositions: mapSeeds(m.seedGuessIndices)
                        });
                    }
                    wasmState = wasm.new_worker(wasmTables);
                    subsetPtr = 0;
                    subsetCap = 0;
                    const subtreeBest = m.type !== 'attach' ? readSubtreeBest() : null;
                    self.postMessage({
                        type: 'ready', memoryBytes: wasmMem.buffer.byteLength,
                        reqId: m.reqId,
                        count: wasm.table_count(wasmTables),
                        subtreeBest,
                        engine: 'Rust WASM SIMD (shared)'
                    });
                } catch (err) {
                    self.postMessage({ type: 'shared-failed', reqId: m.reqId, error: String(err) });
                }
                return;
            }
            if (m.type === 'init') {
                try {
                    isSharedWorker = false;
                    wasm = new WebAssembly.Instance(m.module).exports;
                    wasmMem = wasm.memory;
                    wasmCache = wasm.new_cache();
                    if (m.cacheBytes && m.cacheBytes.byteLength >= 24) {
                        loadCacheInto(m.cacheBytes);
                    }
                    wasmTables = wasmBuildTables(m, wasmCache);
                    wasmState = wasm.new_worker(wasmTables);
                    const subtreeBest = m.wantMeta ? readSubtreeBest() : null;
                    self.postMessage({
                        type: 'ready', memoryBytes: wasmMem.buffer.byteLength,
                        reqId: m.reqId,
                        count: wasm.table_count(wasmTables),
                        rankedOrder: m.wantMeta ? exportRankedOrder() : null,
                        seedPositions: m.wantMeta ? mapSeeds(m.seedGuessIndices) : null,
                        subtreeBest,
                        engine: 'Rust WASM SIMD'
                    });
                } catch (err) {
                    self.postMessage({ type: 'error', reqId: m.reqId, error: String(err) });
                }
                return;
            }
            if (m.type === 'eval') {
                const status = wasm.eval(
                    wasmState,
                    m.i,
                    m.cutoff === Infinity ? 0xffffffff : m.cutoff,
                    m.cutoffG === undefined ? 0xffffffff : m.cutoffG
                );
                const out = new Uint32Array(wasmMem.buffer, wasm.out_ptr(wasmState), 22);
                const g = out[0], objVal = out[1], l1Total = out[2], histLen = out[3], hits = out[4], misses = out[5];
                if (status === 0) {
                    postWithLiveDelta({ type: 'result', jobId: m.jobId, i: m.i, g, hits, misses, exhausted: !m.isSeed, isSeed: !!m.isSeed }, 256);
                } else if (status === 1) {
                    postWithLiveDelta({ type: 'result', jobId: m.jobId, i: m.i, g, hits, misses, isSeed: !!m.isSeed }, 256);
                } else {
                    postWithLiveDelta({
                        type: 'result',
                        jobId: m.jobId,
                        i: m.i,
                        g,
                        objVal,
                        total: l1Total,
                        hits,
                        misses,
                        isSeed: !!m.isSeed,
                        heights: readBucketDepths(),
                        hist: Array.from(out.slice(6, 6 + histLen))
                    }, 256);
                }
                return;
            }
            if (m.type === 'eval-id') {
                wasm.eval_guess_id(wasmState, m.g);
                const out = new Uint32Array(wasmMem.buffer, wasm.out_ptr(wasmState), 22);
                const g = out[0], objVal = out[1], l1Total = out[2], histLen = out[3], hits = out[4], misses = out[5];
                postWithLiveDelta({
                    type: 'result-id',
                    jobId: m.jobId,
                    g,
                    objVal,
                    total: l1Total,
                    hits,
                    misses,
                    heights: readBucketDepths(),
                    hist: Array.from(out.slice(6, 6 + histLen))
                }, 256);
                return;
            }
            if (m.type === 'eval-subsets') {
                const items = m.items;
                const results = new Array(items.length);
                let totalHits = 0, totalMisses = 0;
                for (let k = 0; k < items.length; k++) {
                    const it = items[k];
                    const grp = it.grp;
                    const len = grp.length;
                    if (len > subsetCap) {
                        if (subsetPtr && subsetCap > 0) wasm.dealloc(subsetPtr, subsetCap * 2);
                        subsetCap = Math.max(len, 512);
                        subsetPtr = wasm.alloc(subsetCap * 2);
                    }
                    if (len > 0) {
                        new Uint16Array(wasmMem.buffer, subsetPtr, len).set(grp);
                    }
                    wasm.eval_subset_bucket(wasmState, subsetPtr, len, it.isSolved ? 1 : 0);
                    const out = new Uint32Array(wasmMem.buffer, wasm.out_ptr(wasmState), 22);
                    const objVal = out[1], l1Total = out[2], histLen = out[3], hits = out[4], misses = out[5];
                    totalHits += hits;
                    totalMisses += misses;
                    results[k] = {
                        id: it.id,
                        objVal,
                        total: l1Total,
                        hist: Array.from(out.slice(6, 6 + histLen))
                    };
                }
                postWithLiveDelta({
                    type: 'result-subsets',
                    jobId: m.jobId,
                    results,
                    hits: totalHits,
                    misses: totalMisses
                }, 128);
                return;
            }
            if (m.type === 'export-delta') {
                const len = wasmCache ? wasm.export_cache_delta(wasmCache) : wasm.export_table_delta(wasmTables);
                if (len > 0) {
                    const ptr = wasmCache ? wasm.export_cache_ptr(wasmCache) : wasm.export_table_ptr(wasmTables);
                    const copy = new Uint8Array(len);
                    copy.set(new Uint8Array(wasmMem.buffer, ptr, len));
                    self.postMessage({ type: 'delta', memoryBytes: wasmMem.buffer.byteLength, jobId: m.jobId, bytes: copy }, [copy.buffer]);
                } else {
                    self.postMessage({ type: 'delta', memoryBytes: wasmMem.buffer.byteLength, jobId: m.jobId, bytes: new Uint8Array(0) });
                }
            }
        };
    </script>

    <script id="main-app-script">
        function alphaCmp(a, b) { return a < b ? -1 : a > b ? 1 : 0; }

        let rawAnswers = /*__ANSWERS_DATA_START__*/"__ANSWERS_PLACEHOLDER__"/*__ANSWERS_DATA_END__*/;
        const rawGuesses = "__GUESSES_PLACEHOLDER__";
        let RAW_FREQ_B64 = /*__FREQS_DATA_START__*/"__FREQS_PLACEHOLDER__"/*__FREQS_DATA_END__*/;
        const PLAIN_WASM_B64 = "__WASM_PLACEHOLDER__";
        const SHARED_WASM_B64 = "__SHARED_WASM_PLACEHOLDER__";
        let PRESEEDED_TREE_B64 = /*__TREE_DATA_START__*/"__PRESEEDED_TREE_PLACEHOLDER__"/*__TREE_DATA_END__*/;
        let PRESEEDED_TREE_DICT_HASH = /*__TREE_HASH_START__*/"__PRESEEDED_TREE_HASH_PLACEHOLDER__"/*__TREE_HASH_END__*/;
        let PRESEEDED_OPENING = /*__OPENING_L1_START__*/__PRESEEDED_OPENING_PLACEHOLDER__/*__OPENING_L1_END__*/;
        let PRESEEDED_OPENING_L2 = /*__OPENING_L2_START__*/__PRESEEDED_OPENING_L2_PLACEHOLDER__/*__OPENING_L2_END__*/;
        let PRESEEDED_TURN1_L1_B64 = /*__TURN1_L1_START__*/"__PRESEEDED_TURN1_L1_PLACEHOLDER__"/*__TURN1_L1_END__*/;
        let PRESEEDED_TURN1_L2_B64 = /*__TURN1_L2_START__*/"__PRESEEDED_TURN1_L2_PLACEHOLDER__"/*__TURN1_L2_END__*/;
        let PRESEEDED_TURN1_META = /*__TURN1_META_START__*/__PRESEEDED_TURN1_META_PLACEHOLDER__/*__TURN1_META_END__*/;
        const CUSTOM_WORD_DEFAULT_FREQ_SCALED = 200000;

        let defaultAnswers = rawAnswers.trim().split(/\s+/).filter(w => w.length === 5).sort(alphaCmp);
        let defaultAnswerSet = new Set(defaultAnswers);
        const extraGuesses = rawGuesses.trim().split(/\s+/).filter(w => w.length === 5).sort(alphaCmp);
        const baseDictAlpha = Array.from(new Set([...defaultAnswers, ...extraGuesses])).sort(alphaCmp);

        const wordFreqScaledMap = new Map();
        (function initWordFreqs() {
            if (!RAW_FREQ_B64) return;
            try {
                const bin = atob(RAW_FREQ_B64);
                if (bin.length !== baseDictAlpha.length * 3) return;
                for (let i = 0; i < baseDictAlpha.length; i++) {
                    const off = i * 3;
                    const v = bin.charCodeAt(off) | (bin.charCodeAt(off + 1) << 8) | (bin.charCodeAt(off + 2) << 16);
                    wordFreqScaledMap.set(baseDictAlpha[i], v);
                }
            } catch {}
        })();

        function getWordFreqScaled(w) {
            return wordFreqScaledMap.get(w) ?? CUSTOM_WORD_DEFAULT_FREQ_SCALED;
        }

        function getWordFreq(w) {
            return getWordFreqScaled(w) / 100000;
        }

        function commonCmp(a, b) {
            const diff = getWordFreqScaled(b) - getWordFreqScaled(a);
            return diff !== 0 ? diff : alphaCmp(a, b);
        }

        function freqTierLabel(zipf) {
            if (zipf >= 5.5) return 'very common';
            if (zipf >= 4.2) return 'common';
            if (zipf >= 3.0) return 'familiar';
            if (zipf >= 1.8) return 'uncommon';
            if (zipf >= 1.0) return 'rare';
            return 'obscure';
        }

        function formatFreqTooltip(word) {
            const z = getWordFreq(word);
            const r = fullDictIndex.get(word);
            const rankPart = r !== undefined ? ` · rank #${(r + 1).toLocaleString()} / ${fullDictionary.length.toLocaleString()}` : '';
            return `Word frequency: Zipf ${z.toFixed(2)} (${freqTierLabel(z)}${rankPart})`;
        }

        function appendFreqBadgeIfCommonMode(wordDiv, word) {
            if (sortMode !== 'common') return;
            const z = getWordFreq(word);
            const r = fullDictIndex.get(word);
            const tag = document.createElement('span');
            tag.className = 'freq-tag';
            tag.textContent = `${freqTierLabel(z)} · ${z.toFixed(2)}`;
            if (r !== undefined) {
                tag.title = `Frequency rank #${(r + 1).toLocaleString()} of ${fullDictionary.length.toLocaleString()} (Zipf ${z.toFixed(2)})`;
            }
            wordDiv.appendChild(tag);
        }

        // ---- Local IndexedDB Storage (Answers + Binary Lazy Tree Cache + Result Cache) ----
        const IDB_NAME = 'wordle_solver_universal_v1';
        const IDB_STORE = 'kv';
        const MAX_TREE_NODES = 1500000;
        const MAX_BAKED_TREE_NODES = 160000;
        const PAGE_SIZE = 10;
        const TOP_K = 20;
        const CACHE_MIN_ANSWERS = 2;
        const CACHE_MAX_ENTRIES = 256;
        const AUTO_ALL_MAX_ANSWERS = 45;
        const POS_METRICS_MAX_ENTRIES = 64;

        let idbPromise = null;
        function openDb() {
            if (idbPromise) return idbPromise;
            idbPromise = new Promise((resolve) => {
                let done = false;
                const finish = (val) => { if (!done) { done = true; resolve(val); } };
                const timer = setTimeout(() => finish(null), 600);
                try {
                    if (typeof indexedDB === 'undefined') { clearTimeout(timer); finish(null); return; }
                    const req = indexedDB.open(IDB_NAME, 1);
                    req.onupgradeneeded = () => {
                        try {
                            if (!req.result.objectStoreNames.contains(IDB_STORE)) {
                                req.result.createObjectStore(IDB_STORE);
                            }
                        } catch {}
                    };
                    req.onsuccess = () => { clearTimeout(timer); finish(req.result); };
                    req.onerror = () => { clearTimeout(timer); finish(null); };
                    req.onblocked = () => { clearTimeout(timer); finish(null); };
                } catch {
                    clearTimeout(timer);
                    finish(null);
                }
            });
            return idbPromise;
        }
        async function idbGet(key) {
            const db = await openDb();
            if (!db) return null;
            return new Promise((resolve) => {
                let done = false;
                const finish = (val) => { if (!done) { done = true; resolve(val); } };
                const timer = setTimeout(() => finish(null), 600);
                try {
                    const tx = db.transaction(IDB_STORE, 'readonly');
                    const req = tx.objectStore(IDB_STORE).get(key);
                    req.onsuccess = () => { clearTimeout(timer); finish(req.result ?? null); };
                    req.onerror = () => { clearTimeout(timer); finish(null); };
                } catch { clearTimeout(timer); finish(null); }
            });
        }
        async function idbSet(key, value) {
            const db = await openDb();
            if (!db) return;
            return new Promise((resolve) => {
                try {
                    const tx = db.transaction(IDB_STORE, 'readwrite');
                    tx.objectStore(IDB_STORE).put(value, key);
                    tx.oncomplete = () => resolve();
                    tx.onerror = () => resolve();
                } catch { resolve(); }
            });
        }
        async function idbDelete(key) {
            const db = await openDb();
            if (!db) return;
            return new Promise((resolve) => {
                try {
                    const tx = db.transaction(IDB_STORE, 'readwrite');
                    tx.objectStore(IDB_STORE).delete(key);
                    tx.oncomplete = () => resolve();
                    tx.onerror = () => resolve();
                } catch { resolve(); }
            });
        }

        // In-memory persistent tree cache: dictHash + Map<hexKey, [value, meta]> + seedWords
        let treeCache = { dictHash: '', entries: new Map(), seedWords: [], packedBytes: new Uint8Array(0) };
        let treeCacheDirty = false;
        let savedHtmlFileHandle = null;
        let resultCache = {};
        let posMetricsStore = {};
        let preseededTurn1 = {
            baseAnswers: [],
            baseAnswerSet: new Set(),
            ansHash: '',
            dictHash: '',
            l1Bytes: null,
            l2Bytes: null
        };
        let bootstrapPending = !!(PRESEEDED_TURN1_L1_B64 || PRESEEDED_TURN1_L2_B64);
        let allAnswers = [...defaultAnswers];
        let allAnswerCodes = [];
        let customAnswers = [];
        let fullDictionary = [];
        let fullDictionaryAlpha = [];
        let fullDictCodes = [];
        let fullDictIndex = new Map();

        let remainingAnswers = [];
        let remainingCodes = [];
        let guessHistory = [];
        let isBackupMode = false;
        let isGameSolved = false;
        let solvedWord = null;

        let sortMode = 'l1'; // 'common' | 'alpha' | 'l1' | 'l2' | 'entropy'
        let currentPage = 1;
        let guessFilter = '';
        let posExactL1 = new Map(); // word -> { word, g, objVal, total, hist }
        let posExactL2 = new Map(); // word -> { word, g, objVal, total, hist }
        let posEntropySorted = null; // cached full-dictionary sorted entropy array for current position
        let posRankedSet = null;    // Set<number> of splitting/target guess indices for current position
        let posNonSplit = { l1: null, l2: null }; // O(1) shared exact result for all non-splitting guesses
        let posAllCached = { l1: false, l2: false };
        let posSortedAll = { l1: null, l2: null }; // cached full-dictionary sorted arrays once all cached
        let globalFrontier = { l1: { k: 0, list: [] }, l2: { k: 0, list: [] } };
        let pool = null;       // persistent position+objective worker pool
        let activeJob = null;  // currently running page/frontier/all-eval job on `pool`
        let nextJobId = 0;
        let clearConfirmPending = false;
        let clearConfirmTimer = null;

        let plainWasmModule = null;
        let sharedWasmModule = undefined;
        let sharedWasmBroken = false;
        let workerBlobUrl = null;

        let nextPoolReqId = 0;

        const input = document.getElementById('word-input');

        // ---- Text-box auto-select preference: 4-state saturating counter (like a 2-bit branch predictor) ----
        //   0 = strongly select   1 = weakly select   2 = weakly don't select   3 = strongly don't select
        // Every tap/click nudges it one step: mouse -> toward select, finger/pen -> toward don't select.
        // It takes two consistent inputs to cross over from a strong state, so one stray tap doesn't flip it.
        const FOCUS_PREF_KEY = 'wordle_focus_pref_v1';
        const FOCUS_PREF_DEFAULT = 1; // default: select the text box (weakly)
        let focusPref = FOCUS_PREF_DEFAULT;
        try {
            const saved = parseInt(localStorage.getItem(FOCUS_PREF_KEY), 10);
            if (saved >= 0 && saved <= 3) focusPref = saved;
        } catch {}
        function nudgeFocusPref(pointerType) {
            let next = focusPref;
            if (pointerType === 'mouse') next = Math.max(0, focusPref - 1);
            else if (pointerType === 'touch' || pointerType === 'pen') next = Math.min(3, focusPref + 1);
            else return;
            if (next === focusPref) return;
            focusPref = next;
            try { localStorage.setItem(FOCUS_PREF_KEY, String(focusPref)); } catch {}
        }
        // Capture phase: runs before any button/card click handler, so the current tap already counts.
        document.addEventListener('pointerdown', (e) => nudgeFocusPref(e.pointerType), { capture: true, passive: true });
        function maybeFocusInput() {
            if (focusPref <= 1) input.focus({ preventScroll: true });
        }
        const tiles = document.querySelectorAll('.tile');
        const countDisplay = document.getElementById('count');
        const turnPill = document.getElementById('turn-pill');
        const filterPill = document.getElementById('filter-pill');
        const pagerTop = document.getElementById('pager-top');
        const pagerBottom = document.getElementById('pager-bottom');
        const pagerSummary = document.getElementById('pager-summary');
        const pageJumpInput = document.getElementById('page-jump-input');
        const pageTotalLabel = document.getElementById('page-total-label');
        const wordListDisplay = document.getElementById('word-list');
        const historyListDisplay = document.getElementById('history-list');
        const undoBtn = document.getElementById('undo-btn');
        const statusDisplay = document.getElementById('status');
        const solvedBanner = document.getElementById('solved-banner');
        const backupBanner = document.getElementById('backup-banner');

        const colors = ['var(--gray)', 'var(--yellow)', 'var(--green)'];
        const CUM_COLORS = ['', '#1b8a42', '#3ca34d', '#538d4e', '#b59f3b', '#d47d34', '#c84b38', '#8f1d2c'];

        let toastTimer = null;
        function showToast(text, isError = false) {
            const el = document.getElementById('toast');
            el.textContent = text;
            el.className = isError ? 'toast error visible' : 'toast visible';
            if (toastTimer) clearTimeout(toastTimer);
            toastTimer = setTimeout(() => { el.classList.remove('visible'); }, 3200);
        }

        let feedbackTimer = null;
        function showDbFeedback(text, isError = false) {
            const fb = document.getElementById('db-feedback');
            if (fb) {
                fb.style.color = isError ? '#ff6b6b' : '#5cf55a';
                fb.textContent = text;
                if (feedbackTimer) clearTimeout(feedbackTimer);
                feedbackTimer = setTimeout(() => { fb.textContent = ''; }, 4000);
            }
            showToast(text, isError);
        }

        function toCodes(words) {
            return words.map(w => [w.charCodeAt(0), w.charCodeAt(1), w.charCodeAt(2), w.charCodeAt(3), w.charCodeAt(4)]);
        }

        function fnvHash(str) {
            let h1 = 0x811c9dc5, h2 = 0x01000193;
            for (let i = 0; i < str.length; i++) {
                const c = str.charCodeAt(i);
                h1 = Math.imul(h1 ^ c, 0x01000193) >>> 0;
                h2 = Math.imul(h2 ^ (c + 17), 0x85ebca6b) >>> 0;
            }
            return h1.toString(16).padStart(8, '0') + h2.toString(16).padStart(8, '0');
        }

        function currentDictHash() {
            return fnvHash(fullDictionaryAlpha.join(','));
        }

        function searchKey() {
            return fnvHash(remainingAnswers.join(',') + '|' + fullDictionary.join(',') + '|' + TOP_K)
                + ':' + remainingAnswers.length + ':' + fullDictionary.length;
        }

        function mergeDeltaBytesIntoTreeCache(bytesList) {
            let changed = 0;
            const entries = treeCache.entries;
            for (const bytes of bytesList) {
                if (!bytes || bytes.byteLength < 24) continue;
                const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
                const count = (bytes.byteLength / 24) | 0;
                for (let i = 0; i < count; i++) {
                    const off = i * 24;
                    const k0 = dv.getUint32(off, true);
                    const k1 = dv.getUint32(off + 4, true);
                    const k2 = dv.getUint32(off + 8, true);
                    const k3 = dv.getUint32(off + 12, true);
                    const key = k0 + ':' + k1 + ':' + k2 + ':' + k3;
                    const val = dv.getUint32(off + 16, true);
                    const meta = dv.getUint32(off + 20, true);
                    const isExact = (meta & 0x80000000) !== 0;
                    const prev = entries.get(key);
                    if (!prev) {
                        entries.set(key, [val, meta, k0, k1, k2, k3]);
                        changed++;
                    } else {
                        const prevExact = (prev[1] & 0x80000000) !== 0;
                        // Prefer canonical (tie-broken: most common, then A-Z) exact entries over legacy ones.
                        const prevCanon = prevExact && (prev[1] & 0x40000000) !== 0;
                        const isCanon = isExact && (meta & 0x40000000) !== 0;
                        if ((!prevExact && isExact) || (!prevExact && !isExact && val > prev[0]) || (prevExact && isCanon && !prevCanon)) {
                            prev[0] = val;
                            prev[1] = meta;
                            changed++;
                        }
                    }
                }
            }
            if (entries.size > MAX_TREE_NODES) {
                let drop = entries.size - MAX_TREE_NODES;
                for (const [k, v] of entries) {
                    if (drop <= 0) break;
                    if ((v[1] & 0x80000000) === 0) {
                        entries.delete(k);
                        drop--;
                    }
                }
            }
            if (changed > 0) {
                treeCacheDirty = true;
                treePackPending = true;
                document.getElementById('tree-nodes-count').textContent = entries.size.toLocaleString();
                if (treeSaveTimer) clearTimeout(treeSaveTimer);
                treeSaveTimer = setTimeout(() => {
                    treeSaveTimer = null;
                    ensureTreePacked();
                    idbSet('tree_cache_v2', {
                        dictHash: treeCache.dictHash,
                        seedWords: treeCache.seedWords,
                        bytes: treeCache.packedBytes
                    });
                }, 2000);
            }
        }

        // Repack the in-memory tree map into the 24-byte binary form only when someone needs it
        // (worker init, IndexedDB save, Add as Default) instead of on every live delta.
        let treePackPending = false;
        let treeSaveTimer = null;
        function ensureTreePacked() {
            if (!treePackPending) return treeCache.packedBytes;
            treePackPending = false;
            const entries = treeCache.entries;
            const out = new Uint8Array(entries.size * 24);
            const dv = new DataView(out.buffer);
            let idx = 0;
            for (const v of entries.values()) {
                const off = idx * 24;
                dv.setUint32(off, v[2], true);
                dv.setUint32(off + 4, v[3], true);
                dv.setUint32(off + 8, v[4], true);
                dv.setUint32(off + 12, v[5], true);
                dv.setUint32(off + 16, v[0], true);
                dv.setUint32(off + 20, v[1], true);
                idx++;
            }
            treeCache.packedBytes = out;
            return out;
        }

        // ---- Persistent exact results for individual answer groups (IndexedDB 'subset_results_v1') ----
        // Keyed by the group's actual words (not indices), so results survive adding/removing custom words.
        const SUBSET_STORE_MAX = 300000;
        let subsetResultStore = new Map();
        let subsetStoreTimer = null;
        function subsetStoreKey(obj, prior, words) {
            return turnHistory.orderHash + '|' + obj + '|' + prior + '|' + words.length + ':' + fnvHash(words.join(','));
        }
        function scheduleSubsetStoreSave() {
            if (subsetStoreTimer) return;
            subsetStoreTimer = setTimeout(() => {
                subsetStoreTimer = null;
                if (subsetResultStore.size > SUBSET_STORE_MAX) {
                    let drop = subsetResultStore.size - SUBSET_STORE_MAX;
                    for (const k of subsetResultStore.keys()) {
                        if (drop-- <= 0) break;
                        subsetResultStore.delete(k);
                    }
                }
                idbSet('subset_results_v1', subsetResultStore);
            }, 1500);
        }

        function hydrateTreeCacheFromPacked(saved, expectedDictHash) {
            treeCache = { dictHash: expectedDictHash, entries: new Map(), seedWords: [], packedBytes: new Uint8Array(0) };
            if (!saved || saved.dictHash !== expectedDictHash || !saved.bytes) return;
            const bytes = saved.bytes instanceof Uint8Array ? saved.bytes : new Uint8Array(saved.bytes);
            const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
            const count = (bytes.byteLength / 24) | 0;
            for (let i = 0; i < count; i++) {
                const off = i * 24;
                const k0 = dv.getUint32(off, true);
                const k1 = dv.getUint32(off + 4, true);
                const k2 = dv.getUint32(off + 8, true);
                const k3 = dv.getUint32(off + 12, true);
                const val = dv.getUint32(off + 16, true);
                const meta = dv.getUint32(off + 20, true);
                treeCache.entries.set(k0 + ':' + k1 + ':' + k2 + ':' + k3, [val, meta, k0, k1, k2, k3]);
            }
            treeCache.seedWords = Array.isArray(saved.seedWords) ? saved.seedWords : [];
            treeCache.packedBytes = bytes;
            treePackPending = false;
            document.getElementById('tree-nodes-count').textContent = treeCache.entries.size.toLocaleString();
        }

        // Structured cloning preserves shared references to a version's bitset.
        // Retain two snapshots per guess/objective in addition to the HTML baseline.
        let turnHistory = null, liveVersion = null, historyTimer = null;
        function answerVersion(words) {
            const bits = new Uint8Array(Math.ceil(fullDictionary.length / 8));
            for (const w of words) {
                const i = fullDictIndex.get(w);
                bits[i >> 3] |= 1 << (i & 7);
            }
            return { bits, count: words.length };
        }

        function containsGuess(version, g) {
            return (version.bits[g >> 3] >> (g & 7)) & 1;
        }

        function currentVersion() {
            if (liveVersion?.words !== remainingAnswers) {
                liveVersion = { words: remainingAnswers, version: answerVersion(remainingAnswers) };
            }
            return liveVersion.version;
        }

        function sameVersion(a, b) {
            return a === b || (a.count === b.count && a.bits.length === b.bits.length
                && a.bits.every((v, i) => v === b.bits[i]));
        }

        function saveHistory() {
            clearTimeout(historyTimer);
            historyTimer = null;
            return idbSet('turn_history_v1', turnHistory);
        }

        function rememberTurn(obj, g, objVal, total, hist, heights) {
            if (guessHistory.length || isBackupMode || !turnHistory || !heights) return;
            // A clipped histogram cannot certify the next delta.
            if (hist.length >= 16 || heights.length !== 243 || hist.reduce((a,b) => a + b, 0) !== remainingAnswers.length
                || hist.reduce((s,n,d) => s + n*d, 0) !== total
                || hist.reduce((s,n,d) => s + n*(obj ? d*d : d), 0) !== objVal) return;
            const version = currentVersion();
            const records = turnHistory.maps[obj];
            const previous = (records.get(g) || []).find(r => !sameVersion(r.version, version));
            const record = { version, objVal, total, hist, heights };
            records.set(g, previous ? [record, previous] : [record]);
            if (!historyTimer) historyTimer = setTimeout(saveHistory, 1500);
        }

        function changeSet(ctx, version) {
            let change = ctx.deltas.get(version);
            if (change) return change;
            const added = [], removed = [];
            for (let i = 0; i < version.bits.length; i++) {
                let changed = version.bits[i] ^ ctx.current.bits[i];
                while (changed) {
                    const g = i * 8 + 31 - Math.clz32(changed & -changed);
                    (containsGuess(ctx.current, g) ? added : removed).push(g);
                    changed &= changed - 1;
                }
            }
            change = { version, added, removed, size: added.length + removed.length };
            ctx.deltas.set(version, change);
            return change;
        }

        function references(ctx, g, force) {
            const refs = [];
            for (const record of turnHistory.maps[ctx.obj].get(g) || []) {
                const delta = changeSet(ctx, record.version);
                if (force && !delta.size) continue;
                refs.push({ delta, record });
            }
            refs.push({ delta: ctx.original, record: null });
            return refs;
        }

        // Choose the cheapest delta independently of which references tightened
        // the bounds. All workers use the same sorted union of required words.
        function prepareLazySources(ctx, ids, force) {
            const extra = new Set();
            ctx.sources = new Map();
            for (const g of ids) {
                const refs = references(ctx, g, force);
                const best = refs.reduce((a, b) => b.delta.size < a.delta.size ? b : a);
                ctx.sources.set(g, best);
                for (const old of best.delta.removed) extra.add(fullDictionary[old]);
            }
            ctx.unionAnswers = extra.size ? remainingAnswers.concat([...extra]).sort(alphaCmp) : remainingAnswers;
            ctx.unionCodes = extra.size ? toCodes(ctx.unionAnswers) : remainingCodes;
            ctx.unionG = ctx.unionAnswers.map(w => fullDictIndex.get(w));
            ctx.customTargets = extra.size ? { words: ctx.unionAnswers, codes: ctx.unionCodes } : null;
        }

        function syncWordPools() {
            allAnswers = Array.from(new Set(allAnswers)).sort(alphaCmp);
            allAnswerCodes = toCodes(allAnswers);
            customAnswers = allAnswers.filter(w => !defaultAnswerSet.has(w)).sort(alphaCmp);
            const unionWords = Array.from(new Set([...allAnswers, ...extraGuesses]));
            fullDictionaryAlpha = unionWords.slice().sort(alphaCmp);
            fullDictionary = unionWords.sort(commonCmp);
            fullDictCodes = toCodes(fullDictionary);
            fullDictIndex = new Map();
            fullDictionary.forEach((w, i) => fullDictIndex.set(w, i));
            liveVersion = null;
            const dictionary = fullDictionary.join(',');
            if (turnHistory?.dictionary !== dictionary) {
                clearTimeout(historyTimer);
                historyTimer = null;
                turnHistory = { dictionary, orderHash: fnvHash(dictionary), maps: [new Map(), new Map()] };
            }

            const dh = currentDictHash();
            if (treeCache.dictHash && treeCache.dictHash !== dh) {
                treeCache = { dictHash: dh, entries: new Map(), seedWords: [], packedBytes: new Uint8Array(0) };
                document.getElementById('tree-nodes-count').textContent = '0';
            } else if (!treeCache.dictHash) {
                treeCache.dictHash = dh;
            }
            updateDbStatsUI();
        }

        function updateHtmlTargetStatusUI() {
            const labelEl = document.getElementById('html-link-label');
            const relinkBtn = document.getElementById('relink-html-btn');
            if (!labelEl) return;
            if (window.location.protocol.startsWith('http')) {
                labelEl.textContent = 'Auto-Sync';
                if (relinkBtn) relinkBtn.style.display = 'none';
            } else if (savedHtmlFileHandle && savedHtmlFileHandle.name) {
                labelEl.textContent = `Linked (${savedHtmlFileHandle.name})`;
                if (relinkBtn) relinkBtn.style.display = 'inline-block';
            } else if (typeof window.showSaveFilePicker === 'function') {
                labelEl.textContent = 'Select HTML on first save';
                if (relinkBtn) relinkBtn.style.display = 'none';
            } else {
                labelEl.textContent = 'Saves updated HTML';
                if (relinkBtn) relinkBtn.style.display = 'none';
            }
        }

        function updateDbStatsUI() {
            const hasCustom = customAnswers.length > 0;
            const customCountStr = customAnswers.length.toLocaleString();
            document.getElementById('total-answers-count').textContent = allAnswers.length.toLocaleString();
            const defCountEl = document.getElementById('default-answers-count');
            if (defCountEl) defCountEl.textContent = defaultAnswers.length.toLocaleString();
            document.getElementById('custom-answers-count').textContent = customCountStr;
            document.getElementById('custom-count-panel').textContent = customCountStr;
            document.getElementById('custom-badge').style.display = hasCustom ? 'inline-block' : 'none';

            const addAsDefaultBtn = document.getElementById('add-as-default-btn');
            const clearCustomBtn = document.getElementById('clear-custom-btn');
            if (addAsDefaultBtn) addAsDefaultBtn.disabled = !hasCustom;
            if (clearCustomBtn) clearCustomBtn.disabled = !hasCustom;
            updateHtmlTargetStatusUI();

            const poolModeBadgeEl = document.getElementById('pool-mode-badge');
            if (isBackupMode) {
                poolModeBadgeEl.className = 'badge-mode badge-mode-backup';
                poolModeBadgeEl.textContent = 'Backup Pool Active';
            } else {
                poolModeBadgeEl.className = 'badge-mode badge-mode-normal';
                poolModeBadgeEl.textContent = 'Standard Pool';
            }

            const listEl = document.getElementById('custom-words-list');
            if (!hasCustom) {
                listEl.innerHTML = '<em style="color:#666; font-size:0.84rem; padding:4px;">No custom words added yet.</em>';
            } else {
                listEl.innerHTML = '';
                customAnswers.forEach(word => {
                    const chip = document.createElement('div');
                    chip.className = 'custom-word-chip';
                    chip.appendChild(document.createTextNode(word + ' '));
                    const btn = document.createElement('button');
                    btn.title = `Remove ${word}`;
                    btn.innerHTML = '&times;';
                    btn.onclick = () => removeCustomWord(word);
                    chip.appendChild(btn);
                    listEl.appendChild(chip);
                });
            }
        }

        function toggleDbPanel() {
            const panel = document.getElementById('db-panel');
            panel.style.display = panel.style.display === 'none' ? 'block' : 'none';
        }

        async function persistAnswersLocal() {
            await Promise.all([
                idbSet('custom_answers_v1', customAnswers),
                idbSet('answers_v1', allAnswers)
            ]);
            try {
                localStorage.setItem('wordle_custom_answers_fallback_v1', JSON.stringify(customAnswers));
                localStorage.setItem('wordle_answers_fallback_v1', JSON.stringify(allAnswers));
            } catch {}
        }

        function getCurrentHtmlFileName() {
            try {
                const raw = decodeURIComponent((window.location.pathname || '').split('/').pop() || '').trim();
                if (raw && /\.html?$/i.test(raw)) return raw;
            } catch {}
            return 'wordle solver.html';
        }

        function bytesToBase64(bytes) {
            const CHUNK = 0x8000;
            const parts = [];
            for (let i = 0; i < bytes.length; i += CHUNK) {
                parts.push(String.fromCharCode.apply(null, bytes.subarray(i, i + CHUNK)));
            }
            return btoa(parts.join(''));
        }

        async function deflateBytesB64(bytes) {
            if (!bytes || !bytes.byteLength || typeof CompressionStream !== 'function') return null;
            try {
                const stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream('deflate'));
                const buf = await new Response(stream).arrayBuffer();
                return bytesToBase64(new Uint8Array(buf));
            } catch {
                return null;
            }
        }

        function encodeFreqBytesB64(dictAlpha) {
            const freqBytes = new Uint8Array(dictAlpha.length * 3);
            for (let i = 0; i < dictAlpha.length; i++) {
                const val = Math.max(0, Math.min(0xFFFFFF, getWordFreqScaled(dictAlpha[i]) | 0));
                const off = i * 3;
                freqBytes[off] = val & 0xFF;
                freqBytes[off + 1] = (val >> 8) & 0xFF;
                freqBytes[off + 2] = (val >> 16) & 0xFF;
            }
            return bytesToBase64(freqBytes);
        }

        function packCurrentTurn1AllBytes(dictWords, obj) {
            const out = new Uint8Array(dictWords.length * 24);
            const dv = new DataView(out.buffer);
            for (let g = 0; g < dictWords.length; g++) {
                const rec = getExactMetric(dictWords[g], obj);
                if (!rec || !rec.total) return null;
                const off = g * 24;
                dv.setUint32(off, rec.objVal >>> 0, true);
                dv.setUint32(off + 4, rec.total >>> 0, true);
                for (let d = 1; d <= 8; d++) {
                    const c = d === 8
                        ? rec.hist.slice(8).reduce((acc, v) => acc + (v || 0), 0)
                        : (rec.hist[d] || 0);
                    dv.setUint16(off + 8 + (d - 1) * 2, Math.min(0xFFFF, c >>> 0), true);
                }
            }
            return out;
        }

        function replaceDataSlot(src, slotName, serializedJsLiteral) {
            const openTag = '/*__' + slotName + '_START__*/';
            const closeTag = '/*__' + slotName + '_END__*/';
            const i = src.indexOf(openTag);
            const j = i >= 0 ? src.indexOf(closeTag, i + openTag.length) : -1;
            if (i < 0 || j < 0) throw new Error('Missing template slot: ' + slotName);
            return src.slice(0, i + openTag.length) + serializedJsLiteral + src.slice(j);
        }

        function isPreseededOpeningValidFor(objData, answersArr, ansHash) {
            if (!objData || !Array.isArray(objData.top) || objData.top.length === 0) return false;
            if (typeof objData.n === 'number' && objData.n !== answersArr.length) return false;
            if (objData.ansHash && objData.ansHash !== ansHash) return false;
            const hist = objData.top[0] && objData.top[0].hist;
            if (Array.isArray(hist)) {
                const histSum = hist.reduce((acc, v) => acc + (v || 0), 0);
                if (histSum > 0 && histSum !== answersArr.length) return false;
            }
            return true;
        }

        async function buildUpdatedHtmlSource(nextDefaults) {
            ensureTreePacked();
            const sortedDefaults = Array.from(new Set(nextDefaults)).sort(alphaCmp);
            const nextAnswersStr = sortedDefaults.join(' ');
            const nextAnsHash = fnvHash(sortedDefaults.join(','));
            const nextBaseDictAlpha = Array.from(new Set([...sortedDefaults, ...extraGuesses])).sort(alphaCmp);
            const nextDictHash = fnvHash(nextBaseDictAlpha.join(','));
            const nextFreqB64 = encodeFreqBytesB64(nextBaseDictAlpha);

            const nextFullDict = nextBaseDictAlpha.slice().sort(commonCmp);
            const nextDefaultKey = fnvHash(sortedDefaults.join(',') + '|' + nextFullDict.join(',') + '|' + TOP_K)
                + ':' + sortedDefaults.length + ':' + nextFullDict.length;
            const nextDefaultKeyL2 = `${nextDefaultKey}:obj1:p0:k${TOP_K}`;

            let nextOpeningL1 = null;
            if (resultCache[nextDefaultKey] && Array.isArray(resultCache[nextDefaultKey].top) && resultCache[nextDefaultKey].top.length > 0) {
                const hit = resultCache[nextDefaultKey];
                nextOpeningL1 = {
                    ansHash: nextAnsHash,
                    n: sortedDefaults.length,
                    total: hit.total,
                    elapsed_secs: hit.secs || 0,
                    threads: hit.threads || 1,
                    top: hit.top
                };
            } else if (isPreseededOpeningValidFor(PRESEEDED_OPENING, sortedDefaults, nextAnsHash)) {
                nextOpeningL1 = { ...PRESEEDED_OPENING, ansHash: nextAnsHash, n: sortedDefaults.length };
            }

            let nextOpeningL2 = null;
            if (resultCache[nextDefaultKeyL2] && Array.isArray(resultCache[nextDefaultKeyL2].top) && resultCache[nextDefaultKeyL2].top.length > 0) {
                const hit2 = resultCache[nextDefaultKeyL2];
                nextOpeningL2 = {
                    ansHash: nextAnsHash,
                    n: sortedDefaults.length,
                    total: hit2.total,
                    elapsed_secs: hit2.secs || 0,
                    threads: hit2.threads || 1,
                    top: hit2.top
                };
            } else if (isPreseededOpeningValidFor(PRESEEDED_OPENING_L2, sortedDefaults, nextAnsHash)) {
                nextOpeningL2 = { ...PRESEEDED_OPENING_L2, ansHash: nextAnsHash, n: sortedDefaults.length };
            }

            const existingPreTreeHash = PRESEEDED_TREE_DICT_HASH || fnvHash(extraGuesses.join(','));
            let nextTreeB64 = PRESEEDED_TREE_B64;
            let nextTreeHash = PRESEEDED_TREE_DICT_HASH;
            // Never dump bloated local IndexedDB tree growth into HTML; keep only compact top-openers subtree (<= MAX_BAKED_TREE_NODES)!
            if (existingPreTreeHash !== nextDictHash) {
                if (treeCache.dictHash === nextDictHash
                    && treeCache.entries.size > 0
                    && treeCache.entries.size <= MAX_BAKED_TREE_NODES
                    && treeCache.packedBytes
                    && treeCache.packedBytes.byteLength >= 24) {
                    const compressedB64 = await deflateBytesB64(treeCache.packedBytes);
                    nextTreeB64 = compressedB64 || '';
                    nextTreeHash = compressedB64 ? nextDictHash : '';
                } else {
                    nextTreeB64 = '';
                    nextTreeHash = '';
                }
            } else if (!PRESEEDED_TREE_B64
                && treeCacheDirty
                && treeCache.dictHash === nextDictHash
                && treeCache.entries.size > 0
                && treeCache.entries.size <= MAX_BAKED_TREE_NODES
                && treeCache.packedBytes
                && treeCache.packedBytes.byteLength >= 24) {
                const compressedB64 = await deflateBytesB64(treeCache.packedBytes);
                if (compressedB64) {
                    nextTreeB64 = compressedB64;
                    nextTreeHash = nextDictHash;
                    treeCacheDirty = false;
                }
            }

            const nextFullDictHash = fnvHash(nextFullDict.join(','));
            let nextTurn1L1B64 = PRESEEDED_TURN1_L1_B64;
            let nextTurn1L2B64 = PRESEEDED_TURN1_L2_B64;
            let nextTurn1Meta = PRESEEDED_TURN1_META;
            let freshTurn1Bytes = null;

            const canPackFreshTurn1 = guessHistory.length === 0
                && !isBackupMode
                && posAllCached.l1
                && posAllCached.l2
                && fnvHash(remainingAnswers.join(',')) === nextAnsHash
                && fnvHash(fullDictionary.join(',')) === nextFullDictHash;
            if (canPackFreshTurn1) {
                const b1 = packCurrentTurn1AllBytes(nextFullDict, 0);
                const b2 = packCurrentTurn1AllBytes(nextFullDict, 1);
                if (b1 && b2) {
                    const [z1, z2] = await Promise.all([deflateBytesB64(b1), deflateBytesB64(b2)]);
                    if (z1 && z2) {
                        nextTurn1L1B64 = z1;
                        nextTurn1L2B64 = z2;
                        nextTurn1Meta = { baseN: sortedDefaults.length, added: [], removed: [] };
                        freshTurn1Bytes = { l1Bytes: b1, l2Bytes: b2, ansHash: nextAnsHash, dictHash: nextFullDictHash };
                    }
                }
            } else if ((PRESEEDED_TURN1_L1_B64 || PRESEEDED_TURN1_L2_B64)
                && preseededTurn1.dictHash === nextFullDictHash
                && Array.isArray(preseededTurn1.baseAnswers)
                && preseededTurn1.baseAnswers.length > 0) {
                const nextSet = new Set(sortedDefaults);
                const added = sortedDefaults.filter(w => !preseededTurn1.baseAnswerSet.has(w));
                const removed = preseededTurn1.baseAnswers.filter(w => !nextSet.has(w));
                nextTurn1Meta = { baseN: preseededTurn1.baseAnswers.length, added, removed };
            } else if (preseededTurn1.dictHash && preseededTurn1.dictHash !== nextFullDictHash) {
                nextTurn1L1B64 = '';
                nextTurn1L2B64 = '';
                nextTurn1Meta = null;
            }

            let mainScript = document.getElementById('main-app-script').textContent;
            mainScript = replaceDataSlot(mainScript, 'ANSWERS_DATA', JSON.stringify(nextAnswersStr));
            mainScript = replaceDataSlot(mainScript, 'FREQS_DATA', JSON.stringify(nextFreqB64));
            mainScript = replaceDataSlot(mainScript, 'TREE_DATA', JSON.stringify(nextTreeB64));
            mainScript = replaceDataSlot(mainScript, 'TREE_HASH', JSON.stringify(nextTreeHash));
            mainScript = replaceDataSlot(mainScript, 'OPENING_L1', JSON.stringify(nextOpeningL1));
            mainScript = replaceDataSlot(mainScript, 'OPENING_L2', JSON.stringify(nextOpeningL2));
            mainScript = replaceDataSlot(mainScript, 'TURN1_L1', JSON.stringify(nextTurn1L1B64));
            mainScript = replaceDataSlot(mainScript, 'TURN1_L2', JSON.stringify(nextTurn1L2B64));
            mainScript = replaceDataSlot(mainScript, 'TURN1_META', JSON.stringify(nextTurn1Meta));

            const headPrefix = [
                '<!DOCTYPE html>',
                '<html lang="en">',
                '<head>',
                '    <meta charset="UTF-8">',
                '    <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">',
                '    <meta name="apple-mobile-web-app-capable" content="yes">',
                '    <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">',
                '    <meta name="apple-mobile-web-app-title" content="wordle solver">',
                '    <meta name="theme-color" content="#121213">',
                '    <title>wordle solver</title>',
                '    <style id="app-styles">' + document.getElementById('app-styles').textContent + '</style>',
                '</head>',
                '<body>'
            ].join('\n');
            const bodyShell = document.getElementById('clean-body-shell').textContent;
            const workerSrc = document.getElementById('exact-worker-src').textContent;
            const closeScript = '</' + 'script>';

            return {
                html: headPrefix
                    + bodyShell
                    + '    <script type="text/plain" id="clean-body-shell">' + bodyShell + closeScript + '\n'
                    + '    <script type="text/plain" id="exact-worker-src">' + workerSrc + closeScript + '\n'
                    + '    <script id="main-app-script">' + mainScript + closeScript + '\n'
                    + '</body>\n</html>\n',
                nextAnswersStr,
                nextFreqB64,
                nextTreeB64,
                nextTreeHash,
                nextOpeningL1,
                nextOpeningL2,
                nextTurn1L1B64,
                nextTurn1L2B64,
                nextTurn1Meta,
                freshTurn1Bytes
            };
        }

        async function commitNewDefaultsInMemory(nextDefaults, bakedMeta = null) {
            defaultAnswers = Array.from(new Set(nextDefaults)).sort(alphaCmp);
            defaultAnswerSet = new Set(defaultAnswers);
            rawAnswers = defaultAnswers.join(' ');
            if (bakedMeta) {
                RAW_FREQ_B64 = bakedMeta.nextFreqB64;
                PRESEEDED_TREE_B64 = bakedMeta.nextTreeB64;
                PRESEEDED_TREE_DICT_HASH = bakedMeta.nextTreeHash;
                PRESEEDED_OPENING = bakedMeta.nextOpeningL1;
                PRESEEDED_OPENING_L2 = bakedMeta.nextOpeningL2;
                PRESEEDED_TURN1_L1_B64 = bakedMeta.nextTurn1L1B64;
                PRESEEDED_TURN1_L2_B64 = bakedMeta.nextTurn1L2B64;
                PRESEEDED_TURN1_META = bakedMeta.nextTurn1Meta;
                if (bakedMeta.freshTurn1Bytes) {
                    preseededTurn1 = {
                        baseAnswers: defaultAnswers.slice(),
                        baseAnswerSet: new Set(defaultAnswers),
                        ansHash: bakedMeta.freshTurn1Bytes.ansHash,
                        dictHash: bakedMeta.freshTurn1Bytes.dictHash,
                        l1Bytes: bakedMeta.freshTurn1Bytes.l1Bytes,
                        l2Bytes: bakedMeta.freshTurn1Bytes.l2Bytes
                    };
                } else if (!bakedMeta.nextTurn1L1B64 && !bakedMeta.nextTurn1L2B64) {
                    preseededTurn1 = {
                        baseAnswers: [],
                        baseAnswerSet: new Set(),
                        ansHash: '',
                        dictHash: '',
                        l1Bytes: null,
                        l2Bytes: null
                    };
                }
            }
            for (const w of defaultAnswers) {
                if (!wordFreqScaledMap.has(w)) wordFreqScaledMap.set(w, CUSTOM_WORD_DEFAULT_FREQ_SCALED);
            }
            allAnswers = Array.from(new Set([...defaultAnswers, ...allAnswers])).sort(alphaCmp);
            syncWordPools();
            applyFilters();
            await persistAnswersLocal();
        }

        function triggerBlobDownload(filename, content, mimeType) {
            const blob = new Blob([content], { type: mimeType });
            const url = URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.href = url;
            a.download = filename;
            document.body.appendChild(a);
            a.click();
            a.remove();
            setTimeout(() => URL.revokeObjectURL(url), 5000);
        }

        async function addCustomWordsAsDefault(forceSaveAs = false) {
            const nextDefaults = Array.from(new Set([...defaultAnswers, ...allAnswers])).sort(alphaCmp);
            const newlyPromoted = nextDefaults.filter(w => !defaultAnswerSet.has(w));
            if (newlyPromoted.length === 0 && !forceSaveAs) {
                showDbFeedback('No custom words to add as default.');
                return false;
            }

            if (window.location.protocol.startsWith('http') && !forceSaveAs) {
                try {
                    const resp = await fetch('/api/save-defaults', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ words: nextDefaults })
                    });
                    if (resp.ok) {
                        const data = await resp.json();
                        if (data && data.success) {
                            await commitNewDefaultsInMemory(nextDefaults);
                            showDbFeedback(
                                newlyPromoted.length === 1
                                    ? `Added "${newlyPromoted[0]}" as default!`
                                    : `Added ${newlyPromoted.length} custom words as default!`
                            );
                            return true;
                        }
                    }
                } catch {}
            }

            const suggestedName = getCurrentHtmlFileName();
            const canPickFile = typeof window.showSaveFilePicker === 'function';
            let handle = (!forceSaveAs && savedHtmlFileHandle) ? savedHtmlFileHandle : null;
            let usedStoredHandle = !!handle;

            if (handle) {
                try {
                    let perm = await handle.queryPermission({ mode: 'readwrite' });
                    if (perm !== 'granted') perm = await handle.requestPermission({ mode: 'readwrite' });
                    if (perm !== 'granted') {
                        showDbFeedback('Write permission was not granted.', true);
                        return false;
                    }
                } catch (err) {
                    if (err && err.name === 'AbortError') return false;
                    handle = null;
                    usedStoredHandle = false;
                    savedHtmlFileHandle = null;
                    idbDelete('html_file_handle_v1');
                    updateHtmlTargetStatusUI();
                }
            }

            if (!handle && canPickFile) {
                try {
                    handle = await window.showSaveFilePicker({
                        suggestedName,
                        types: [{
                            description: 'Single-File HTML Application',
                            accept: { 'text/html': ['.html', '.htm'] }
                        }]
                    });
                } catch (err) {
                    if (err && err.name === 'AbortError') return false;
                    handle = null;
                }
            }

            let baked;
            try {
                baked = await buildUpdatedHtmlSource(nextDefaults);
            } catch (err) {
                showDbFeedback('Failed to build updated HTML: ' + String(err), true);
                return false;
            }

            if (handle) {
                try {
                    const writable = await handle.createWritable();
                    await writable.write(baked.html);
                    await writable.close();
                    savedHtmlFileHandle = handle;
                    idbSet('html_file_handle_v1', handle);
                    await commitNewDefaultsInMemory(nextDefaults, baked);
                    showDbFeedback(
                        newlyPromoted.length === 0
                            ? `Saved default list (${nextDefaults.length.toLocaleString()} words) to "${handle.name}".`
                            : newlyPromoted.length === 1
                                ? `Added "${newlyPromoted[0]}" as default in "${handle.name}"!`
                                : `Added ${newlyPromoted.length} custom words as default in "${handle.name}"!`
                    );
                    return true;
                } catch (err) {
                    if (err && err.name === 'AbortError') return false;
                    if (usedStoredHandle) {
                        savedHtmlFileHandle = null;
                        idbDelete('html_file_handle_v1');
                        updateHtmlTargetStatusUI();
                        showDbFeedback('Linked HTML file moved — click "Add as Default" again to select it.', true);
                        return false;
                    }
                }
            }

            triggerBlobDownload(suggestedName, baked.html, 'text/html;charset=utf-8');
            await commitNewDefaultsInMemory(nextDefaults, baked);
            showDbFeedback(`Saved updated "${suggestedName}" with ${newlyPromoted.length} new default word(s).`);
            return true;
        }

        async function addWordToValidAnswers(rawText) {
            const words = (rawText || '').toUpperCase().split(/\s+/).filter(w => /^[A-Z]{5}$/.test(w));
            if (words.length === 0) {
                showDbFeedback('Enter at least one valid 5-letter word (A-Z).', true);
                return;
            }
            const existing = new Set(allAnswers);
            const added = [];
            for (const w of words) {
                if (!existing.has(w)) {
                    existing.add(w);
                    allAnswers.push(w);
                    added.push(w);
                }
            }
            syncWordPools();
            applyFilters();
            await persistAnswersLocal();
            const msg = added.length === 0
                ? 'Word(s) already present in valid answers.'
                : added.length === 1
                    ? `Added "${added[0]}" — use "Add as Default" in Manage Database to bake into HTML.`
                    : `Added ${added.length} words — use "Add as Default" in Manage Database to bake into HTML.`;
            showDbFeedback(msg);
        }

        async function removeCustomWord(word) {
            if (allAnswers.length <= 1) {
                showDbFeedback('Cannot remove the last remaining valid answer.', true);
                return;
            }
            allAnswers = allAnswers.filter(w => w !== word);
            syncWordPools();
            applyFilters();
            await persistAnswersLocal();
            showDbFeedback(`Removed "${word}" from custom added words.`);
        }

        function addManualWord() {
            const el = document.getElementById('manual-word-input');
            const val = el.value.trim();
            if (!val) {
                showDbFeedback('Enter one or more 5-letter words.', true);
                return;
            }
            addWordToValidAnswers(val);
            el.value = '';
        }

        async function clearCustomAnswers() {
            if (customAnswers.length === 0) {
                showDbFeedback('No custom words to reset.');
                return;
            }
            const btn = document.getElementById('clear-custom-btn');
            if (!clearConfirmPending) {
                clearConfirmPending = true;
                btn.className = 'btn-danger';
                btn.textContent = 'Click Again to Confirm Reset';
                if (clearConfirmTimer) clearTimeout(clearConfirmTimer);
                clearConfirmTimer = setTimeout(() => {
                    clearConfirmPending = false;
                    btn.className = 'btn-reset';
                    btn.textContent = 'Reset to Defaults';
                }, 4000);
                return;
            }
            clearConfirmPending = false;
            if (clearConfirmTimer) clearTimeout(clearConfirmTimer);
            btn.className = 'btn-reset';
            btn.textContent = 'Reset to Defaults';
            allAnswers = [...defaultAnswers];
            syncWordPools();
            applyFilters();
            await persistAnswersLocal();
            showDbFeedback('Restored default valid answers.');
        }

        function matchesGuessPattern(word, pat) {
            if (!pat) return true;
            for (let i = 0; i < pat.length; i++) {
                const ch = pat[i];
                if (ch !== '*' && word[i] !== ch) return false;
            }
            return true;
        }

        function isBrowseMode(mode = sortMode) {
            return mode === 'alpha' || mode === 'common';
        }

        function browseModeLabel(mode = sortMode) {
            return mode === 'common' ? 'Most common' : 'Alphabetical (A–Z)';
        }

        function getEligibleWords(mode = sortMode) {
            const used = new Set(guessHistory.map(t => t.guess));
            const source = mode === 'alpha' ? fullDictionaryAlpha : fullDictionary;
            const out = [];
            for (let i = 0; i < source.length; i++) {
                const w = source[i];
                if (!used.has(w) && matchesGuessPattern(w, guessFilter)) out.push(w);
            }
            return out;
        }

        input.addEventListener('input', (e) => {
            const val = e.target.value.replace(/\?/g, '*').replace(/[^a-zA-Z*]/g, '').toUpperCase().slice(0, 5);
            e.target.value = val;
            tiles.forEach((tile, i) => {
                tile.textContent = val[i] || '';
                if (!val[i] || val[i] === '*') {
                    tile.setAttribute('data-state', 0);
                    tile.style.backgroundColor = colors[0];
                }
            });
            guessFilter = val;
            currentPage = 1;
            if (!isGameSolved && remainingAnswers.length > 0) {
                refreshView(false);
            }
        });
        input.addEventListener('keydown', (e) => { if (e.key === 'Enter') processUserInput(); });
        document.getElementById('manual-word-input').addEventListener('keydown', (e) => { if (e.key === 'Enter') addManualWord(); });
        tiles.forEach(tile => {
            tile.addEventListener('click', () => {
                if (!tile.textContent || tile.textContent === '*') return;
                const state = (parseInt(tile.getAttribute('data-state'), 10) + 1) % 3;
                tile.setAttribute('data-state', state);
                tile.style.backgroundColor = colors[state];
            });
        });

        function getPatternCode(g0, g1, g2, g3, g4, t0, t1, t2, t3, t4) {
            let p0 = 0, p1 = 0, p2 = 0, p3 = 0, p4 = 0;
            if (g0 === t0) { p0 = 2; t0 = 0; g0 = 1; }
            if (g1 === t1) { p1 = 2; t1 = 0; g1 = 1; }
            if (g2 === t2) { p2 = 2; t2 = 0; g2 = 1; }
            if (g3 === t3) { p3 = 2; t3 = 0; g3 = 1; }
            if (g4 === t4) { p4 = 2; t4 = 0; g4 = 1; }
            if (g0 !== 1) { if (g0 === t1) { p0 = 1; t1 = 0; } else if (g0 === t2) { p0 = 1; t2 = 0; } else if (g0 === t3) { p0 = 1; t3 = 0; } else if (g0 === t4) { p0 = 1; t4 = 0; } }
            if (g1 !== 1) { if (g1 === t0) { p1 = 1; t0 = 0; } else if (g1 === t2) { p1 = 1; t2 = 0; } else if (g1 === t3) { p1 = 1; t3 = 0; } else if (g1 === t4) { p1 = 1; t4 = 0; } }
            if (g2 !== 1) { if (g2 === t0) { p2 = 1; t0 = 0; } else if (g2 === t1) { p2 = 1; t1 = 0; } else if (g2 === t3) { p2 = 1; t3 = 0; } else if (g2 === t4) { p2 = 1; t4 = 0; } }
            if (g3 !== 1) { if (g3 === t0) { p3 = 1; t0 = 0; } else if (g3 === t1) { p3 = 1; t1 = 0; } else if (g3 === t2) { p3 = 1; t2 = 0; } else if (g3 === t4) { p3 = 1; t4 = 0; } }
            if (g4 !== 1) { if (g4 === t0) { p4 = 1; t0 = 0; } else if (g4 === t1) { p4 = 1; t1 = 0; } else if (g4 === t2) { p4 = 1; t2 = 0; } else if (g4 === t3) { p4 = 1; t3 = 0; } }
            return p0 + (p1 * 3) + (p2 * 9) + (p3 * 27) + (p4 * 81);
        }

        function getSharedWasmModule() {
            if (sharedWasmModule !== undefined) return sharedWasmModule;
            sharedWasmModule = null;
            if (SHARED_WASM_B64 && self.crossOriginIsolated && typeof WebAssembly === 'object') {
                try {
                    sharedWasmModule = new WebAssembly.Module(Uint8Array.from(atob(SHARED_WASM_B64), c => c.charCodeAt(0)));
                } catch {}
            }
            return sharedWasmModule;
        }

        function getPlainWasmModule() {
            if (plainWasmModule) return plainWasmModule;
            plainWasmModule = new WebAssembly.Module(Uint8Array.from(atob(PLAIN_WASM_B64), c => c.charCodeAt(0)));
            return plainWasmModule;
        }

        function letters(codes) {
            const b = new Uint8Array(codes.length * 5);
            for (let i = 0; i < codes.length; i++) b.set(codes[i], i * 5);
            return b;
        }
        function reportedCores() {
            return Math.max(1, navigator.hardwareConcurrency || 1);
        }

        function currentPosKey() {
            return searchKey() + ':p' + guessHistory.length;
        }

        function getExactMetric(word, obj) {
            const map = obj === 1 ? posExactL2 : posExactL1;
            const direct = map.get(word);
            if (direct) return direct;
            const ns = obj === 1 ? posNonSplit.l2 : posNonSplit.l1;
            if (ns && posRankedSet) {
                const g = fullDictIndex.get(word);
                if (g !== undefined && !posRankedSet.has(g)) {
                    return { word, g, objVal: ns.objVal, total: ns.total, hist: ns.hist };
                }
            }
            return null;
        }

        function recordExactMetric(obj, g, objVal, total, hist, heights = null) {
            const word = fullDictionary[g];
            if (!word) return;
            rememberTurn(obj, g, objVal, total, hist, heights);
            if (posRankedSet && !posRankedSet.has(g)) {
                if (obj === 1) posNonSplit.l2 = { objVal, total, hist };
                else posNonSplit.l1 = { objVal, total, hist };
            } else {
                const rec = { word, g, objVal, total, hist };
                if (obj === 1) posExactL2.set(word, rec);
                else posExactL1.set(word, rec);
            }
        }

        function encodeRankedMask(rankedSet) {
            if (!rankedSet) return null;
            const bytes = new Uint8Array(Math.ceil(fullDictionary.length / 8));
            for (const g of rankedSet) {
                bytes[g >> 3] |= (1 << (g & 7));
            }
            return bytes;
        }

        function decodeRankedMask(bytes) {
            if (!bytes) return null;
            const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
            const set = new Set();
            for (let g = 0; g < fullDictionary.length; g++) {
                if (arr[g >> 3] & (1 << (g & 7))) set.add(g);
            }
            return set;
        }

        function buildSortedAllForObj(obj) {
            const key = obj === 1 ? 'l2' : 'l1';
            if (posSortedAll[key]) return posSortedAll[key];
            const out = new Array(fullDictionary.length);
            for (let i = 0; i < fullDictionary.length; i++) {
                const rec = getExactMetric(fullDictionary[i], obj);
                if (!rec) return null;
                out[i] = rec;
            }
            out.sort((a, b) => (a.objVal - b.objVal) || commonCmp(a.word, b.word));
            posSortedAll[key] = out;
            const frontier = obj === 1 ? globalFrontier.l2 : globalFrontier.l1;
            const used = new Set(guessHistory.map(t => t.guess));
            const topEligible = [];
            for (let i = 0; i < out.length && topEligible.length < TOP_K; i++) {
                if (!used.has(out[i].word)) topEligible.push(out[i]);
            }
            frontier.k = Math.max(frontier.k, topEligible.length);
            frontier.list = topEligible;
            return out;
        }

        function getFilteredFromSortedAll(obj) {
            const all = buildSortedAllForObj(obj);
            if (!all) return null;
            const used = new Set(guessHistory.map(t => t.guess));
            const out = [];
            for (let i = 0; i < all.length; i++) {
                const w = all[i].word;
                if (!used.has(w) && matchesGuessPattern(w, guessFilter)) out.push(all[i]);
            }
            return out;
        }

        let posMetricsSaveTimer = null;
        function isUsingPreseededTurn1All() {
            if (guessHistory.length !== 0) return false;
            if (!preseededTurn1.l1Bytes && !preseededTurn1.l2Bytes) return false;
            return fnvHash(remainingAnswers.join(',')) === preseededTurn1.ansHash
                && fnvHash(fullDictionary.join(',')) === preseededTurn1.dictHash;
        }

        function persistCurrentPosMetrics() {
            if (remainingAnswers.length === 0 || isGameSolved) return;
            if (isUsingPreseededTurn1All() && posAllCached.l1 && posAllCached.l2) return;
            // Snapshot the rows and their position together. A list edit can
            // happen before the delayed IndexedDB write or before a revisit.
            const pk = currentPosKey();
            const packMap = (map) => {
                const arr = [];
                for (const rec of map.values()) {
                    arr.push([rec.g, rec.objVal, rec.total, rec.hist]);
                }
                return arr;
            };
            posMetricsStore[pk] = {
                l1: packMap(posExactL1),
                l2: packMap(posExactL2),
                nonSplitL1: posNonSplit.l1,
                nonSplitL2: posNonSplit.l2,
                rankedMask: encodeRankedMask(posRankedSet),
                allL1: posAllCached.l1,
                allL2: posAllCached.l2,
                saved: Date.now()
            };
            const keys = Object.keys(posMetricsStore).sort((a, b) => (posMetricsStore[b].saved || 0) - (posMetricsStore[a].saved || 0));
            keys.slice(POS_METRICS_MAX_ENTRIES).forEach(k => delete posMetricsStore[k]);
            if (posMetricsSaveTimer) clearTimeout(posMetricsSaveTimer);
            posMetricsSaveTimer = setTimeout(() => {
                posMetricsSaveTimer = null;
                idbSet('pos_metrics_v3', posMetricsStore);
            }, 80);
        }

        function unpackTurn1AllBytes(bytes, obj) {
            if (!bytes || bytes.byteLength !== fullDictionary.length * 24) return false;
            const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
            const map = obj === 1 ? posExactL2 : posExactL1;
            const ng = fullDictionary.length;
            for (let g = 0; g < ng; g++) {
                const off = g * 24;
                const objVal = dv.getUint32(off, true);
                const total = dv.getUint32(off + 4, true);
                if (total === 0) return false;
                const hist = [0];
                let lastNonZero = 0;
                for (let d = 1; d <= 8; d++) {
                    const c = dv.getUint16(off + 8 + (d - 1) * 2, true);
                    hist.push(c);
                    if (c > 0) lastNonZero = d;
                }
                hist.length = lastNonZero + 1;
                const word = fullDictionary[g];
                map.set(word, { word, g, objVal, total, hist });
            }
            posAllCached[obj === 1 ? 'l2' : 'l1'] = true;
            posSortedAll[obj === 1 ? 'l2' : 'l1'] = null;
            buildSortedAllForObj(obj);
            return true;
        }

        function hydrateCurrentPosMetrics() {
            // Fast 0.00s hydration of ALL 12,930 Turn-1 words (L1 & L2) when pre-seeded in HTML!
            if (isUsingPreseededTurn1All()) {
                if (preseededTurn1.l1Bytes) unpackTurn1AllBytes(preseededTurn1.l1Bytes, 0);
                if (preseededTurn1.l2Bytes) unpackTurn1AllBytes(preseededTurn1.l2Bytes, 1);
            }

            const pk = currentPosKey();
            const saved = posMetricsStore[pk];
            if (saved && !(posAllCached.l1 && posAllCached.l2)) {
                if (saved.rankedMask) posRankedSet = decodeRankedMask(saved.rankedMask);
                if (saved.nonSplitL1) posNonSplit.l1 = saved.nonSplitL1;
                if (saved.nonSplitL2) posNonSplit.l2 = saved.nonSplitL2;
                if (Array.isArray(saved.l1)) {
                    for (const t of saved.l1) {
                        const w = fullDictionary[t[0]];
                        if (w) posExactL1.set(w, { word: w, g: t[0], objVal: t[1], total: t[2], hist: t[3] });
                    }
                }
                if (Array.isArray(saved.l2)) {
                    for (const t of saved.l2) {
                        const w = fullDictionary[t[0]];
                        if (w) posExactL2.set(w, { word: w, g: t[0], objVal: t[1], total: t[2], hist: t[3] });
                    }
                }
                posAllCached.l1 = !!saved.allL1;
                posAllCached.l2 = !!saved.allL2;
            }

            // Recover exact hits even after the separate position cache evicts
            // a list. Compare each shared version only once for both objectives.
            if (!guessHistory.length && !isBackupMode && turnHistory) {
                const current = currentVersion();
                const matches = new Map();
                const belongs = r => {
                    if (!matches.has(r.version)) matches.set(r.version, sameVersion(current, r.version));
                    return matches.get(r.version);
                };
                for (const obj of [0, 1]) {
                    const map = obj ? posExactL2 : posExactL1;
                    for (const [g, records] of turnHistory.maps[obj]) {
                        const word = fullDictionary[g];
                        if (map.has(word)) continue;
                        const hit = records.find(belongs);
                        if (hit) map.set(word, { g, word, objVal: hit.objVal, total: hit.total, hist: hit.hist });
                    }
                }
            }

            // Analytical 0.00s exact L1 + L2 for ALL valid guesses when only 1 or 2 answers remain
            if (remainingAnswers.length === 1) {
                const target = remainingAnswers[0];
                const tg = fullDictIndex.get(target);
                const prior = guessHistory.length;
                if (tg !== undefined) {
                    posRankedSet = new Set([tg]);
                    const r1 = { word: target, g: tg, objVal: 1, total: 1, hist: [0, 1] };
                    const r2 = { word: target, g: tg, objVal: (prior + 1) * (prior + 1), total: 1, hist: [0, 1] };
                    posExactL1.set(target, r1);
                    posExactL2.set(target, r2);
                    posNonSplit.l1 = { objVal: 2, total: 2, hist: [0, 0, 1] };
                    posNonSplit.l2 = { objVal: (prior + 2) * (prior + 2), total: 2, hist: [0, 0, 1] };
                    posAllCached.l1 = true;
                    posAllCached.l2 = true;
                    posSortedAll.l1 = null;
                    posSortedAll.l2 = null;
                    buildSortedAllForObj(0);
                    buildSortedAllForObj(1);
                }
            } else if (remainingAnswers.length === 2) {
                const w0 = remainingAnswers[0], w1 = remainingAnswers[1];
                const c0 = remainingCodes[0], c1 = remainingCodes[1];
                const tg0 = fullDictIndex.get(w0), tg1 = fullDictIndex.get(w1);
                const prior = guessHistory.length;
                const sq1 = (prior + 1) * (prior + 1);
                const sq2 = (prior + 2) * (prior + 2);
                const sq3 = (prior + 3) * (prior + 3);
                const ranked = new Set();
                for (let g = 0; g < fullDictionary.length; g++) {
                    const word = fullDictionary[g];
                    if (g === tg0 || g === tg1) {
                        ranked.add(g);
                        posExactL1.set(word, { word, g, objVal: 3, total: 3, hist: [0, 1, 1] });
                        posExactL2.set(word, { word, g, objVal: sq1 + sq2, total: 3, hist: [0, 1, 1] });
                    } else {
                        const gc = fullDictCodes[g];
                        const p0 = getPatternCode(gc[0], gc[1], gc[2], gc[3], gc[4], c0[0], c0[1], c0[2], c0[3], c0[4]);
                        const p1 = getPatternCode(gc[0], gc[1], gc[2], gc[3], gc[4], c1[0], c1[1], c1[2], c1[3], c1[4]);
                        if (p0 !== p1) {
                            ranked.add(g);
                            posExactL1.set(word, { word, g, objVal: 4, total: 4, hist: [0, 0, 2] });
                            posExactL2.set(word, { word, g, objVal: 2 * sq2, total: 4, hist: [0, 0, 2] });
                        }
                    }
                }
                posRankedSet = ranked;
                posNonSplit.l1 = { objVal: 5, total: 5, hist: [0, 0, 1, 1] };
                posNonSplit.l2 = { objVal: sq2 + sq3, total: 5, hist: [0, 0, 1, 1] };
                posAllCached.l1 = true;
                posAllCached.l2 = true;
                posSortedAll.l1 = null;
                posSortedAll.l2 = null;
                buildSortedAllForObj(0);
                buildSortedAllForObj(1);
            }

            // Hydrate both L1 and L2 pre-seeded / cached Top-K opening results into unified position maps
            for (const obj of [0, 1]) {
                const ck = resultCacheKey(obj, TOP_K);
                if (remainingAnswers.length >= CACHE_MIN_ANSWERS && resultCache[ck]) {
                    const hit = resultCache[ck];
                    const map = obj === 1 ? posExactL2 : posExactL1;
                    const frontier = obj === 1 ? globalFrontier.l2 : globalFrontier.l1;
                    const list = [];
                    hit.top.forEach(item => {
                        const g = fullDictIndex.get(item.word);
                        if (g === undefined) return;
                        const objVal = item.objVal !== undefined ? item.objVal : item.total;
                        const rec = { word: item.word, g, objVal, total: item.total, hist: item.hist };
                        map.set(item.word, rec);
                        list.push(rec);
                    });
                    list.sort((a, b) => (a.objVal - b.objVal) || commonCmp(a.word, b.word));
                    if (list.length > frontier.k) {
                        frontier.k = list.length;
                        frontier.list = list;
                    }
                }
            }

            if (posAllCached.l1) buildSortedAllForObj(0);
            if (posAllCached.l2) buildSortedAllForObj(1);
        }

        function destroyPool() {
            cancelActiveJob();
            if (!pool) return;
            for (const w of pool.workers) w.terminate();
            pool = null;
        }

        function cancelActiveJob() {
            if (!activeJob) return;
            clearInterval(activeJob.timer);
            clearTimeout(activeJob.resumeTimer);
            activeJob = null;
            nextJobId++;
        }

        function resultCacheKey(obj, k) {
            const base = fnvHash(remainingAnswers.join(',') + '|' + fullDictionary.join(',') + '|' + k)
                + ':' + remainingAnswers.length + ':' + fullDictionary.length;
            if (obj === 0 && k === TOP_K) return base; // compatible with pre-seeded L1 Top-20 key
            return `${base}:obj${obj}:p${guessHistory.length}:k${k}`;
        }

        async function rememberResult(cacheKey, top, total, secs, threads, engine) {
            if (remainingAnswers.length < CACHE_MIN_ANSWERS || guessFilter) return;
            resultCache[cacheKey] = {
                top,
                total,
                secs: parseFloat(secs),
                threads,
                engine,
                saved: Date.now()
            };
            const keys = Object.keys(resultCache).sort((a, b) => resultCache[b].saved - resultCache[a].saved);
            keys.slice(CACHE_MAX_ENTRIES).forEach(k => delete resultCache[k]);
            await idbSet('result_cache_v3', resultCache);
        }

        function setSortMode(mode) {
            if (sortMode === mode) return;
            sortMode = mode;
            document.querySelectorAll('.sort-tab').forEach(btn => {
                btn.classList.toggle('active', btn.dataset.sort === mode);
            });
            const legend = document.querySelector('.dist-legend');
            if (legend) legend.style.display = mode === 'entropy' ? 'none' : 'flex';
            if (!isGameSolved && remainingAnswers.length > 0) {
                refreshView(false);
            }
        }

        function changePage(delta) {
            const eligible = getEligibleWords();
            const totalPages = Math.max(1, Math.ceil(eligible.length / PAGE_SIZE));
            const next = Math.max(1, Math.min(totalPages, currentPage + delta));
            if (next === currentPage) return;
            currentPage = next;
            refreshView(false);
        }

        function jumpToPage(val) {
            const eligible = getEligibleWords();
            const totalPages = Math.max(1, Math.ceil(eligible.length / PAGE_SIZE));
            const parsed = parseInt(val, 10);
            const next = Number.isFinite(parsed) ? Math.max(1, Math.min(totalPages, parsed)) : 1;
            currentPage = next;
            pageJumpInput.value = String(next);
            refreshView(false);
        }

        function goToPage(page) {
            const eligible = getEligibleWords();
            const totalPages = Math.max(1, Math.ceil(eligible.length / PAGE_SIZE));
            const next = Math.max(1, Math.min(totalPages, page));
            if (next === currentPage) return;
            currentPage = next;
            pageJumpInput.value = String(next);
            refreshView(false);
        }

        function buildPaginationTokens(cur, total) {
            if (total <= 9) {
                const arr = [];
                for (let p = 1; p <= total; p++) arr.push(p);
                return arr;
            }
            if (cur <= 5) {
                return [1, 2, 3, 4, 5, 6, '...', total];
            }
            if (cur >= total - 4) {
                return [1, '...', total - 5, total - 4, total - 3, total - 2, total - 1, total];
            }
            return [1, '...', cur - 2, cur - 1, cur, cur + 1, cur + 2, '...', total];
        }

        function renderBottomPagination(cur, totalPages) {
            if (totalPages <= 1) {
                pagerBottom.style.display = 'none';
                pagerBottom.innerHTML = '';
                return;
            }
            pagerBottom.style.display = 'flex';
            pagerBottom.innerHTML = '';

            const makeBtn = (label, aria, disabled, onClick, extraClass = '') => {
                const b = document.createElement('button');
                b.type = 'button';
                b.className = 'pg-item' + (extraClass ? ' ' + extraClass : '');
                b.textContent = label;
                b.setAttribute('aria-label', aria);
                b.disabled = disabled;
                if (!disabled) b.onclick = onClick;
                return b;
            };

            const atFirst = cur <= 1;
            const atLast = cur >= totalPages;
            pagerBottom.appendChild(makeBtn('«', 'First page', atFirst, () => goToPage(1), 'pg-arrow'));
            pagerBottom.appendChild(makeBtn('‹', 'Previous page', atFirst, () => goToPage(cur - 1), 'pg-arrow'));

            const tokens = buildPaginationTokens(cur, totalPages);
            for (const tok of tokens) {
                if (tok === '...') {
                    const ell = document.createElement('button');
                    ell.type = 'button';
                    ell.className = 'pg-ellipsis';
                    ell.textContent = '...';
                    ell.title = 'Click to jump to a page';
                    ell.onclick = () => {
                        const inp = document.createElement('input');
                        inp.type = 'number';
                        inp.min = '1';
                        inp.max = String(totalPages);
                        inp.value = String(cur);
                        inp.className = 'pg-inline-jump';
                        inp.setAttribute('aria-label', 'Jump to page');
                        let committed = false;
                        const commit = () => {
                            if (committed) return;
                            committed = true;
                            const val = parseInt(inp.value, 10);
                            if (Number.isFinite(val)) goToPage(val);
                            else renderBottomPagination(currentPage, totalPages);
                        };
                        inp.addEventListener('keydown', (e) => {
                            if (e.key === 'Enter') commit();
                            else if (e.key === 'Escape') { committed = true; renderBottomPagination(currentPage, totalPages); }
                        });
                        inp.addEventListener('blur', commit);
                        ell.replaceWith(inp);
                        inp.focus();
                        inp.select();
                    };
                    pagerBottom.appendChild(ell);
                } else {
                    const isActive = tok === cur;
                    pagerBottom.appendChild(makeBtn(
                        String(tok),
                        `Page ${tok}`,
                        false,
                        () => { if (!isActive) goToPage(tok); },
                        isActive ? 'active' : ''
                    ));
                }
            }

            pagerBottom.appendChild(makeBtn('›', 'Next page', atLast, () => goToPage(cur + 1), 'pg-arrow'));
            pagerBottom.appendChild(makeBtn('»', 'Last page', atLast, () => goToPage(totalPages), 'pg-arrow'));
        }

        function updatePagerUI(totalMatches) {
            if (totalMatches === 0 || isGameSolved || remainingAnswers.length === 0) {
                pagerTop.style.display = 'none';
                pagerBottom.style.display = 'none';
                return;
            }
            const totalPages = Math.max(1, Math.ceil(totalMatches / PAGE_SIZE));
            if (currentPage > totalPages) currentPage = totalPages;
            const start = (currentPage - 1) * PAGE_SIZE + 1;
            const end = Math.min(totalMatches, currentPage * PAGE_SIZE);
            const summary = `Showing ${start.toLocaleString()}–${end.toLocaleString()} of ${totalMatches.toLocaleString()} valid guesses`;

            pagerTop.style.display = 'flex';
            pagerSummary.textContent = summary;
            pageJumpInput.value = String(currentPage);
            pageJumpInput.max = String(totalPages);
            pageTotalLabel.textContent = `/ ${totalPages.toLocaleString()}`;

            const atFirst = currentPage <= 1;
            const atLast = currentPage >= totalPages;
            document.getElementById('prev-page-btn').disabled = atFirst;
            document.getElementById('next-page-btn').disabled = atLast;
            renderBottomPagination(currentPage, totalPages);
        }

        function ensurePool(obj, onReady, customTargets = null, wordCount = fullDictionary.length) {
            const prior = guessHistory.length;
            const targetWords = customTargets ? customTargets.words : remainingAnswers;
            const targetCodes = customTargets ? customTargets.codes : remainingCodes;
            const baseSearch = customTargets
                ? fnvHash(targetWords.join(',') + '|' + fullDictionary.join(',') + '|' + TOP_K)
                    + ':' + targetWords.length + ':' + fullDictionary.length + ':custom'
                : searchKey();
            const posKey = baseSearch + ':obj' + obj + ':p' + prior;
            const count = Math.max(1, Math.min(wordCount, reportedCores()));
            if (pool && pool.posKey === posKey && pool.workers.length === count) {
                if (pool.readyCount === pool.workers.length) onReady(pool);
                else pool.onReady = onReady;
                return;
            }
            destroyPool();

            const n = targetCodes.length;
            const sharedModule = sharedWasmBroken ? null : getSharedWasmModule();
            const modeLabel = obj === 1 ? 'L2' : 'L1';
            document.getElementById('engine-badge').textContent = `${sharedModule ? 'WASM SIMD Shared' : 'WASM SIMD'} · ${count} core${count === 1 ? '' : 's'} (${modeLabel})`;

            if (!workerBlobUrl) {
                try {
                    workerBlobUrl = URL.createObjectURL(new Blob(
                        [document.getElementById('exact-worker-src').textContent],
                        { type: 'text/javascript' }
                    ));
                } catch {
                    statusDisplay.textContent = 'Exact search unavailable (Web Workers blocked).';
                    return;
                }
            }

            const dictIndex = fullDictIndex;
            const targetGuess = targetWords.map(w => dictIndex.get(w));
            const seedGuessIndices = treeCache.seedWords
                .map(w => dictIndex.get(w))
                .filter(idx => idx !== undefined);
            const reqId = ++nextPoolReqId;
            const p = pool = {
                reqId, posKey, obj, prior, n, isShared: !!sharedModule,
                isCustomTargets: !!customTargets, customTargets,
                workers: [], busySet: new Set(), readyCount: 0,
                total: 0, rankedOrder: null, seedPositions: [], subtreeBest: null,
                engine: 'Rust WASM SIMD', dictIndex,
                onReady,
                collectingDeltas: false, pendingDeltas: 0
            };

            const plainMod = sharedModule ? null : getPlainWasmModule();
            ensureTreePacked();
            try {
                for (let k = 0; k < count; k++) {
                    const w = new Worker(workerBlobUrl);
                    w.onmessage = (e) => handlePoolMessage(p, w, e.data);
                    w.onerror = event => {
                        if (pool !== p) return;
                        const allocated = p.memory ? p.memory.buffer.byteLength
                            : p.workers.reduce((sum, wk) => sum + (wk.memoryBytes || 0), 0);
                        destroyPool();
                        statusDisplay.textContent = `Worker ${k + 1} of ${count} failed · ${event.message || 'No reason reported by browser'} · last reported WASM allocation ${(allocated / 1048576).toFixed(1)} MiB`;
                    };
                    p.workers.push(w);
                }
            } catch {
                destroyPool();
                statusDisplay.textContent = 'Exact search unavailable (Web Workers blocked in this viewer; Entropy & cached views still work).';
                return;
            }

            const baseJob = {
                reqId,
                targets: letters(targetCodes),
                guesses: letters(fullDictCodes),
                targetGuess: Uint32Array.from(targetGuess),
                seedGuessIndices,
                obj,
                prior
            };
            if (sharedModule) {
                p.memory = new WebAssembly.Memory({ initial: 1024, maximum: 32768, shared: true });
                p.workers[0].postMessage({
                    type: 'init-shared',
                    module: sharedModule,
                    memory: p.memory,
                    extra: count - 1,
                    cacheBytes: treeCache.packedBytes,
                    ...baseJob
                });
            } else {
                p.workers.forEach((w, k) => w.postMessage({
                    type: 'init',
                    module: plainMod,
                    wantMeta: k === 0,
                    // Only the metadata worker needs the full history for tiny positions.
                    // The other workers solve those small subtrees directly.
                    cacheBytes: k === 0 || n > AUTO_ALL_MAX_ANSWERS ? treeCache.packedBytes : null,
                    ...baseJob
                }));
            }
            statusDisplay.textContent = `Preparing ${obj === 1 ? 'L2 least-squares' : 'L1 mean'} tables on ${count} WASM worker${count === 1 ? '' : 's'}...`;
        }

        function handlePoolMessage(p, w, m) {
            if (pool !== p) return;
            if (m.reqId !== undefined && m.reqId !== p.reqId) return;
            if (m.memoryBytes) w.memoryBytes = m.memoryBytes;
            if (m.type === 'tables') {
                p.rankedOrder = m.rankedOrder;
                if (!p.isCustomTargets && !posRankedSet && m.rankedOrder) posRankedSet = new Set(m.rankedOrder);
                p.seedPositions = m.seedPositions || [];
                m.slots.forEach((slot, k) => p.workers[k + 1].postMessage({
                    type: 'attach',
                    reqId: p.reqId,
                    module: getSharedWasmModule(),
                    memory: p.memory,
                    tables: m.tables,
                    ...slot
                }));
                return;
            }
            if (m.type === 'shared-failed') {
                sharedWasmBroken = true;
                const onReady = p.onReady;
                const ct = p.customTargets;
                destroyPool();
                if (onReady) ensurePool(p.obj, onReady, ct, p.workers.length);
                return;
            }
            if (m.type === 'error') {
                destroyPool();
                statusDisplay.textContent = 'WASM solver error: ' + m.error;
                return;
            }
            if (m.type === 'ready') {
                p.total = m.count;
                p.engine = m.engine;
                if (m.rankedOrder) {
                    p.rankedOrder = m.rankedOrder;
                    if (!p.isCustomTargets && !posRankedSet) posRankedSet = new Set(m.rankedOrder);
                }
                if (m.seedPositions) p.seedPositions = m.seedPositions;
                if (m.subtreeBest && !p.isCustomTargets) {
                    const sb = m.subtreeBest;
                    const sbWord = fullDictionary[sb.g];
                    if (sbWord) {
                        const rec = { word: sbWord, g: sb.g, objVal: sb.objVal, total: sb.total, hist: sb.hist };
                        p.subtreeBest = rec;
                        recordExactMetric(p.obj, sb.g, sb.objVal, sb.total, sb.hist, sb.heights);
                        const used = new Set(guessHistory.map(t => t.guess));
                        if (!used.has(sbWord)) {
                            const slot = p.obj === 1 ? globalFrontier.l2 : globalFrontier.l1;
                            if (slot.k < 1) {
                                slot.k = 1;
                                slot.list = [rec];
                            }
                        }
                    }
                }
                p.readyCount++;
                if (p.readyCount === p.workers.length) {
                    const onReady = p.onReady;
                    p.onReady = null;
                    if (onReady) onReady(p);
                }
                return;
            }
            if (m.type === 'delta') {
                mergeDeltaBytesIntoTreeCache([m.bytes]);
                p.pendingDeltas--;
                if (p.pendingDeltas === 0) {
                    p.collectingDeltas = false;
                }
                return;
            }

            p.busySet.delete(w);

            // Always cache exact results for this position even if the user flipped pages or modes!
            if ((m.type === 'result' || m.type === 'result-id') && m.total !== undefined) {
                recordExactMetric(p.obj, m.g, m.objVal, m.total, m.hist, m.heights);
            }

            if (!activeJob || activeJob.jobId !== m.jobId) {
                // A cancelled job retains only the keys of work already on a worker.
                if (w.pendingKeys) {
                    for (const res of m.results || []) {
                        const key = w.pendingKeys.get(res.id);
                        if (key) subsetResultStore.set(key, { objVal: res.objVal, total: res.total, hist: res.hist });
                    }
                    w.pendingKeys = null;
                    scheduleSubsetStoreSave();
                }
                if (activeJob && activeJob.pool === p) pumpJob(activeJob);
                if (m.liveDelta) mergeDeltaBytesIntoTreeCache([m.liveDelta]);
                return;
            }

            const j = activeJob;
            j.hits += (m.hits || 0);
            j.misses += (m.misses || 0);

            w.pendingKeys = null;
            j.inFlight--;
            if (j.kind === 'all-eval' || j.kind === 'page-eval') {
                j.doneCount++;
                if (j.kind === 'page-eval' && !j.reSortAfter) j.rowsChanged = true;
                if (j.kind === 'all-eval' && !j.background && isBrowseMode()
                    && (j.pageWordSet.has(fullDictionary[m.g]) || (posRankedSet && !posRankedSet.has(m.g)))) {
                    j.rowsChanged = true;
                }
            } else if (j.kind === 'frontier') {
                if (m.exhausted && !m.isSeed) {
                    j.exhausted = true;
                } else {
                    j.checked++;
                    const word = fullDictionary[m.g];
                    const beats = m.total !== undefined
                        && j.allowedSet.has(word)
                        && (j.top.length < j.neededK
                            || m.objVal < j.cutoff
                            || (m.objVal === j.cutoff && m.g < j.cutoffG));
                    if (beats) {
                        const existingIdx = j.top.findIndex(x => x.word === word);
                        const rec = { word, g: m.g, objVal: m.objVal, total: m.total, hist: m.hist };
                        if (existingIdx >= 0) j.top[existingIdx] = rec;
                        else j.top.push(rec);
                        j.top.sort((a, b) => (a.objVal - b.objVal) || (a.g - b.g));
                        j.top.length = Math.min(j.top.length, j.neededK);
                        if (j.top.length === j.neededK) {
                            const last = j.top[j.neededK - 1];
                            j.cutoff = last.objVal;
                            j.cutoffG = last.g;
                        }
                        j.topChanged = true;
                    }
                }
            } else if ((j.kind === 'lazy-turn1-list' || j.kind === 'lazy-turn1-frontier') && m.type === 'result-subsets') {
                const results = m.results || [];
                for (let k = 0; k < results.length; k++) {
                    const res = results[k];
                    const entry = j.subsetById.get(res.id);
                    if (!entry) continue;
                    j.doneSubsets++;
                    j.subsetDedup.delete(entry.key);
                    if (entry.storeKey) {
                        subsetResultStore.set(entry.storeKey, { objVal: res.objVal, total: res.total, hist: res.hist });
                        scheduleSubsetStoreSave();
                    }
                    for (let wi = 0; wi < entry.waiters.length; wi++) {
                        const wt = entry.waiters[wi];
                        const gs = wt.gs;
                        if (wt.sign > 0) gs.heights[wt.patCode] = res.hist.length - 1;
                        gs.objVal += wt.sign * res.objVal;
                        gs.total += wt.sign * res.total;
                        for (let d = 1; d < res.hist.length; d++) {
                            gs.hist[d] += wt.sign * (res.hist[d] || 0);
                        }
                        gs.pending--;
                        if (gs.pending === 0) {
                            finalizeLazyTurn1Guess(j, gs);
                        }
                    }
                    j.subsetById.delete(res.id);
                }
                if (j.background && j.doneCount - (j.lastPersistAt || 0) >= 1500) {
                    j.lastPersistAt = j.doneCount;
                    persistCurrentPosMetrics();
                }
            }
            // Refill the worker before processing potentially large cache updates.
            pumpJob(j);
            if (m.liveDelta) mergeDeltaBytesIntoTreeCache([m.liveDelta]);
        }

        // Each worker owns one word until it returns. A cutoff stops new
        // assignments only. Previously dispatched words can still enter the top K.
        function nextWord(j) {
            if (j.kind === 'all-eval' || j.kind === 'page-eval') {
                if (j.next >= j.ids.length) return null;
                return { type: 'eval-id', g: j.ids[j.next++] };
            }
            if (j.kind === 'frontier') {
                while (j.seedQueue.length || (!j.exhausted && j.next < j.pool.total)) {
                    const isSeed = j.seedQueue.length > 0;
                    const i = isSeed ? j.seedQueue.shift() : j.next++;
                    if (!isSeed && j.seedSet.has(i)) continue;
                    if (!j.allowedSet.has(fullDictionary[j.pool.rankedOrder[i]])) continue;
                    return { type: 'eval', i, cutoff: j.cutoff, cutoffG: j.cutoffG, isSeed };
                }
                return null;
            }
            const frontier = j.kind === 'lazy-turn1-frontier';
            if (j.candCursor >= (frontier ? j.candidates.length : j.totalWords)) return null;
            if (frontier) {
                while (j.candCursor < j.candidates.length && j.candidates[j.candCursor].skipped) j.candCursor++;
                if (j.candCursor === j.candidates.length) return null;
            }
            const g = frontier ? j.candidates[j.candCursor].g : j.ids[j.candCursor];
            j.candCursor++;
            const items = [];
            enqueueLazyTurn1Guess(j, g, items);
            // A cached guess or one waiting only on shared results needs no worker.
            return items.length ? { type: 'eval-subsets', items } : false;
        }

        function pumpJob(j) {
            if (activeJob !== j || j.resumeTimer != null) return;
            const deadline = performance.now() + 8;
            const p = j.pool;
            for (const w of p.workers) {
                if (p.busySet.has(w)) continue;
                let task;
                do {
                    task = nextWord(j);
                    if (task === false && performance.now() >= deadline) {
                        j.resumeTimer = setTimeout(() => {
                            j.resumeTimer = null;
                            pumpJob(j);
                        }, 0);
                        return;
                    }
                } while (task === false);
                if (!task) {
                    if (!j.inFlight) finishJob(j);
                    return;
                }
                task.jobId = j.jobId;
                p.busySet.add(w);
                j.inFlight++;
                if (task.items) {
                    const transfers = [];
                    w.pendingKeys = new Map();
                    for (const item of task.items) {
                        w.pendingKeys.set(item.id, j.subsetById.get(item.id).storeKey);
                        transfers.push(item.grp.buffer);
                    }
                    w.postMessage(task, transfers);
                } else {
                    w.postMessage(task);
                }
            }
        }

        function estimateTime(j, left, done) {
            const now = performance.now();
            // Exclude initial cache hits and periodically refresh the throughput sample.
            if (!j.rateSample) return 'estimating time...';
            const dt = (now - j.rateSample.time) / 1000;
            const completed = done - j.rateSample.count;
            if (dt >= 3 && completed > 0) {
                j.secondsPerGuess = dt / completed;
                if (dt >= 15) j.rateSample = { time: now, count: done };
            }
            let eta = 'estimating time...';
            if (j.secondsPerGuess && (completed || dt < 15)) {
                const seconds = Math.ceil(left * j.secondsPerGuess);
                eta = seconds < 60 ? '~' + seconds + 's left' : '~' + Math.round(seconds / 60) + ' min left';
            }
            return eta;
        }

        const resources = document.getElementById('resources');
        function showResources() {
            if (!resources.open) return;
            const p = pool;
            const j = activeJob;
            const workers = p ? p.workers : [];
            const busy = p ? p.busySet.size : 0;
            const bytes = p?.memory ? p.memory.buffer.byteLength
                : workers.reduce((sum, w) => sum + (w.memoryBytes || 0), 0);
            const mib = n => (n / 1048576).toFixed(1);
            const lines = [`${busy} busy · ${workers.length} workers · ${reportedCores()} logical processors`];
            if (p && p.readyCount < workers.length) lines.push('Preparing search tables…');
            else if (j) {
                const done = j.doneCount ?? j.checked;
                const limit = j.kind.startsWith('lazy-') ? lazyLimit(j)
                    : j.kind === 'frontier' ? (j.exhausted ? done + j.inFlight : j.searchSize)
                    : j.ids.length;
                const left = Math.max(0, limit - done);
                const secs = (performance.now() - j.started) / 1000;
                const rate = done / Math.max(0.001, secs);
                lines.push(`${left.toLocaleString()} left · ${rate.toFixed(1)} guesses/s · ${secs.toFixed(1)}s elapsed · ${estimateTime(j, left, done)}`);
                if (j.hits + j.misses) lines.push(`Search cache hit rate · ${Math.round(100 * j.hits / (j.hits + j.misses))}%`);
                if (busy < workers.length) lines.push(j.resumeTimer != null ? 'Checking cached guesses…' : 'Waiting for the remaining words to finish.');
            } else if (busy) lines.push('Finishing previously assigned words.');
            else lines.push('No search running.');
            lines.push(`WASM allocation · ${mib(bytes)} MiB ${p?.isShared ? 'shared' : 'total across workers'}`);
            if (workers.length && !p.isShared) lines.push('Last reported MiB by worker · ' + workers.map(w => w.memoryBytes ? mib(w.memoryBytes) : '…').join(' / '));
            lines.push(`${treeCache.entries.size.toLocaleString()} saved tree entries · ${subsetResultStore.size.toLocaleString()} cached buckets`);
            if (turnHistory) {
                const [l1,l2] = turnHistory.maps;
                lines.push(`Guesses with saved baselines · L1 ${l1.size.toLocaleString()} · L2 ${l2.size.toLocaleString()}`);
            }
            if (j?.candidates) lines.push(`${j.skipped.toLocaleString()} candidates skipped as results arrived`);
            document.getElementById('worker-stats').textContent = lines.join('\n');
        }
        let resourceTimer;
        resources.addEventListener('toggle', () => {
            clearInterval(resourceTimer);
            if (resources.open) {
                showResources();
                resourceTimer = setInterval(showResources, 500);
            }
        });

        function startStream(j) {
            if (j.kind === 'frontier') {
                j.searchSize = 0;
                for (const g of j.pool.rankedOrder) {
                    if (j.allowedSet.has(fullDictionary[g])) j.searchSize++;
                }
            }
            j.inFlight = 0;
            pumpJob(j);
            if (activeJob === j) j.rateSample = { time: performance.now(), count: j.doneCount ?? j.checked };
        }

        function renderProgressRows(j) {
            if (j.topChanged) {
                j.topChanged = false;
                if (j.candidates) collectPageRows(j);
                renderFrontierPage(j.top, j.obj, false, j.totalEligible, j.rankOffset);
            }
            if (j.rowsChanged) {
                j.rowsChanged = false;
                const start = (currentPage - 1) * PAGE_SIZE;
                const words = j.displayWords || getEligibleWords().slice(start, start + PAGE_SIZE);
                renderCurrentPageRows(words, j.obj, false);
            }
        }

        function requestPoolDeltaFlush(p) {
            if (!p || p.collectingDeltas || p.busySet.size > 0) return;
            p.collectingDeltas = true;
            if (p.isShared) {
                p.pendingDeltas = 1;
                p.workers[0].postMessage({ type: 'export-delta', jobId: 0 });
            } else {
                p.pendingDeltas = p.workers.length;
                p.workers.forEach(wk => wk.postMessage({ type: 'export-delta', jobId: 0 }));
            }
        }

        function startAllEvalJob(obj, isBackground) {
            if (!isBackground) cancelActiveJob();
            const expectedPosKey = currentPosKey();
            ensurePool(obj, (p) => {
                if (currentPosKey() !== expectedPosKey) return;
                if (!posRankedSet && p.rankedOrder) posRankedSet = new Set(p.rankedOrder);

                const missingRanked = [];
                for (let i = 0; i < p.rankedOrder.length; i++) {
                    const g = p.rankedOrder[i];
                    if (!getExactMetric(fullDictionary[g], obj)) missingRanked.push(g);
                }

                // O(1) non-splitting guess identity: evaluate at most 1 non-splitting guess for ALL others!
                let nonSplitId = -1;
                const hasNonSplit = !!(obj === 1 ? posNonSplit.l2 : posNonSplit.l1);
                if (!hasNonSplit && posRankedSet && posRankedSet.size < fullDictionary.length) {
                    for (let g = 0; g < fullDictionary.length; g++) {
                        if (!posRankedSet.has(g)) { nonSplitId = g; break; }
                    }
                }

                const eligibleNow = getEligibleWords();
                const sIdx = (currentPage - 1) * PAGE_SIZE;
                const pageWords = eligibleNow.slice(sIdx, sIdx + PAGE_SIZE);
                const pageWordSet = new Set(pageWords);

                if (missingRanked.length === 0 && nonSplitId < 0) {
                    const key = obj === 1 ? 'l2' : 'l1';
                    posAllCached[key] = true;
                    posSortedAll[key] = null;
                    buildSortedAllForObj(obj);
                    persistCurrentPosMetrics();
                    if (!isBackground) refreshView(false);
                    const otherObj = 1 - obj;
                    if (remainingAnswers.length <= AUTO_ALL_MAX_ANSWERS && !posAllCached[otherObj === 1 ? 'l2' : 'l1']) {
                        startAllEvalJob(otherObj, true);
                    }
                    return;
                }

                // Prioritize visible page words + 1 non-splitting guess first for instant UI response
                const priorityIds = [];
                const restIds = [];
                if (nonSplitId >= 0) priorityIds.push(nonSplitId);
                for (let i = 0; i < missingRanked.length; i++) {
                    const g = missingRanked[i];
                    if (!isBackground && isBrowseMode() && pageWordSet.has(fullDictionary[g])) {
                        priorityIds.push(g);
                    } else {
                        restIds.push(g);
                    }
                }

                const totalToEval = priorityIds.length + restIds.length;
                const jobId = ++nextJobId;
                const j = activeJob = {
                    kind: 'all-eval', jobId, pool: p, obj, background: !!isBackground,
                    ids: priorityIds.concat(restIds), next: 0, totalToEval, doneCount: 0, pageWordSet,
                    hits: 0, misses: 0, started: performance.now(), timer: null
                };
                const modeLabel = obj === 1 ? 'L2' : 'L1';
                if (!j.background) {
                    statusDisplay.textContent = `Caching exact ${modeLabel} metrics for all ${fullDictionary.length.toLocaleString()} guesses...`;
                } else {
                    const readyLabel = isBrowseMode()
                        ? `${browseModeLabel()} · ${eligibleNow.length.toLocaleString()} valid guesses`
                        : `${sortMode === 'l2' ? 'Exact L2 least-squares' : 'Exact L1 average'} · ${eligibleNow.length.toLocaleString()} valid guesses`;
                    statusDisplay.textContent = `${readyLabel} · caching ${modeLabel} in background...`;
                }
                j.timer = setInterval(() => {
                    if (activeJob !== j) return;
                    renderProgressRows(j);
                    const secs = ((performance.now() - j.started) / 1000).toFixed(1);
                    const pct = Math.min(99, Math.round((100 * j.doneCount) / Math.max(1, j.totalToEval)));
                    if (!j.background) {
                        statusDisplay.textContent = `Caching all ${modeLabel} metrics: ${pct}% (${j.doneCount.toLocaleString()} / ${j.totalToEval.toLocaleString()}) · ${secs}s`;
                    } else {
                        const readyLabel = isBrowseMode()
                            ? `${browseModeLabel()} · ${getEligibleWords().length.toLocaleString()} valid guesses`
                            : `${sortMode === 'l2' ? 'Exact L2 least-squares' : 'Exact L1 average'} · ${getEligibleWords().length.toLocaleString()} valid guesses`;
                        statusDisplay.textContent = `${readyLabel} · caching ${modeLabel} (${pct}%)`;
                    }
                }, 140);
                startStream(j);
            });
        }

        function finishJob(j) {
            clearInterval(j.timer);
            const secs = ((performance.now() - j.started) / 1000).toFixed(2);
            const lookups = j.hits + j.misses;
            const hitSuffix = lookups > 0 && j.hits > 0 ? ` · ${Math.round(100 * j.hits / lookups)}% tree reused` : '';
            const p = j.pool;

            if (activeJob === j) activeJob = null;

            if (j.kind === 'all-eval') {
                const key = j.obj === 1 ? 'l2' : 'l1';
                posAllCached[key] = true;
                posSortedAll[key] = null;
                buildSortedAllForObj(j.obj);
                persistCurrentPosMetrics();

                const eligible = getEligibleWords();
                const bothReady = posAllCached.l1 && posAllCached.l2;
                const cacheSuffix = bothReady
                    ? 'L1 & L2 cached for all words'
                    : `${j.obj === 1 ? 'L2' : 'L1'} cached for all words`;

                if (isBrowseMode()) {
                    const sIdx = (currentPage - 1) * PAGE_SIZE;
                    renderCurrentPageRows(eligible.slice(sIdx, sIdx + PAGE_SIZE), 0, true);
                    statusDisplay.textContent = `${browseModeLabel()} · ${secs}s`;
                } else if ((sortMode === 'l1' && j.obj === 0) || (sortMode === 'l2' && j.obj === 1)) {
                    const sorted = getFilteredFromSortedAll(j.obj) || [];
                    renderFrontierPage(sorted, j.obj, true, sorted.length);
                    const label = j.obj === 1 ? 'Exact L2 least-squares' : 'Exact L1 average';
                    statusDisplay.textContent = `${label} · ${secs}s`;
                } else if (bothReady) {
                    const curObj = sortMode === 'l2' ? 1 : 0;
                    const label = curObj === 1 ? 'Exact L2 least-squares' : 'Exact L1 average';
                    statusDisplay.textContent = `${label} (cached)`;
                }

                // Automatically cache sibling objective in background for fast positions so switching L1 <-> L2 <-> Alpha is 0.00s!
                const otherObj = 1 - j.obj;
                if (remainingAnswers.length <= AUTO_ALL_MAX_ANSWERS && !posAllCached[otherObj === 1 ? 'l2' : 'l1']) {
                    startAllEvalJob(otherObj, true);
                    return;
                }
                requestPoolDeltaFlush(p);
                return;
            }

            if (j.kind === 'lazy-turn1-list' && j.background) {
                const key = j.obj === 1 ? 'l2' : 'l1';
                const allDone = fullDictionary.every(w => getExactMetric(w, j.obj));
                if (allDone) {
                    posAllCached[key] = true;
                    posSortedAll[key] = null;
                    buildSortedAllForObj(j.obj);
                }
                persistCurrentPosMetrics();
                statusDisplay.textContent = j.baseStatus || statusDisplay.textContent;
                requestPoolDeltaFlush(p);
                return;
            }

            if (j.kind === 'page-eval' || j.kind === 'lazy-turn1-list') {
                persistCurrentPosMetrics();
                if (j.reSortAfter) {
                    const sorted = j.allFilteredWords
                        .map(w => getExactMetric(w, j.obj))
                        .filter(Boolean)
                        .sort((a, b) => (a.objVal - b.objVal) || commonCmp(a.word, b.word));
                    renderFrontierPage(sorted, j.obj, true, j.allFilteredWords.length);
                    statusDisplay.textContent = `Exact ${j.obj === 1 ? 'L2 least-squares' : 'L1 average'} · ${secs}s`;
                } else {
                    renderCurrentPageRows(j.displayWords, j.obj, true);
                    statusDisplay.textContent = `${browseModeLabel()} · ${secs}s`;
                }
            } else if (j.kind === 'frontier' || j.kind === 'lazy-turn1-frontier') {
                persistCurrentPosMetrics();
                if (j.candidates) collectPageRows(j);
                const finalTop = j.top.slice().sort((a, b) => (a.objVal - b.objVal) || commonCmp(a.word, b.word));
                // A page with skipped predecessors is not a complete top-K list.
                if (j.unfiltered && !j.rankOffset) {
                    const slot = j.obj === 1 ? globalFrontier.l2 : globalFrontier.l1;
                    if (j.neededK >= slot.k) {
                        slot.k = j.neededK;
                        slot.list = finalTop;
                    }
                    if (j.obj === 0 && remainingAnswers.length >= CACHE_MIN_ANSWERS && finalTop.length > 0) {
                        treeCache.seedWords = finalTop.slice(0, TOP_K).map(c => c.word);
                    }
                    rememberResult(j.cacheKey, finalTop, p.total || fullDictionary.length, secs, p.workers.length, p.engine);
                }
                renderFrontierPage(finalTop, j.obj, true, j.totalEligible, j.rankOffset);
                const statusLabel = j.obj === 1 ? 'Exact L2 least-squares' : 'Exact L1 average';
                const suffix = j.kind === 'lazy-turn1-frontier' ? ` (lazy Δ · ${j.doneCount.toLocaleString()}/${j.candidates.length.toLocaleString()} candidates checked · ${j.doneSubsets} bucket${j.doneSubsets === 1 ? '' : 's'})` : '';
                statusDisplay.textContent = `${statusLabel} · ${secs}s${suffix}`;
            }

            requestPoolDeltaFlush(p);
        }

        // ---- Lazy Single-Bucket Exact-Integer Turn-1 Delta Updater ----
        function buildLazyTurn1Context(obj) {
            if (guessHistory.length !== 0 || isBackupMode) return null;
            const bytes = obj === 1 ? preseededTurn1.l2Bytes : preseededTurn1.l1Bytes;
            if (!bytes || bytes.byteLength !== fullDictionary.length * 24) return null;
            if (fnvHash(fullDictionary.join(',')) !== preseededTurn1.dictHash) return null;
            if (!Array.isArray(preseededTurn1.baseAnswers) || preseededTurn1.baseAnswers.length === 0) return null;
            const current = currentVersion();
            const base = answerVersion(preseededTurn1.baseAnswers);
            if (sameVersion(base, current)) return null;
            // LazyBounds.lazy_exact needs a complete baseline for each histogram
            // bin. The packed last bin folds turns >8 into 8. If any information
            // was lost, use a fresh search instead of subtracting incompatible bins.
            const dv = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
            const depths = new Uint8Array(fullDictionary.length);
            for (let g = 0; g < fullDictionary.length; g++) {
                const off = g * 24;
                let n = 0, total = 0, score = 0;
                for (let d = 1; d <= 8; d++) {
                    const c = dv.getUint16(off + 6 + 2 * d, true);
                    if (c) depths[g] = d;
                    n += c;
                    total += c * d;
                    score += c * (obj === 1 ? d * d : d);
                }
                if (n !== preseededTurn1.baseAnswerSet.size || total !== dv.getUint32(off + 4, true)
                    || score !== dv.getUint32(off, true)
                    || dv.getUint16(off + 8, true) !== Number(preseededTurn1.baseAnswerSet.has(fullDictionary[g]))) {
                    return null;
                }
            }
            const ctx = { obj, dv, depths, current, deltas: new Map() };
            ctx.original = changeSet(ctx, base);
            return ctx;
        }

        function finalizeLazyTurn1Guess(j, gs) {
            let lastNonZero = 0;
            for (let d = 1; d < gs.hist.length; d++) {
                if (gs.hist[d] > 0) lastNonZero = d;
            }
            const histArr = [0];
            for (let d = 1; d <= lastNonZero; d++) histArr.push(gs.hist[d]);
            recordExactMetric(j.obj, gs.g, gs.objVal, gs.total, histArr, gs.heights);
            j.doneCount++;
            if (j.kind === 'lazy-turn1-list' && !j.reSortAfter && !j.background) j.rowsChanged = true;
            if (j.kind === 'lazy-turn1-frontier') {
                const c = j.byGuess.get(gs.g);
                c.result = { word: fullDictionary[gs.g], g: gs.g, objVal: gs.objVal, total: gs.total, hist: histArr };
                c.exact = { g: gs.g, score: gs.objVal };
                moveEndpoint(j.lows, c.low, c.exact);
                moveEndpoint(j.highs, c.high, c.exact);
                narrowPage(j);
                j.topChanged = true;
            }
        }

        function enqueueLazyTurn1Guess(j, g, newSubsetsOut) {
            const existing = getExactMetric(fullDictionary[g], j.obj);
            if (existing && !j.forceRecompute) {
                finalizeLazyTurn1Guess(j, {
                    g,
                    objVal: existing.objVal,
                    total: existing.total,
                    hist: Int32Array.from(existing.hist),
                    pending: 0
                });
                return;
            }
            const ctx = j.ctx;
            const off = g * 24;
            const { delta, record } = ctx.sources.get(g);
            const hist = new Int32Array(16);
            if (record) hist.set(record.hist);
            else for (let d = 1; d <= 8; d++) hist[d] = ctx.dv.getUint16(off + 6 + 2 * d, true);
            const gs = {
                g, hist, pending: 0,
                objVal: record ? record.objVal : ctx.dv.getUint32(off, true),
                total: record ? record.total : ctx.dv.getUint32(off + 4, true),
                heights: record ? record.heights.slice() : new Uint8Array(243)
            };

            const [g0, g1, g2, g3, g4] = fullDictCodes[g];
            const feedback = t => getPatternCode(g0, g1, g2, g3, g4, t[0], t[1], t[2], t[3], t[4]);
            const touchedPats = new Set();
            for (const i of delta.added) touchedPats.add(feedback(fullDictCodes[i]));
            for (const i of delta.removed) touchedPats.add(feedback(fullDictCodes[i]));
            const applyGrp = (grp, patCode, sign) => {
                const c = grp.length;
                if (sign > 0) gs.heights[patCode] = c === 0 || patCode === 242 ? 1 : c <= 2 ? c + 1 : 0;
                if (c === 0) return;
                if (patCode === 242) {
                    gs.objVal += sign * c;
                    gs.total += sign * c;
                    gs.hist[1] += sign * c;
                } else if (c === 1) {
                    gs.objVal += sign * (ctx.obj === 1 ? 4 : 2);
                    gs.total += sign * 2;
                    gs.hist[2] += sign;
                } else if (c === 2) {
                    gs.objVal += sign * (ctx.obj === 1 ? 13 : 5);
                    gs.total += sign * 5;
                    gs.hist[2] += sign;
                    gs.hist[3] += sign;
                } else {
                    const storeKey = subsetStoreKey(ctx.obj, 0, grp.map(u => ctx.unionAnswers[u]));
                    const cached = subsetResultStore.get(storeKey);
                    if (cached) {
                        if (sign > 0) gs.heights[patCode] = cached.hist.length - 1;
                        gs.objVal += sign * cached.objVal;
                        gs.total += sign * cached.total;
                        for (let d = 1; d < cached.hist.length; d++) {
                            gs.hist[d] += sign * (cached.hist[d] || 0);
                        }
                        return;
                    }
                    gs.pending++;
                    const key = grp.join(',');
                    let entry = j.subsetDedup.get(key);
                    if (!entry) {
                        const id = ++j.nextSubId;
                        entry = { id, key, storeKey, waiters: [{ gs, sign, patCode }] };
                        j.subsetDedup.set(key, entry);
                        j.subsetById.set(id, entry);
                        newSubsetsOut.push({ id, grp: Uint16Array.from(grp), isSolved: 0 });
                    } else {
                        entry.waiters.push({ gs, sign, patCode });
                    }
                }
            };

            // Only changed patterns need solving. For untouched legacy buckets
            // infer empty/singleton/pair heights and keep zero for unknowns.
            const groups = new Map();
            for (const p of touchedPats) groups.set(p, { old: [], now: [] });
            const sizes = new Uint32Array(243);
            for (let u = 0; u < ctx.unionCodes.length; u++) {
                const pat = feedback(ctx.unionCodes[u]);
                const id = ctx.unionG[u];
                const pair = groups.get(pat);
                if (containsGuess(ctx.current, id)) {
                    sizes[pat]++;
                    if (pair) pair.now.push(u);
                }
                if (pair && containsGuess(delta.version, id)) pair.old.push(u);
            }
            for (let p = 0; p < 243; p++) {
                if (sizes[p] <= 2) gs.heights[p] = p === 242 ? 1 : sizes[p] + 1;
            }
            for (const [p, pair] of groups) {
                applyGrp(pair.old, p, -1);
                applyGrp(pair.now, p, +1);
            }

            if (gs.pending === 0) {
                finalizeLazyTurn1Guess(j, gs);
            }
        }

        // Maintain the two order statistics in LazyBounds.dynamic_page.
        // Endpoint lists are independent of dispatch order. Use integer pairs
        // so large conservative scores never lose the dictionary tie break.
        function compareKey(a, b) {
            return a.score - b.score || a.g - b.g;
        }

        function keyPosition(sorted, key) {
            let lo = 0, hi = sorted.length;
            while (lo < hi) {
                const mid = (lo + hi) >>> 1;
                if (compareKey(sorted[mid], key) < 0) lo = mid + 1;
                else hi = mid;
            }
            return lo;
        }

        function moveEndpoint(sorted, old, exact) {
            if (old.score === exact.score) return;
            sorted.splice(keyPosition(sorted, old), 1);
            sorted.splice(keyPosition(sorted, exact), 0, exact);
        }

        function initPageTracking(j, start) {
            j.pageStart = start - j.rankOffset;
            j.initialOffset = j.rankOffset;
            j.byGuess = new Map();
            j.candidates.forEach((c, index) => {
                c.index = index;
                c.low = { score: c.lb, g: c.g };
                c.high = { score: c.ub, g: c.g };
                j.byGuess.set(c.g, c);
            });
            j.lows = j.candidates.map(c => c.low);
            j.byHigh = j.candidates.slice().sort((a, b) => compareKey(a.high, b.high));
            j.highs = j.byHigh.map(c => c.high);
            j.left = 0;
            j.right = j.candidates.length;
            j.skipped = 0;
            narrowPage(j);
        }

        function narrowPage(j) {
            j.first = j.lows[j.pageStart];
            j.last = j.highs[j.neededK - 1];
            // Thresholds move inward only. Each end visits a row at most once.
            // Assigned words finish normally, including those waiting on a shared result.
            const drop = c => {
                if (!c.skipped && c.index >= j.candCursor) {
                    c.skipped = true;
                    j.skipped++;
                }
            };
            while (j.left < j.byHigh.length && compareKey(j.byHigh[j.left].high, j.first) < 0) {
                drop(j.byHigh[j.left++]);
            }
            while (j.right && compareKey(j.candidates[j.right - 1].low, j.last) > 0) {
                drop(j.candidates[--j.right]);
            }
        }

        function collectPageRows(j) {
            // Count predecessors from the updated upper keys, including exact
            // results that moved ahead of this page after they were scheduled.
            j.rankOffset = j.initialOffset + keyPosition(j.highs, j.first);
            j.top = [];
            for (const c of j.candidates) {
                if (c.exact && compareKey(c.exact, j.first) >= 0 && compareKey(c.exact, j.last) <= 0) {
                    j.top.push(c.result);
                }
            }
            j.top.sort((a, b) => a.objVal - b.objVal || a.g - b.g);
        }

        function lazyLimit(j) {
            return j.candidates ? j.candidates.length - j.skipped : j.totalWords;
        }

        function lazyProgress(j) {
            const total = j.candidates?.length ?? j.totalWords;
            const limit = lazyLimit(j);
            const left = limit - j.doneCount;
            const pct = Math.floor(100 * (total - left) / total);
            const now = performance.now();
            const secs = ((now - j.started) / 1000).toFixed(1);
            const eta = estimateTime(j, left, j.doneCount);
            const skipped = total > limit ? ` · ${(total - limit).toLocaleString()} ruled out` : '';
            const unit = j.candidates ? 'page candidates' : 'guesses';
            const label = j.background ? j.baseStatus + ' · Saving' : 'Lazy update';
            return `${label} ${j.obj === 1 ? 'L2' : 'L1'} · ${(total - left).toLocaleString()}/${total.toLocaleString()} ${unit} (${pct}%)${skipped} · ${left.toLocaleString()} left · ${j.doneSubsets.toLocaleString()} buckets solved · ${secs}s elapsed · ${eta}`;
        }

        function startLazyTurn1ListJob(obj, wordsToEval, displayWords, reSortAfter, allFilteredWords = null, background = false) {
            const ctx = buildLazyTurn1Context(obj);
            if (!ctx) return false;
            if (!background) cancelActiveJob();
            const expectedPk = currentPosKey();
            const statusBeforePool = statusDisplay.textContent;
            const ids = wordsToEval.map(w => fullDictIndex.get(w)).filter(x => x !== undefined);
            prepareLazySources(ctx, ids, false);
            ensurePool(obj, (p) => {
                if (currentPosKey() !== expectedPk) return;
                if (background && activeJob) return;
                const jobId = ++nextJobId;
                const j = activeJob = {
                    kind: 'lazy-turn1-list', jobId, pool: p, obj, ctx, background, ids, candCursor: 0,
                    baseStatus: /^(Preparing|Loading)/.test(statusBeforePool) ? `${sortMode === 'l2' ? 'Exact L2 least-squares' : 'Exact L1 average'} (cached)` : statusBeforePool,
                    displayWords, allFilteredWords: allFilteredWords || displayWords,
                    reSortAfter: !!reSortAfter, forceRecompute: false,
                    subsetDedup: new Map(), subsetById: new Map(),
                    nextSubId: 0, totalWords: ids.length, doneCount: 0, doneSubsets: 0,
                    hits: 0, misses: 0, started: performance.now(), timer: null
                };
                statusDisplay.textContent = lazyProgress(j);
                j.timer = setInterval(() => {
                    if (activeJob !== j) return;
                    renderProgressRows(j);
                    statusDisplay.textContent = lazyProgress(j);
                }, background ? 1000 : 150);
                startStream(j);
            }, ctx.customTargets, wordsToEval.length);
            return true;
        }

        // Evaluate LazyBounds.local_interval for a single reference.
        function referenceBounds(ctx, g, ref, counts) {
            const { delta, record } = ref;
            const { version, added, removed } = delta;
            const cost = d => ctx.obj ? d * d : d;
            const score = record ? record.objVal : ctx.dv.getUint32(g * 24, true);
            const depth = record ? record.hist.length - 1 : ctx.depths[g];
            const oldGreen = containsGuess(version, g);
            const newGreen = containsGuess(ctx.current, g);
            const commonSelf = oldGreen & newGreen;
            const floor = (version.count - removed.length - commonSelf) * cost(2);
            const nRemoved = removed.length - oldGreen + commonSelf;
            const cap = score - oldGreen - nRemoved * cost(2);
            if (cap < floor) return null;

            let upper = cap + newGreen;
            counts.fill(0);
            const w = fullDictCodes[g];
            for (const i of added) {
                if (i === g) continue;
                const t = fullDictCodes[i];
                const pat = getPatternCode(w[0], w[1], w[2], w[3], w[4], t[0], t[1], t[2], t[3], t[4]);
                // Unknown legacy bucket heights are zero. Never use a height
                // from another guess, objective, or version.
                const h = record?.heights[pat] || depth;
                upper += cost(h + ++counts[pat]);
            }
            let lower = score - oldGreen;
            if (nRemoved) {
                let maxDepth = 2, surplus = cap - floor;
                while (surplus >= cost(maxDepth + 1) - cost(2)) {
                    maxDepth++;
                    surplus -= cost(maxDepth) - cost(2);
                }
                for (let i = 1; i <= nRemoved; i++) lower -= cost(maxDepth + i);
            }
            return {
                lb: Math.max(floor, lower) + newGreen + (added.length - newGreen + commonSelf) * cost(2),
                ub: upper
            };
        }

        function lazyPageWindow(ctx, eligible, start, end, forceRecompute) {
            const counts = new Uint32Array(243);
            const rows = [];
            for (const word of eligible) {
                const g = fullDictIndex.get(word);
                const known = !forceRecompute && getExactMetric(word, ctx.obj);
                if (known) {
                    rows.push({ g, lb: known.objVal, ub: known.objVal });
                    continue;
                }
                let lb = 0, ub = Infinity;
                for (const ref of references(ctx, g, forceRecompute)) {
                    const bounds = referenceBounds(ctx, g, ref, counts);
                    if (!bounds) return null;
                    lb = Math.max(lb, bounds.lb);
                    ub = Math.min(ub, bounds.ub);
                }
                // Conflicting references are not evidence for pruning.
                if (lb > ub) return null;
                rows.push({ g, lb, ub });
            }

            // Each exact order statistic lies between the same order
            // statistics of the two endpoint lists. Keep all overlapping rows.
            rows.sort((a, b) => a.lb - b.lb || a.g - b.g);
            const first = rows[start];
            const last = rows.slice().sort((a, b) => a.ub - b.ub || a.g - b.g)[end - 1];
            let rankOffset = 0;
            const candidates = [];
            for (const r of rows) {
                if (r.ub < first.lb || (r.ub === first.lb && r.g < first.g)) rankOffset++;
                else if (r.lb < last.ub || (r.lb === last.ub && r.g <= last.g)) candidates.push(r);
            }
            return { candidates, rankOffset };
        }

        function startLazyTurn1FrontierJob(obj, neededK, eligible, ck, isUnfiltered, forceRecompute = false) {
            const ctx = buildLazyTurn1Context(obj);
            if (!ctx) return false;
            const start = (currentPage - 1) * PAGE_SIZE;
            const pageWindow = lazyPageWindow(ctx, eligible, start, neededK, forceRecompute);
            if (!pageWindow) return false;
            cancelActiveJob();
            const { candidates, rankOffset } = pageWindow;
            const missing = candidates.filter(c => forceRecompute || !getExactMetric(fullDictionary[c.g], obj));
            if (!missing.length) {
                const exact = candidates.map(c => getExactMetric(fullDictionary[c.g], obj));
                renderFrontierPage(exact, obj, true, eligible.length, rankOffset);
                statusDisplay.textContent = `Exact ${obj === 1 ? 'L2' : 'L1'} · page cached`;
                return true;
            }
            prepareLazySources(ctx, missing.map(c => c.g), forceRecompute);
            ensurePool(obj, (p) => {
                const jobId = ++nextJobId;
                const j = activeJob = {
                    kind: 'lazy-turn1-frontier', jobId, pool: p, obj, ctx,
                    neededK: neededK - rankOffset, rankOffset, cacheKey: ck, unfiltered: isUnfiltered, forceRecompute: !!forceRecompute,
                    totalEligible: eligible.length, candidates, candCursor: 0,
                    top: [], topChanged: false,
                    subsetDedup: new Map(), subsetById: new Map(),
                    nextSubId: 0, doneCount: 0, doneSubsets: 0,
                    hits: 0, misses: 0, started: performance.now(), timer: null
                };
                initPageTracking(j, start);
                statusDisplay.textContent = lazyProgress(j);
                j.timer = setInterval(() => {
                    if (activeJob !== j) return;
                    renderProgressRows(j);
                    statusDisplay.textContent = lazyProgress(j);
                }, 160);
                startStream(j);
            }, ctx.customTargets, missing.length);
            return true;
        }

        function refreshView(recompute = false, forceFullFrontier = false) {
            // A cached page can return immediately. Retire the old page's work
            // first so late results cannot replace the current rows.
            if (recompute || (activeJob && activeJob.kind !== 'all-eval')) cancelActiveJob();
            if (pool && pool.readyCount < pool.workers.length) pool.onReady = null;
            const eligible = getEligibleWords();
            if (guessFilter) {
                filterPill.style.display = 'inline-block';
                filterPill.textContent = `filter: ${guessFilter} (${eligible.length.toLocaleString()})`;
            } else {
                filterPill.style.display = 'none';
            }

            updatePagerUI(eligible.length);

            if (eligible.length === 0) {
                wordListDisplay.innerHTML = `<div style="text-align:center; color:#a8abb2; padding:1.25rem; background:#262628; border-radius:5px;">No valid non-repeated guesses match "<code>${guessFilter}</code>".</div>`;
                statusDisplay.textContent = 'No matching guesses';
                return;
            }

            const startIdx = (currentPage - 1) * PAGE_SIZE;
            const pageWords = eligible.slice(startIdx, startIdx + PAGE_SIZE);

            // MODE 1: Browse (Most Common or Alphabetical) across ALL valid non-repeated guesses (reuses cached L1 & L2 with zero recomputation!)
            if (isBrowseMode()) {
                const label = browseModeLabel();
                renderCurrentPageRows(pageWords, 0, true);

                // For fast positions (<= 45 remaining answers), auto-cache ALL valid guesses for BOTH L1 and L2!
                if (remainingAnswers.length <= AUTO_ALL_MAX_ANSWERS) {
                    if (!posAllCached.l1) {
                        if (activeJob && activeJob.kind === 'all-eval' && activeJob.obj === 0) {
                            activeJob.background = false;
                            activeJob.pageWordSet = new Set(pageWords);
                            return;
                        }
                        startAllEvalJob(0, false);
                        return;
                    }
                    if (!posAllCached.l2) {
                        if (activeJob && activeJob.kind === 'all-eval' && activeJob.obj === 1) {
                            statusDisplay.textContent = `${label} · caching L2...`;
                            return;
                        }
                        statusDisplay.textContent = `${label} · caching L2...`;
                        startAllEvalJob(1, true);
                        return;
                    }
                    statusDisplay.textContent = `${label} (cached)`;
                    return;
                }

                // Large positions (> 45 remaining answers): reuse any already-computed L1 OR L2 metric; only compute missing words!
                const missing = pageWords.filter(w => !getExactMetric(w, 0) && !getExactMetric(w, 1));
                if (missing.length === 0) {
                    statusDisplay.textContent = `${label} (cached)`;
                    return;
                }
                // Lazy single-bucket delta when Turn-1 answers differ from precomputed base by custom words!
                if (startLazyTurn1ListJob(0, missing, pageWords, false)) {
                    return;
                }
                cancelActiveJob();
                ensurePool(0, (p) => {
                    const jobId = ++nextJobId;
                    const ids = missing.map(w => p.dictIndex.get(w)).filter(x => x !== undefined);
                    const j = activeJob = {
                        kind: 'page-eval', jobId, pool: p, obj: 0,
                        displayWords: pageWords, ids, next: 0, doneCount: 0,
                        hits: 0, misses: 0, started: performance.now(),
                        reSortAfter: false, timer: null
                    };
                    statusDisplay.textContent = `Computing exact stats for ${ids.length} word${ids.length === 1 ? '' : 's'} on page ${currentPage}...`;
                    j.timer = setInterval(() => {
                        if (activeJob !== j) return;
                        renderProgressRows(j);
                        const secs = ((performance.now() - j.started) / 1000).toFixed(1);
                        statusDisplay.textContent = `Page ${currentPage}: ${j.doneCount} / ${ids.length} words evaluated · ${secs}s`;
                    }, 150);
                    startStream(j);
                }, null, missing.length);
                return;
            }

            // MODE 4: Shannon Entropy across ALL valid non-repeated guesses (fast exact calculation + cached per position)
            if (sortMode === 'entropy') {
                let wasCached = !recompute && !!posEntropySorted;
                let elapsedSecs = '0.00';
                if (!posEntropySorted || recompute) {
                    const t0 = performance.now();
                    posEntropySorted = computeAllEntropies();
                    elapsedSecs = ((performance.now() - t0) / 1000).toFixed(2);
                    wasCached = false;
                }
                const used = new Set(guessHistory.map(t => t.guess));
                let globalBestEntropy = null;
                const filtered = [];
                for (let i = 0; i < posEntropySorted.length; i++) {
                    const item = posEntropySorted[i];
                    if (used.has(item.word)) continue;
                    if (!globalBestEntropy) globalBestEntropy = item;
                    if (matchesGuessPattern(item.word, guessFilter)) filtered.push(item);
                }
                renderEntropyPage(filtered, filtered.length, globalBestEntropy);
                statusDisplay.textContent = wasCached
                    ? `Shannon entropy (cached)`
                    : `Shannon entropy · ${elapsedSecs}s`;
                return;
            }

            // MODE 2 (L1 Avg) & MODE 3 (L2 Least Squares) across ALL valid non-repeated guesses
            const obj = sortMode === 'l2' ? 1 : 0;
            const objKey = obj === 1 ? 'l2' : 'l1';
            const otherKey = obj === 1 ? 'l1' : 'l2';
            const neededK = Math.min(eligible.length, currentPage * PAGE_SIZE);
            const ck = resultCacheKey(obj, neededK);
            const frontier = obj === 1 ? globalFrontier.l2 : globalFrontier.l1;

            // Fast path 0: ALL valid guesses already cached for this objective -> 0.00s instant sort/filter/pagination!
            if (!recompute && posAllCached[objKey]) {
                const sorted = getFilteredFromSortedAll(obj);
                if (sorted) {
                    renderFrontierPage(sorted, obj, true, sorted.length);
                    const label = obj === 1 ? 'Exact L2 least-squares' : 'Exact L1 average';
                    statusDisplay.textContent = `${label} (cached)`;
                    if (remainingAnswers.length <= AUTO_ALL_MAX_ANSWERS && !posAllCached[otherKey]) {
                        if (!activeJob || activeJob.kind !== 'all-eval' || activeJob.obj !== (1 - obj)) {
                            startAllEvalJob(1 - obj, true);
                        }
                    }
                    return;
                }
            }

            // Fast path 0b: all eligible words (e.g. wildcard filter) already cached individually -> 0.00s instant!
            if (!recompute && eligible.length <= 200 && eligible.every(w => getExactMetric(w, obj) !== null)) {
                const sorted = eligible
                    .map(w => getExactMetric(w, obj))
                    .sort((a, b) => (a.objVal - b.objVal) || commonCmp(a.word, b.word));
                if (!guessFilter && sorted.length > frontier.k) {
                    frontier.k = sorted.length;
                    frontier.list = sorted.slice();
                }
                renderFrontierPage(sorted, obj, true, eligible.length);
                statusDisplay.textContent = `Exact ${obj === 1 ? 'L2 least-squares' : 'L1 average'} (cached)`;
                return;
            }

            // Fast path A0: an all-eval job for THIS objective is already running in background -> promote it!
            if (!recompute && activeJob && activeJob.kind === 'all-eval' && activeJob.obj === obj) {
                activeJob.background = false;
                renderFrontierPage([], obj, false, eligible.length);
                statusDisplay.textContent = `Finishing ${obj === 1 ? 'L2' : 'L1'} full cache (${Math.round((100 * activeJob.doneCount) / Math.max(1, activeJob.totalToEval))}%)...`;
                return;
            }

            // Fast path A: already computed frontier for this session (no filter)
            if (!recompute && !guessFilter && frontier.k >= neededK && frontier.list.length >= neededK) {
                renderFrontierPage(frontier.list, obj, true, eligible.length);
                statusDisplay.textContent = `${obj === 1 ? 'Exact L2 least-squares' : 'Exact L1 average'} (cached) · `;
                const redo = document.createElement('a');
                redo.href = '#';
                redo.textContent = 'Recompute';
                redo.onclick = (e) => { e.preventDefault(); refreshView(true, true); };
                statusDisplay.appendChild(redo);
                return;
            }

            // Fast path B: persisted IndexedDB / Pre-seeded opening result cache (no filter)
            if (!recompute && !guessFilter && remainingAnswers.length >= CACHE_MIN_ANSWERS && resultCache[ck]) {
                const hit = resultCache[ck];
                const map = obj === 1 ? posExactL2 : posExactL1;
                const used = new Set(guessHistory.map(t => t.guess));
                const list = [];
                hit.top.forEach(item => {
                    if (used.has(item.word)) return;
                    const g = fullDictIndex.get(item.word);
                    if (g === undefined) return;
                    const objVal = item.objVal !== undefined ? item.objVal : item.total;
                    const rec = { word: item.word, g, objVal, total: item.total, hist: item.hist };
                    map.set(item.word, rec);
                    list.push(rec);
                });
                if (list.length >= neededK) {
                    list.sort((a, b) => (a.objVal - b.objVal) || commonCmp(a.word, b.word));
                    frontier.k = Math.max(frontier.k, list.length);
                    frontier.list = list;
                    renderFrontierPage(frontier.list, obj, true, eligible.length);
                    statusDisplay.textContent = `${obj === 1 ? 'Exact L2 least-squares' : 'Exact L1 average'} · ${hit.secs.toFixed(2)}s (cached) · `;
                    const redo = document.createElement('a');
                    redo.href = '#';
                    redo.textContent = 'Recompute';
                    redo.onclick = (e) => { e.preventDefault(); refreshView(true, true); };
                    statusDisplay.appendChild(redo);
                    return;
                }
            }

            // Retire the previous page's clickable rows before waiting for workers.
            renderFrontierPage([], obj, false, eligible.length);

            // Apply the same page bounds to filtered and unfiltered turn-one rankings.
            const isUnfiltered = !guessFilter;
            if (bootstrapPending && guessHistory.length === 0) {
                statusDisplay.textContent = 'Loading precomputed Turn-1 cache...';
                return;
            }
            if (guessHistory.length === 0 && startLazyTurn1FrontierJob(obj, neededK, eligible, ck, isUnfiltered, recompute)) {
                return;
            }

            // Without a compatible baseline, directly evaluate short filtered lists.
            if (guessFilter && eligible.length <= 100) {
                const missing = recompute ? eligible : eligible.filter(w => !getExactMetric(w, obj));
                if (missing.length === 0) {
                    const sorted = eligible.map(w => getExactMetric(w, obj)).sort((a, b) => (a.objVal - b.objVal) || commonCmp(a.word, b.word));
                    renderFrontierPage(sorted, obj, true, eligible.length);
                    statusDisplay.textContent = `Exact ${obj === 1 ? 'L2 least-squares' : 'L1 average'} (cached)`;
                    return;
                }
                cancelActiveJob();
                renderCurrentPageRows(pageWords, obj, false);
                ensurePool(obj, (p) => {
                    const jobId = ++nextJobId;
                    const ids = missing.map(w => p.dictIndex.get(w)).filter(x => x !== undefined);
                    const j = activeJob = {
                        kind: 'page-eval', jobId, pool: p, obj,
                        displayWords: pageWords, allFilteredWords: eligible,
                        ids, next: 0, doneCount: 0, hits: 0, misses: 0,
                        started: performance.now(), reSortAfter: true, timer: null
                    };
                    statusDisplay.textContent = `Evaluating ${ids.length} matching guess${ids.length === 1 ? '' : 'es'} for exact ${obj === 1 ? 'L2' : 'L1'} sort...`;
                    j.timer = setInterval(() => {
                        if (activeJob !== j) return;
                        renderProgressRows(j);
                        const secs = ((performance.now() - j.started) / 1000).toFixed(1);
                        statusDisplay.textContent = `Evaluating matching guesses: ${j.doneCount} / ${ids.length} · ${secs}s`;
                    }, 150);
                    startStream(j);
                }, null, missing.length);
                return;
            }

            // Fast path E: Future Guesses (Guess 2+) Subtree Walk (`lookup_position_best`) -> zero recomputation when node is in cached subtree!
            cancelActiveJob();
            const expectedPk = currentPosKey();
            ensurePool(obj, (p) => {
                if (currentPosKey() !== expectedPk) return;
                const used = new Set(guessHistory.map(t => t.guess));
                if (guessHistory.length > 0
                    && !recompute
                    && !forceFullFrontier
                    && !guessFilter
                    && currentPage === 1
                    && p.subtreeBest
                    && !used.has(p.subtreeBest.word)) {
                    renderFrontierPage([p.subtreeBest], obj, true, eligible.length);
                    const label = obj === 1 ? 'Exact L2 least-squares' : 'Exact L1 average';
                    statusDisplay.textContent = `${label} (subtree cache) · `;
                    const rankMore = document.createElement('a');
                    rankMore.href = '#';
                    rankMore.textContent = `Rank top ${Math.min(PAGE_SIZE, eligible.length)}`;
                    rankMore.onclick = (e) => { e.preventDefault(); refreshView(false, true); };
                    statusDisplay.appendChild(rankMore);
                    statusDisplay.appendChild(document.createTextNode(' · '));
                    const redo = document.createElement('a');
                    redo.href = '#';
                    redo.textContent = 'Recompute';
                    redo.onclick = (e) => { e.preventDefault(); refreshView(true, true); };
                    statusDisplay.appendChild(redo);
                    return;
                }

                // Small pool (<= 45 remaining answers) not in subtree cache (or user requested a full page): evaluate all guesses!
                if (remainingAnswers.length <= AUTO_ALL_MAX_ANSWERS) {
                    if (recompute) {
                        if (obj === 1) { posExactL2 = new Map(); posNonSplit.l2 = null; }
                        else { posExactL1 = new Map(); posNonSplit.l1 = null; }
                        posAllCached[objKey] = false;
                        posSortedAll[objKey] = null;
                    }
                    startAllEvalJob(obj, false);
                    return;
                }

                // Global exact alpha-beta frontier search across all eligible words
                const jobId = ++nextJobId;
                const allowedSet = new Set(eligible);
                const seedSet = new Set();
                const seedQueue = [];

                // Seed with subtreeBest + any already-computed frontier/exact words first so cutoff tightens immediately!
                const seedCandidates = [];
                if (p.subtreeBest) seedCandidates.push(p.subtreeBest.word);
                if (frontier.list.length > 0) frontier.list.forEach(x => seedCandidates.push(x.word));
                treeCache.seedWords.forEach(w => seedCandidates.push(w));
                const seenSeedWords = new Set();
                for (const w of seedCandidates) {
                    if (seenSeedWords.has(w) || !allowedSet.has(w)) continue;
                    seenSeedWords.add(w);
                    const g = p.dictIndex.get(w);
                    if (g === undefined) continue;
                    const pos = p.rankedOrder.indexOf(g);
                    if (pos >= 0 && !seedSet.has(pos)) {
                        seedSet.add(pos);
                        seedQueue.push(pos);
                    }
                }

                const initialTop = [];
                if (!recompute && p.subtreeBest && allowedSet.has(p.subtreeBest.word)) {
                    initialTop.push(p.subtreeBest);
                    const sbPos = p.rankedOrder.indexOf(p.subtreeBest.g);
                    if (sbPos >= 0) {
                        seedSet.add(sbPos);
                        const qIdx = seedQueue.indexOf(sbPos);
                        if (qIdx >= 0) seedQueue.splice(qIdx, 1);
                    }
                }

                const j = activeJob = {
                    kind: 'frontier', jobId, pool: p, obj, neededK, cacheKey: ck,
                    unfiltered: isUnfiltered,
                    allowedSet, totalEligible: eligible.length,
                    top: initialTop, cutoff: Infinity, cutoffG: 0xffffffff,
                    seedQueue, seedSet,
                    next: 0, checked: initialTop.length, hits: 0, misses: 0, exhausted: false,
                    started: performance.now(), timer: null
                };
                if (initialTop.length > 0) {
                    if (initialTop.length >= neededK) {
                        const last = initialTop[neededK - 1];
                        j.cutoff = last.objVal;
                        j.cutoffG = last.g;
                    }
                    renderFrontierPage(j.top, obj, false, eligible.length);
                }
                statusDisplay.textContent = `Exact ${obj === 1 ? 'L2 least-squares' : 'L1 average'} search: top ${neededK} across ${eligible.length.toLocaleString()} guesses...`;
                j.timer = setInterval(() => {
                    if (activeJob !== j) return;
                    renderProgressRows(j);
                    const secs = ((performance.now() - j.started) / 1000).toFixed(1);
                    const lookups = j.hits + j.misses;
                    const hitSuffix = lookups > 0 && j.hits > 0 ? ` · ${Math.round(100 * j.hits / lookups)}% tree reused` : '';
                    statusDisplay.textContent = `Exact ${obj === 1 ? 'L2' : 'L1'} search: ${j.checked.toLocaleString()} / ${j.searchSize.toLocaleString()} checked · ${secs}s (${p.workers.length} cores${hitSuffix})`;
                }, 200);
                startStream(j);
            }, null, eligible.length);
        }

        function isRemaining(word) { return remainingAnswers.includes(word); }

        function percentileFromCum(cumCounts, n, p) {
            const target = p * n;
            let seen = 0;
            for (const entry of cumCounts) {
                seen += entry.count;
                if (seen >= target) return entry.turn;
            }
            return cumCounts.length ? cumCounts[cumCounts.length - 1].turn : 0;
        }

        function exactMedianFromCum(cumCounts, n) {
            if (n === 0 || cumCounts.length === 0) return 0;
            const loIdx = Math.floor((n - 1) / 2);
            const hiIdx = Math.floor(n / 2);
            let seen = 0, loVal = 0, hiVal = 0;
            for (const entry of cumCounts) {
                const next = seen + entry.count;
                if (loIdx >= seen && loIdx < next) loVal = entry.turn;
                if (hiIdx >= seen && hiIdx < next) hiVal = entry.turn;
                seen = next;
            }
            return (loVal + hiVal) / 2;
        }

        function fmtNum(v) { return Number.isInteger(v) ? String(v) : v.toFixed(1); }

        function computeCumulativeStats(item, n, priorGuesses) {
            const cumCounts = [];
            let winCount = 0, fastUnder4 = 0, solveNowCount = 0, max = 0, maxCount = 0, sumSq = 0;
            item.hist.forEach((c, d) => {
                if (!c) return;
                const turn = priorGuesses + d;
                cumCounts.push({ turn, count: c, isImmediate: d === 1 });
                if (turn <= 6) winCount += c;
                if (turn <= 4) fastUnder4 += c;
                if (d === 1) solveNowCount += c;
                if (turn > max) { max = turn; maxCount = c; }
                sumSq += c * turn * turn;
            });
            const avg = priorGuesses + item.total / n;
            const rms = Math.sqrt(sumSq / n);
            const lossCount = n - winCount;
            const median = exactMedianFromCum(cumCounts, n);
            const q25 = percentileFromCum(cumCounts, n, 0.25);
            const q75 = percentileFromCum(cumCounts, n, 0.75);
            const stdDev = Math.sqrt(Math.max(0, sumSq / n - avg * avg));
            const under4Pct = (100 * fastUnder4) / n;
            const solveNowPct = (100 * solveNowCount) / n;
            return { cumCounts, avg, rms, lossCount, median, q25, q75, stdDev, max, maxCount, under4Pct, solveNowPct };
        }

        function isGlobalOptimalGuess(item, obj) {
            if (!item) return false;
            const frontier = obj === 1 ? globalFrontier.l2 : globalFrontier.l1;
            if (!frontier.list || frontier.list.length === 0) return false;
            const best = frontier.list[0];
            return item.objVal === best.objVal;
        }

        function renderCurrentPageRows(pageWords, obj, finished) {
            const n = remainingAnswers.length;
            const priorGuesses = guessHistory.length;
            wordListDisplay.innerHTML = '';
            pageWords.forEach((word) => {
                if (isBrowseMode()) {
                    const recL1 = getExactMetric(word, 0);
                    const recL2 = getExactMetric(word, 1);
                    if (recL1) {
                        const stats1 = computeCumulativeStats(recL1, n, priorGuesses);
                        const altRms = recL2 ? computeCumulativeStats(recL2, n, priorGuesses).rms : null;
                        wordListDisplay.appendChild(buildWordRow(recL1, stats1, n, priorGuesses, isGlobalOptimalGuess(recL1, 0), 0, altRms));
                    } else if (recL2) {
                        const stats2 = computeCumulativeStats(recL2, n, priorGuesses);
                        wordListDisplay.appendChild(buildWordRow(recL2, stats2, n, priorGuesses, isGlobalOptimalGuess(recL2, 1), 1, null));
                    } else {
                        wordListDisplay.appendChild(buildPendingRow(word));
                    }
                    return;
                }
                const rec = getExactMetric(word, obj);
                if (rec) {
                    const stats = computeCumulativeStats(rec, n, priorGuesses);
                    wordListDisplay.appendChild(buildWordRow(rec, stats, n, priorGuesses, isGlobalOptimalGuess(rec, obj), obj, null));
                } else {
                    wordListDisplay.appendChild(buildPendingRow(word));
                }
            });
        }

        function computeAllEntropies() {
            const n = remainingCodes.length;
            const ng = fullDictCodes.length;
            const remSet = new Set(remainingAnswers);
            const counts = new Int32Array(243);
            const logLUT = new Float64Array(n + 1);
            for (let c = 1; c <= n; c++) logLUT[c] = c * Math.log2(c);
            const logN = n > 0 ? Math.log2(n) : 0;
            const out = new Array(ng);
            for (let g = 0; g < ng; g++) {
                const gc = fullDictCodes[g];
                const g0 = gc[0], g1 = gc[1], g2 = gc[2], g3 = gc[3], g4 = gc[4];
                counts.fill(0);
                for (let a = 0; a < n; a++) {
                    const t = remainingCodes[a];
                    counts[getPatternCode(g0, g1, g2, g3, g4, t[0], t[1], t[2], t[3], t[4])]++;
                }
                let sumCLogC = 0, sumSq = 0, maxB = 0, buckets = 0;
                for (let p = 0; p < 243; p++) {
                    const c = counts[p];
                    if (c > 0) {
                        buckets++;
                        sumCLogC += logLUT[c];
                        sumSq += c * c;
                        if (c > maxB) maxB = c;
                    }
                }
                const bits = n > 0 ? Math.max(0, logN - sumCLogC / n) : 0;
                const expLeft = n > 0 ? sumSq / n : 0;
                const word = fullDictionary[g];
                out[g] = { word, g, bits, expLeft, maxB, buckets, isRem: remSet.has(word) ? 1 : 0 };
            }
            out.sort((a, b) => {
                const diff = b.bits - a.bits;
                if (Math.abs(diff) > 1e-12) return diff;
                if (b.isRem !== a.isRem) return b.isRem - a.isRem;
                return a.g - b.g;
            });
            return out;
        }

        function renderEntropyPage(sortedList, totalEligible, globalBestEntropy = null) {
            const n = remainingAnswers.length;
            const priorGuesses = guessHistory.length;
            const startIdx = (currentPage - 1) * PAGE_SIZE;
            const pageSlice = sortedList.slice(startIdx, startIdx + PAGE_SIZE);
            updatePagerUI(totalEligible);
            wordListDisplay.innerHTML = '';
            const maxBits = n > 1 ? Math.log2(n) : 1;
            pageSlice.forEach((item) => {
                const isBest = !!globalBestEntropy
                    && Math.abs(item.bits - globalBestEntropy.bits) <= 1e-12
                    && item.isRem === globalBestEntropy.isRem;
                wordListDisplay.appendChild(buildEntropyRow(item, n, priorGuesses, maxBits, isBest));
            });
        }

        function buildEntropyRow(item, n, priorGuesses, maxBits, isBest) {
            const row = document.createElement('div');
            row.className = isBest ? 'word-row optimal-row' : 'word-row';
            row.dataset.word = item.word;
            row.title = 'Click to put word into guess input';
            row.onclick = (e) => {
                if (e.target.tagName === 'BUTTON') return;
                input.value = item.word;
                tiles.forEach((tile, i) => {
                    tile.textContent = item.word[i];
                    tile.setAttribute('data-state', 0);
                    tile.style.backgroundColor = colors[0];
                });
                maybeFocusInput();
            };

            const wordDiv = document.createElement('div');
            wordDiv.className = 'word-left';
            wordDiv.appendChild(document.createTextNode(item.word));
            if (isBest) {
                const tag = document.createElement('span');
                tag.className = 'candidate-tag candidate-tag-optimal';
                tag.textContent = 'Max Entropy';
                wordDiv.appendChild(tag);
            }
            if (isRemaining(item.word)) {
                if (!allAnswers.includes(item.word)) {
                    const tag = document.createElement('span');
                    tag.className = 'candidate-tag candidate-tag-backup';
                    tag.textContent = 'Backup Candidate';
                    wordDiv.appendChild(tag);
                    const addBtn = document.createElement('button');
                    addBtn.className = 'btn-sm-add';
                    addBtn.textContent = '+ Add as Answer';
                    addBtn.onclick = (e) => { e.stopPropagation(); addWordToValidAnswers(item.word); };
                    wordDiv.appendChild(addBtn);
                } else {
                    const tag = document.createElement('span');
                    tag.className = 'candidate-tag candidate-tag-normal';
                    tag.textContent = '(Possible Answer)';
                    wordDiv.appendChild(tag);
                }
            }

            const scoreDiv = document.createElement('div');
            scoreDiv.className = 'score-box';
            const cachedL1 = getExactMetric(item.word, 0);
            const tipLines = [
                `Shannon entropy: ${item.bits.toFixed(4)} bits (max ${maxBits.toFixed(4)})`,
                `Expected remaining: ${item.expLeft.toFixed(2)} of ${n}`,
                `Worst-case bucket: ${item.maxB} · Distinct patterns: ${item.buckets}`
            ];
            if (cachedL1) {
                tipLines.push(`Exact avg (L1): ${(priorGuesses + cachedL1.total / n).toFixed(3)}`);
            }
            tipLines.push(formatFreqTooltip(item.word));
            scoreDiv.title = tipLines.join('\n');

            const primary = document.createElement('div');
            primary.className = 'score-primary';
            const bitsSpan = document.createElement('span');
            bitsSpan.className = 'score-entropy';
            bitsSpan.textContent = `${item.bits.toFixed(3)} bits`;
            primary.appendChild(bitsSpan);

            const tail = document.createElement('div');
            tail.className = 'score-tail';
            tail.textContent = (n === 1 && item.isRem)
                ? `solves 100% · max 1 · 1 bucket`
                : `E[left] ${item.expLeft.toFixed(1)} · max ${item.maxB} · ${item.buckets} bucket${item.buckets === 1 ? '' : 's'}`;

            const bar = document.createElement('div');
            bar.className = 'dist-bar';
            const seg = document.createElement('span');
            if (n === 1 && item.isRem) {
                seg.style.width = '100%';
                seg.style.background = 'var(--green)';
            } else {
                seg.style.width = `${Math.min(100, Math.max(2, (100 * item.bits) / maxBits))}%`;
                seg.style.background = '#a855f7';
            }
            bar.appendChild(seg);

            scoreDiv.append(primary, tail, bar);
            row.append(wordDiv, scoreDiv);
            return row;
        }

        function renderFrontierPage(sortedList, obj, finished, totalEligible, rankOffset = 0) {
            const n = remainingAnswers.length;
            const priorGuesses = guessHistory.length;
            const startIdx = (currentPage - 1) * PAGE_SIZE;
            const pageSlice = sortedList.slice(startIdx - rankOffset, startIdx - rankOffset + PAGE_SIZE);
            updatePagerUI(totalEligible);
            wordListDisplay.innerHTML = '';
            if (pageSlice.length === 0) {
                wordListDisplay.innerHTML = `<div style="text-align:center; color:#8a8c90; padding:1.1rem; background:#262628; border-radius:5px;">Searching for ranks ${startIdx + 1}–${Math.min(startIdx + PAGE_SIZE, totalEligible)}...</div>`;
                return;
            }
            pageSlice.forEach((item) => {
                const stats = computeCumulativeStats(item, n, priorGuesses);
                const isBest = finished && isGlobalOptimalGuess(item, obj);
                wordListDisplay.appendChild(buildWordRow(item, stats, n, priorGuesses, isBest, obj));
            });
        }

        function buildPendingRow(word) {
            const row = document.createElement('div');
            row.className = 'word-row';
            row.dataset.word = word;
            row.title = 'Click to put word into guess input';
            row.onclick = (e) => {
                if (e.target.tagName === 'BUTTON') return;
                input.value = word;
                tiles.forEach((tile, i) => {
                    tile.textContent = word[i];
                    tile.setAttribute('data-state', 0);
                    tile.style.backgroundColor = colors[0];
                });
                maybeFocusInput();
            };

            const wordDiv = document.createElement('div');
            wordDiv.className = 'word-left';
            wordDiv.appendChild(document.createTextNode(word));
            if (isRemaining(word)) {
                if (!allAnswers.includes(word)) {
                    const tag = document.createElement('span');
                    tag.className = 'candidate-tag candidate-tag-backup';
                    tag.textContent = 'Backup Candidate';
                    wordDiv.appendChild(tag);
                    const addBtn = document.createElement('button');
                    addBtn.className = 'btn-sm-add';
                    addBtn.textContent = '+ Add as Answer';
                    addBtn.onclick = (e) => { e.stopPropagation(); addWordToValidAnswers(word); };
                    wordDiv.appendChild(addBtn);
                } else {
                    const tag = document.createElement('span');
                    tag.className = 'candidate-tag candidate-tag-normal';
                    tag.textContent = '(Possible Answer)';
                    wordDiv.appendChild(tag);
                }
            }
            appendFreqBadgeIfCommonMode(wordDiv, word);

            const scoreDiv = document.createElement('div');
            scoreDiv.className = 'score-box';
            const pending = document.createElement('div');
            pending.className = 'score-pending';
            pending.textContent = 'calculating...';
            scoreDiv.appendChild(pending);
            row.append(wordDiv, scoreDiv);
            return row;
        }

        function buildWordRow(item, stats, n, priorGuesses, isBest, obj = 0, altRms = null) {
            const row = document.createElement('div');
            row.className = isBest ? 'word-row optimal-row' : 'word-row';
            row.dataset.word = item.word;
            row.title = 'Click to put word into guess input';
            row.onclick = (e) => {
                if (e.target.tagName === 'BUTTON') return;
                input.value = item.word;
                tiles.forEach((tile, i) => {
                    tile.textContent = item.word[i];
                    tile.setAttribute('data-state', 0);
                    tile.style.backgroundColor = colors[0];
                });
                maybeFocusInput();
            };

            const wordDiv = document.createElement('div');
            wordDiv.className = 'word-left';
            wordDiv.appendChild(document.createTextNode(item.word));
            if (isBest) {
                const tag = document.createElement('span');
                tag.className = 'candidate-tag candidate-tag-optimal';
                tag.textContent = obj === 1 ? 'Optimal L2' : 'Optimal';
                wordDiv.appendChild(tag);
            }
            if (isRemaining(item.word)) {
                if (!allAnswers.includes(item.word)) {
                    const tag = document.createElement('span');
                    tag.className = 'candidate-tag candidate-tag-backup';
                    tag.textContent = 'Backup Candidate';
                    wordDiv.appendChild(tag);
                    const addBtn = document.createElement('button');
                    addBtn.className = 'btn-sm-add';
                    addBtn.textContent = '+ Add as Answer';
                    addBtn.onclick = (e) => { e.stopPropagation(); addWordToValidAnswers(item.word); };
                    wordDiv.appendChild(addBtn);
                } else {
                    const tag = document.createElement('span');
                    tag.className = 'candidate-tag candidate-tag-normal';
                    tag.textContent = '(Possible Answer)';
                    wordDiv.appendChild(tag);
                }
            }
            if (isBrowseMode()) appendFreqBadgeIfCommonMode(wordDiv, item.word);

            const scoreDiv = document.createElement('div');
            scoreDiv.className = 'score-box';
            const priorNote = priorGuesses === 0
                ? 'Cumulative guesses distribution:'
                : `Cumulative guesses (incl. ${priorGuesses} prior):`;
            const breakdownLines = stats.cumCounts.map(e => {
                const pct = (100 * e.count / n).toFixed(1);
                const nowHint = e.isImmediate ? ' (this guess)' : '';
                return `  ${e.turn}${nowHint}: ${e.count} (${pct}%)`;
            });
            const iqrText = stats.q25 === stats.q75 ? `${stats.q25}` : `${stats.q25}–${stats.q75}`;
            scoreDiv.title = [
                priorNote,
                ...breakdownLines,
                '--------------------------------',
                `mean ${stats.avg.toFixed(3)} · rms ${stats.rms.toFixed(3)} · std ±${stats.stdDev.toFixed(2)}`,
                `median ${fmtNum(stats.median)} · IQR ${iqrText} · max ${stats.max} (${stats.maxCount})`,
                `<=4: ${stats.under4Pct.toFixed(1)}% · >6: ${stats.lossCount}`,
                formatFreqTooltip(item.word)
            ].join('\n');

            const primary = document.createElement('div');
            primary.className = 'score-primary';
            if (obj === 1) {
                const rmsSpan = document.createElement('span');
                rmsSpan.className = 'score-rms';
                rmsSpan.textContent = `${stats.rms.toFixed(3)} rms`;
                const avgSpan = document.createElement('span');
                avgSpan.className = 'score-avg';
                avgSpan.textContent = `${stats.avg.toFixed(3)} avg`;
                primary.append(rmsSpan, document.createTextNode('·'), avgSpan);
            } else {
                const avgSpan = document.createElement('span');
                avgSpan.className = 'score-avg';
                avgSpan.textContent = `${stats.avg.toFixed(3)} avg`;
                primary.appendChild(avgSpan);
                if (altRms !== null) {
                    const rmsSpan = document.createElement('span');
                    rmsSpan.className = 'score-rms';
                    rmsSpan.textContent = `${altRms.toFixed(3)} rms`;
                    primary.append(document.createTextNode('·'), rmsSpan);
                }
            }
            if (stats.lossCount > 0) {
                const failSpan = document.createElement('span');
                failSpan.className = 'win-warn';
                failSpan.textContent = `· ${stats.lossCount} >6`;
                primary.appendChild(failSpan);
            }

            const tail = document.createElement('div');
            tail.className = 'score-tail';
            const le4Part = priorGuesses < 4 ? ` · ≤4 ${Math.round(stats.under4Pct)}%` : '';
            tail.appendChild(document.createTextNode(`med ${fmtNum(stats.median)} · max `));
            const worstSpan = document.createElement('span');
            if (stats.max > 6) worstSpan.className = 'worst-fail';
            worstSpan.textContent = `${stats.max}`;
            tail.appendChild(worstSpan);
            tail.appendChild(document.createTextNode(` · ±${stats.stdDev.toFixed(2)}${le4Part}`));

            const bar = document.createElement('div');
            bar.className = 'dist-bar';
            for (const entry of stats.cumCounts) {
                const seg = document.createElement('span');
                seg.style.width = (100 * entry.count / n) + '%';
                seg.style.background = CUM_COLORS[Math.min(entry.turn, CUM_COLORS.length - 1)];
                bar.appendChild(seg);
            }

            scoreDiv.append(primary, tail, bar);
            row.append(wordDiv, scoreDiv);
            return row;
        }

        function renderHistory() {
            undoBtn.disabled = guessHistory.length === 0;
            if (guessHistory.length === 0) {
                historyListDisplay.innerHTML = '<div class="history-empty">No guesses entered yet.</div>';
                return;
            }
            historyListDisplay.innerHTML = '';
            for (const turn of guessHistory) {
                const item = document.createElement('div');
                item.className = 'history-item';
                for (let i = 0; i < 5; i++) {
                    const tile = document.createElement('div');
                    tile.className = 'history-tile';
                    tile.style.backgroundColor = colors[turn.feedback[i]];
                    tile.textContent = turn.guess[i];
                    item.appendChild(tile);
                }
                historyListDisplay.appendChild(item);
            }
        }

        function renderResults() {
            destroyPool();
            posExactL1 = new Map();
            posExactL2 = new Map();
            posEntropySorted = null;
            posRankedSet = null;
            posNonSplit = { l1: null, l2: null };
            posAllCached = { l1: false, l2: false };
            posSortedAll = { l1: null, l2: null };
            globalFrontier = { l1: { k: 0, list: [] }, l2: { k: 0, list: [] } };
            currentPage = 1;
            updateDbStatsUI();
            renderHistory();

            if (isGameSolved) {
                turnPill.textContent = `Solved in ${guessHistory.length}`;
            } else {
                turnPill.textContent = `Guess ${guessHistory.length + 1}`;
            }

            if (isBackupMode) {
                countDisplay.textContent = `Possible answers left: ${remainingAnswers.length} (Backup Guesses)`;
                backupBanner.style.display = 'block';
                backupBanner.innerHTML = `<strong>Backup Mode Active:</strong> No standard valid answers match your clue patterns. Evaluating against <strong>${remainingAnswers.length}</strong> matching candidate(s) from the valid guesses list.`;
            } else {
                countDisplay.textContent = `Possible answers left: ${remainingAnswers.length}`;
                backupBanner.style.display = 'none';
            }

            if (solvedWord) {
                const isInDefault = defaultAnswerSet.has(solvedWord);
                const isAlreadyInAnswers = allAnswers.includes(solvedWord);
                solvedBanner.style.display = 'flex';
                if (isInDefault) {
                    solvedBanner.className = 'banner solved-banner';
                    solvedBanner.innerHTML = `<div class="banner-content"><div class="banner-title">Solved Word: <span class="highlight-word">${solvedWord}</span></div><div class="banner-subtitle">Included in the built-in default valid answers.</div></div>`;
                } else if (isAlreadyInAnswers) {
                    solvedBanner.className = 'banner solved-banner';
                    solvedBanner.innerHTML = `<div class="banner-content"><div class="banner-title">Solved Word: <span class="highlight-word">${solvedWord}</span></div><div class="banner-subtitle">Added to custom words — click "Add as Default" in Manage Database to bake into this HTML file.</div></div>`;
                } else {
                    solvedBanner.className = 'banner solved-banner not-in-answers';
                    solvedBanner.innerHTML = `<div class="banner-content"><div class="banner-title">Target Word Found: <span class="highlight-word">${solvedWord}</span></div><div class="banner-subtitle">Found via the backup guesses list and not yet in valid answers.</div></div><button class="btn-add-word-action" onclick="addWordToValidAnswers('${solvedWord}')">+ Add "${solvedWord}" to Valid Answers</button>`;
                }
            } else {
                solvedBanner.style.display = 'none';
            }

            wordListDisplay.innerHTML = '';
            if (isGameSolved) {
                updatePagerUI(0);
                filterPill.style.display = 'none';
                statusDisplay.textContent = `Puzzle solved in ${guessHistory.length} guess${guessHistory.length === 1 ? '' : 'es'}!`;
                wordListDisplay.innerHTML = `<div style="text-align:center; color:#8de685; padding:1.4rem; background:rgba(83,141,78,0.14); border:1px solid var(--green); border-radius:6px;">Solved <strong>${solvedWord}</strong> in <strong>${guessHistory.length}</strong>! Click <strong>Reset</strong> to start a new game.</div>`;
                return;
            }
            if (remainingAnswers.length === 0) {
                updatePagerUI(0);
                filterPill.style.display = 'none';
                statusDisplay.textContent = 'No matching words';
                wordListDisplay.innerHTML = '<div style="text-align:center; color:#ff6b6b; padding:1.4rem; background:#262628; border-radius:5px;">No words match these constraints in answers or guesses! (Check your tile colors or click Undo.)</div>';
                return;
            }

            // Hydrate per-position L1 & L2 cached metrics, pre-seeded opening results, and analytical n=1
            hydrateCurrentPosMetrics();

            refreshView(false);
        }

        function clearInput() {
            input.value = '';
            guessFilter = '';
            tiles.forEach(t => { t.textContent = ''; t.setAttribute('data-state', 0); t.style.backgroundColor = colors[0]; });
        }
        function resetGame() { guessHistory = []; solvedWord = null; isGameSolved = false; clearInput(); applyFilters(); maybeFocusInput(); }
        function undoLastGuess() { if (!guessHistory.length) return; guessHistory.pop(); clearInput(); applyFilters(); maybeFocusInput(); }
        function processUserInput() {
            const guess = input.value.trim().toUpperCase();
            if (guess.length !== 5 || !/^[A-Z]{5}$/.test(guess)) { showToast('Enter 5 letters A–Z (no * wildcards) to apply.', true); maybeFocusInput(); return; }
            const feedback = Array.from(tiles).map(t => parseInt(t.getAttribute('data-state'), 10));
            guessHistory.push({ guess, feedback });
            clearInput();
            applyFilters();
        }

        function filterWordList(words, codes, history) {
            let currentWords = words, currentCodes = codes;
            for (const turn of history) {
                const targetPattern = turn.feedback[0] + (turn.feedback[1] * 3) + (turn.feedback[2] * 9) + (turn.feedback[3] * 27) + (turn.feedback[4] * 81);
                const g0 = turn.guess.charCodeAt(0), g1 = turn.guess.charCodeAt(1), g2 = turn.guess.charCodeAt(2), g3 = turn.guess.charCodeAt(3), g4 = turn.guess.charCodeAt(4);
                const nextWords = [], nextCodes = [];
                for (let i = 0; i < currentCodes.length; i++) {
                    const t = currentCodes[i];
                    if (getPatternCode(g0, g1, g2, g3, g4, t[0], t[1], t[2], t[3], t[4]) === targetPattern) {
                        nextWords.push(currentWords[i]);
                        nextCodes.push(t);
                    }
                }
                currentWords = nextWords;
                currentCodes = nextCodes;
            }
            return { words: currentWords, codes: currentCodes };
        }

        function applyFilters() {
            if (guessHistory.length === 0) {
                isBackupMode = false;
                isGameSolved = false;
                remainingAnswers = [...allAnswers];
                remainingCodes = [...allAnswerCodes];
                solvedWord = null;
                renderResults();
                return;
            }
            const lastTurn = guessHistory[guessHistory.length - 1];
            const isAllGreen = lastTurn.feedback.every(f => f === 2);
            isGameSolved = isAllGreen;
            const primary = filterWordList(allAnswers, allAnswerCodes, guessHistory);
            if (primary.words.length > 0) {
                isBackupMode = false;
                remainingAnswers = primary.words;
                remainingCodes = primary.codes;
            } else {
                const backup = filterWordList(fullDictionary, fullDictCodes, guessHistory);
                if (backup.words.length > 0) {
                    isBackupMode = true;
                    remainingAnswers = backup.words;
                    remainingCodes = backup.codes;
                } else {
                    isBackupMode = false;
                    remainingAnswers = [];
                    remainingCodes = [];
                }
            }
            solvedWord = isAllGreen ? lastTurn.guess : (remainingAnswers.length === 1 ? remainingAnswers[0] : null);
            renderResults();
        }

        document.addEventListener('visibilitychange', () => {
            if (document.hidden && historyTimer) saveHistory();
        });
        window.addEventListener('pagehide', () => {
            if (historyTimer) saveHistory();
            if (window.location.protocol.startsWith('http')) {
                navigator.sendBeacon('/api/close');
            }
        });

        async function decodeDeflateB64(b64) {
            if (!b64 || typeof DecompressionStream !== 'function') return null;
            try {
                const bin = atob(b64);
                const compressed = new Uint8Array(bin.length);
                for (let i = 0; i < bin.length; i++) compressed[i] = bin.charCodeAt(i);
                const stream = new Blob([compressed]).stream().pipeThrough(new DecompressionStream('deflate'));
                const buf = await new Response(stream).arrayBuffer();
                return new Uint8Array(buf);
            } catch {
                return null;
            }
        }

        async function decodePreseededTreeBytes() {
            return decodeDeflateB64(PRESEEDED_TREE_B64);
        }

        async function bootstrap() {
            // Seed precomputed Turn-1 L1 & L2 immediately and render right away (zero blocking on iOS IndexedDB/streams)
            const seedOpeningCaches = () => {
                const defaultAnsHash = fnvHash(defaultAnswers.join(','));
                const defaultFullDict = Array.from(new Set([...defaultAnswers, ...extraGuesses])).sort(commonCmp);
                const defaultKey = fnvHash(defaultAnswers.join(',') + '|' + defaultFullDict.join(',') + '|' + TOP_K)
                    + ':' + defaultAnswers.length + ':' + defaultFullDict.length;
                if (isPreseededOpeningValidFor(PRESEEDED_OPENING, defaultAnswers, defaultAnsHash) && !resultCache[defaultKey]) {
                    resultCache[defaultKey] = {
                        top: PRESEEDED_OPENING.top,
                        total: PRESEEDED_OPENING.total,
                        secs: PRESEEDED_OPENING.elapsed_secs || 0,
                        threads: PRESEEDED_OPENING.threads || 1,
                        engine: 'Precomputed Exact L1 Tree',
                        saved: Date.now()
                    };
                }
                if (isPreseededOpeningValidFor(PRESEEDED_OPENING_L2, defaultAnswers, defaultAnsHash)) {
                    const defaultKeyL2 = `${defaultKey}:obj1:p0:k${TOP_K}`;
                    if (!resultCache[defaultKeyL2]) {
                        resultCache[defaultKeyL2] = {
                            top: PRESEEDED_OPENING_L2.top,
                            total: PRESEEDED_OPENING_L2.total,
                            secs: PRESEEDED_OPENING_L2.elapsed_secs || 0,
                            threads: PRESEEDED_OPENING_L2.threads || 1,
                            engine: 'Precomputed Exact L2 Tree',
                            saved: Date.now()
                        };
                    }
                }
                return defaultFullDict;
            };

            syncWordPools();
            const defaultFullDict = seedOpeningCaches();
            applyFilters();

            try {
                const storedHandle = await idbGet('html_file_handle_v1');
                if (storedHandle && typeof storedHandle.queryPermission === 'function') {
                    savedHtmlFileHandle = storedHandle;
                    updateHtmlTargetStatusUI();
                }

                // Merge baked Default List with any per-profile custom words (migrating legacy answers_v1 cleanly without clobbering new defaults)
                let profileCustom = await idbGet('custom_answers_v1');
                if (!Array.isArray(profileCustom)) {
                    try {
                        const fbCustom = JSON.parse(localStorage.getItem('wordle_custom_answers_fallback_v1') || 'null');
                        if (Array.isArray(fbCustom)) profileCustom = fbCustom;
                    } catch {}
                }
                if (!Array.isArray(profileCustom)) {
                    let legacyAll = await idbGet('answers_v1');
                    if (!Array.isArray(legacyAll)) {
                        try {
                            legacyAll = JSON.parse(localStorage.getItem('wordle_answers_fallback_v1') || 'null');
                        } catch {}
                    }
                    if (Array.isArray(legacyAll)) {
                        profileCustom = legacyAll.filter(w => typeof w === 'string' && /^[A-Z]{5}$/.test(w) && !defaultAnswerSet.has(w));
                    }
                }

                let answersChanged = false;
                if (Array.isArray(profileCustom)) {
                    const validCustom = profileCustom.filter(w => typeof w === 'string' && /^[A-Z]{5}$/.test(w) && !defaultAnswerSet.has(w));
                    const merged = Array.from(new Set([...defaultAnswers, ...validCustom])).sort(alphaCmp);
                    if (merged.length !== allAnswers.length || merged.some((w, i) => w !== allAnswers[i])) {
                        allAnswers = merged;
                        answersChanged = true;
                    }
                }
                if (answersChanged) {
                    destroyPool();
                    syncWordPools();
                }

                const savedResultCache = await idbGet('result_cache_v3');
                if (savedResultCache && typeof savedResultCache === 'object') {
                    resultCache = { ...resultCache, ...savedResultCache };
                    seedOpeningCaches();
                }

                const savedSubsets = await idbGet('subset_results_v1');
                if (savedSubsets instanceof Map) subsetResultStore = savedSubsets;

                const savedHistory = await idbGet('turn_history_v1');
                if (savedHistory?.dictionary === turnHistory.dictionary && savedHistory.orderHash === turnHistory.orderHash
                    && savedHistory.maps?.[0] instanceof Map && savedHistory.maps[1] instanceof Map) {
                    turnHistory = savedHistory;
                }

                const savedPosMetrics = await idbGet('pos_metrics_v3');
                if (savedPosMetrics && typeof savedPosMetrics === 'object') posMetricsStore = savedPosMetrics;

                if (PRESEEDED_TURN1_L1_B64 || PRESEEDED_TURN1_L2_B64) {
                    const [l1Raw, l2Raw] = await Promise.all([
                        decodeDeflateB64(PRESEEDED_TURN1_L1_B64),
                        decodeDeflateB64(PRESEEDED_TURN1_L2_B64)
                    ]);
                    const meta = PRESEEDED_TURN1_META && typeof PRESEEDED_TURN1_META === 'object'
                        ? PRESEEDED_TURN1_META
                        : { baseN: defaultAnswers.length, added: [], removed: [] };
                    const addedSet = new Set(Array.isArray(meta.added) ? meta.added : []);
                    const removedArr = Array.isArray(meta.removed) ? meta.removed : [];
                    const baseAnswers = Array.from(new Set([
                        ...defaultAnswers.filter(w => !addedSet.has(w)),
                        ...removedArr
                    ])).sort(alphaCmp);
                    const baseFullDict = Array.from(new Set([...baseAnswers, ...extraGuesses])).sort(commonCmp);
                    const validTurn1Buf = (buf) => {
                        if (!buf || buf.byteLength !== baseFullDict.length * 24) return null;
                        const dv = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
                        let sum0 = 0;
                        for (let d = 1; d <= 8; d++) sum0 += dv.getUint16(8 + (d - 1) * 2, true);
                        return sum0 === baseAnswers.length ? buf : null;
                    };
                    const l1Bytes = validTurn1Buf(l1Raw);
                    const l2Bytes = validTurn1Buf(l2Raw);
                    if (l1Bytes || l2Bytes) {
                        preseededTurn1 = {
                            baseAnswers,
                            baseAnswerSet: new Set(baseAnswers),
                            ansHash: fnvHash(baseAnswers.join(',')),
                            dictHash: fnvHash(baseFullDict.join(',')),
                            l1Bytes,
                            l2Bytes
                        };
                    }
                }

                const dh = currentDictHash();
                const savedTreeV2 = await idbGet('tree_cache_v2');
                if (savedTreeV2 && savedTreeV2.dictHash === dh && savedTreeV2.bytes && savedTreeV2.bytes.byteLength >= 24) {
                    hydrateTreeCacheFromPacked(savedTreeV2, dh);
                } else {
                    const preTreeHash = PRESEEDED_TREE_DICT_HASH || fnvHash(extraGuesses.join(','));
                    const preBytes = preTreeHash === dh ? await decodePreseededTreeBytes() : null;
                    if (preBytes && preBytes.byteLength >= 24) {
                        const defaultAnsHash = fnvHash(defaultAnswers.join(','));
                        const seeds = isPreseededOpeningValidFor(PRESEEDED_OPENING, defaultAnswers, defaultAnsHash)
                            ? PRESEEDED_OPENING.top.map(c => c.word)
                            : [];
                        hydrateTreeCacheFromPacked({ dictHash: dh, seedWords: seeds, bytes: preBytes }, dh);
                        const legacyTree = await idbGet('tree_cache_v1');
                        if (legacyTree && legacyTree.dictHash === dh && legacyTree.bytes && legacyTree.bytes.byteLength >= 24) {
                            const legacyBytes = legacyTree.bytes instanceof Uint8Array ? legacyTree.bytes : new Uint8Array(legacyTree.bytes);
                            mergeDeltaBytesIntoTreeCache([legacyBytes]);
                        } else {
                            idbSet('tree_cache_v2', {
                                dictHash: treeCache.dictHash,
                                seedWords: treeCache.seedWords,
                                bytes: treeCache.packedBytes
                            });
                        }
                    } else {
                        hydrateTreeCacheFromPacked(null, dh);
                    }
                }
                const wasBootPending = bootstrapPending;
                bootstrapPending = false;
                if (wasBootPending || answersChanged || Object.keys(posMetricsStore).length > 0 || preseededTurn1.l1Bytes || preseededTurn1.l2Bytes) {
                    applyFilters();
                }
            } catch {
                if (bootstrapPending) {
                    bootstrapPending = false;
                    applyFilters();
                }
            }
        }

        if (document.readyState === 'loading') {
            window.addEventListener('DOMContentLoaded', bootstrap);
        } else {
            bootstrap();
        }
    </script>
</body>
</html>
"""


class WordleServerHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def do_GET(self):
        if self.path == "/" or self.path == "":
            self.path = "/wordle%20solver.html"
        return super().do_GET()

    def do_POST(self):
        if self.path == "/api/close":
            self.send_response(200)
            self.end_headers()
            def shutdown_if_idle():
                import time
                time.sleep(2)
                os._exit(0)
            import threading
            threading.Thread(target=shutdown_if_idle, daemon=True).start()
            return

        if self.path == "/api/save-defaults":
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length)
            try:
                data = json.loads(body.decode("utf-8"))
                incoming = data.get("words", [])
                if not isinstance(incoming, list):
                    raise ValueError("'words' must be a list")
                valid = set(
                    str(w).strip().upper()
                    for w in incoming
                    if isinstance(w, str) and len(w.strip()) == 5 and w.strip().isalpha()
                )
                if not valid:
                    raise ValueError("No valid 5-letter words provided")
                existing = set()
                if os.path.exists(ANSWERS_FILE):
                    with open(ANSWERS_FILE, "r", encoding="utf-8") as f:
                        existing = set(w for w in f.read().upper().split() if len(w) == 5 and w.isalpha())
                merged = sorted(existing | valid)
                if set(merged) != existing or not os.path.exists(OUTPUT_HTML):
                    with open(ANSWERS_FILE, "w", encoding="utf-8", newline="\n") as f:
                        f.write("\n".join(merged) + "\n")
                    build_html()
                response = json.dumps({"success": True, "total": len(merged)}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(response)
                return
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
                return

        if self.path == "/api/add-answer":
            content_length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(content_length)
            try:
                data = json.loads(body.decode("utf-8"))
                word = data.get("word", "").strip().upper()
                if len(word) == 5 and word.isalpha():
                    words = set()
                    if os.path.exists(ANSWERS_FILE):
                        with open(ANSWERS_FILE, "r", encoding="utf-8") as f:
                            words = set(f.read().upper().split())
                    if word not in words:
                        words.add(word)
                        sorted_words = sorted(words)
                        with open(ANSWERS_FILE, "w", encoding="utf-8", newline="\n") as f:
                            f.write("\n".join(sorted_words) + "\n")
                        build_html()
                    response = json.dumps({"success": True, "word": word, "total": len(words)}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(response)
                    return
            except Exception as e:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(json.dumps({"error": str(e)}).encode("utf-8"))
                return

        self.send_response(404)
        self.end_headers()

    def end_headers(self):
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        super().end_headers()


def build_html():
    answers_str, guesses_str, freqs_b64 = read_word_lists()
    answers_count = len(answers_str.split()) if answers_str else 0
    def embed(path, missing_note):
        if not os.path.exists(path):
            print(missing_note)
            return ""
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode("ascii")
    wasm_b64 = embed(WASM_FILE, "Note: plain wasm-solver not built.")
    shared_wasm_b64 = embed(SHARED_WASM_FILE, "Note: shared-memory wasm-solver not built.")

    preseeded_tree_b64 = ""
    raw_tree_chunks = []
    for tree_path in (PRESEEDED_TREE_FILE, PRESEEDED_TREE_L2_FILE):
        if os.path.exists(tree_path):
            with open(tree_path, "rb") as f:
                raw_tree_chunks.append(f.read())
    if raw_tree_chunks:
        compressed = zlib.compress(b"".join(raw_tree_chunks), 9)
        preseeded_tree_b64 = base64.b64encode(compressed).decode("ascii")

    def read_valid_opening_json(path, expected_n):
        if not os.path.exists(path):
            return "null"
        try:
            raw = open(path, "r", encoding="utf-8").read().strip()
            if not raw:
                return "null"
            parsed = json.loads(raw)
            if isinstance(parsed, dict) and parsed.get("n") == expected_n:
                return raw
        except Exception:
            pass
        return "null"

    preseeded_opening_js = read_valid_opening_json(PRESEEDED_OPENING_FILE, answers_count)
    preseeded_opening_l2_js = read_valid_opening_json(PRESEEDED_OPENING_L2_FILE, answers_count)

    def embed_deflated(path):
        if not os.path.exists(path):
            return ""
        with open(path, "rb") as f:
            return base64.b64encode(zlib.compress(f.read(), 9)).decode("ascii")

    preseeded_turn1_l1_b64 = embed_deflated(PRESEEDED_TURN1_L1_FILE)
    preseeded_turn1_l2_b64 = embed_deflated(PRESEEDED_TURN1_L2_FILE)

    preseeded_turn1_meta_js = "null"
    turn1_check_file = PRESEEDED_TURN1_L1_FILE if os.path.exists(PRESEEDED_TURN1_L1_FILE) else PRESEEDED_TURN1_L2_FILE
    if os.path.exists(turn1_check_file):
        try:
            with open(turn1_check_file, "rb") as f:
                rec0 = f.read(24)
            if len(rec0) == 24:
                import struct
                h8 = struct.unpack("<8H", rec0[8:24])
                bin_base_n = sum(h8)
                if bin_base_n == answers_count:
                    preseeded_turn1_meta_js = json.dumps({"baseN": answers_count, "added": [], "removed": []})
                elif os.path.exists(OUTPUT_HTML):
                    with open(OUTPUT_HTML, "r", encoding="utf-8") as hf:
                        prev_html = hf.read()
                    ms, me = "/*__TURN1_META_START__*/", "/*__TURN1_META_END__*/"
                    mi = prev_html.find(ms)
                    mj = prev_html.find(me, mi + len(ms)) if mi >= 0 else -1
                    if mi >= 0 and mj >= 0:
                        prev_meta = json.loads(prev_html[mi + len(ms):mj].strip())
                        if isinstance(prev_meta, dict) and prev_meta.get("baseN") == bin_base_n:
                            preseeded_turn1_meta_js = json.dumps(prev_meta)
        except Exception:
            pass

    body_open = "<body>"
    shell_open = '    <script type="text/plain" id="clean-body-shell">'
    b_start = html_template.index(body_open) + len(body_open)
    b_end = html_template.index(shell_open, b_start)
    clean_body_shell = html_template[b_start:b_end]

    final_html = (html_template
                  .replace("__CLEAN_BODY_SHELL_PLACEHOLDER__", clean_body_shell)
                  .replace("__ANSWERS_PLACEHOLDER__", answers_str)
                  .replace("__GUESSES_PLACEHOLDER__", guesses_str)
                  .replace("__FREQS_PLACEHOLDER__", freqs_b64)
                  .replace("__WASM_PLACEHOLDER__", wasm_b64)
                  .replace("__SHARED_WASM_PLACEHOLDER__", shared_wasm_b64)
                  .replace("__PRESEEDED_TREE_PLACEHOLDER__", preseeded_tree_b64)
                  .replace("__PRESEEDED_TREE_HASH_PLACEHOLDER__", "")
                  .replace("__PRESEEDED_OPENING_PLACEHOLDER__", preseeded_opening_js)
                  .replace("__PRESEEDED_OPENING_L2_PLACEHOLDER__", preseeded_opening_l2_js)
                  .replace("__PRESEEDED_TURN1_L1_PLACEHOLDER__", preseeded_turn1_l1_b64)
                  .replace("__PRESEEDED_TURN1_L2_PLACEHOLDER__", preseeded_turn1_l2_b64)
                  .replace("__PRESEEDED_TURN1_META_PLACEHOLDER__", preseeded_turn1_meta_js))

    with open(OUTPUT_HTML, "w", encoding="utf-8", newline="\n") as f:
        f.write(final_html)

    print(f"Success! Generated '{os.path.basename(OUTPUT_HTML)}' ({os.path.getsize(OUTPUT_HTML):,} bytes).")


if __name__ == "__main__":
    sync_answers_from_existing_html()
    build_html()
    if "--serve" in sys.argv or "-s" in sys.argv:
        port = 8000
        print(f"Starting server at http://localhost:{port}/ ...")
        try:
            webbrowser.open(f"http://localhost:{port}/")
        except Exception:
            pass
        server = HTTPServer(("127.0.0.1", port), WordleServerHandler)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.server_close()
