#!/usr/bin/env python3
"""
PDF Keyword Search - Desktop GUI App
Run: python pdf_search_app.py
Then open browser at http://localhost:7777
"""

import json
import os
import re
import threading
from datetime import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse
import webbrowser

try:
    import fitz
except ImportError:
    print("[ERROR] Please install PyMuPDF:  pip install pymupdf")
    raise

# ── Search logic ──────────────────────────────────────────────────────────────

progress_state = {"pct": 0, "status": "idle", "results": [], "error": ""}


def search_pdf_threaded(pdf_path, keywords, window, start_page, end_page,
                        case_sensitive, require_all):
    global progress_state
    progress_state = {"pct": 0, "status": "running", "results": [], "error": ""}

    try:
        doc = fitz.open(pdf_path)
        total = len(doc)
        end_page = min(end_page, total) if end_page else total
        flags = 0 if case_sensitive else re.IGNORECASE
        patterns = [re.compile(re.escape(kw), flags) for kw in keywords]

        texts = {}
        for i in range(start_page - 1, end_page):
            texts[i + 1] = doc[i].get_text()
            pct = int((i - start_page + 1) / (end_page - start_page + 1) * 40)
            progress_state["pct"] = pct
        doc.close()

        results, seen = [], set()
        total_w = max(end_page - start_page - window + 2, 1)

        for idx, ps in enumerate(range(start_page, end_page - window + 2)):
            pe = ps + window - 1
            combined = "\n".join(texts[p] for p in range(ps, pe + 1))
            found_flags = [bool(pat.search(combined)) for pat in patterns]
            hit = all(found_flags) if require_all else any(found_flags)

            if hit and (ps, pe) not in seen:
                seen.add((ps, pe))
                per_page = {}
                for p in range(ps, pe + 1):
                    kws_here = [kw for kw, pat in zip(keywords, patterns)
                                if pat.search(texts[p])]
                    if kws_here:
                        per_page[str(p)] = kws_here
                results.append({
                    "window_start": ps,
                    "window_end": pe,
                    "keyword_locations": per_page,
                    "keywords_found": [kw for kw, f in zip(keywords, found_flags) if f],
                })

            progress_state["pct"] = 40 + int(idx / total_w * 60)

        progress_state["results"] = results
        progress_state["status"] = "done"
        progress_state["pct"] = 100
        progress_state["total_pages"] = total

    except Exception as e:
        progress_state["status"] = "error"
        progress_state["error"] = str(e)


def save_results_to_disk(results, keywords, pdf_path, window, output_dir):
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = Path(pdf_path).stem
    slug = "_".join(keywords)[:30].replace(" ", "-")
    jp = Path(output_dir) / f"{base}__{slug}__{ts}.json"
    tp = Path(output_dir) / f"{base}__{slug}__{ts}.txt"

    with open(jp, "w", encoding="utf-8") as f:
        json.dump({"pdf": pdf_path, "keywords": keywords, "window_size": window,
                   "timestamp": ts, "total_matches": len(results),
                   "matches": results}, f, indent=2, ensure_ascii=False)

    with open(tp, "w", encoding="utf-8") as f:
        f.write("=" * 60 + "\nPDF キーワード検索レポート\n" + "=" * 60 + "\n")
        f.write(f"PDF       : {pdf_path}\n")
        f.write(f"Keywords  : {', '.join(keywords)}\n")
        f.write(f"Window    : {window} page(s)\n")
        f.write(f"Timestamp : {ts}\n")
        f.write(f"Matches   : {len(results)}\n" + "=" * 60 + "\n\n")
        for i, m in enumerate(results, 1):
            f.write(f"Match #{i}  —  Pages {m['window_start']}–{m['window_end']}\n")
            for page, kws in m["keyword_locations"].items():
                f.write(f"  Page {page:>6}: {', '.join(kws)}\n")
            f.write("\n")

    return str(jp), str(tp)


# ── HTML UI ───────────────────────────────────────────────────────────────────

HTML = """<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>PDF キーワード検索</title>
<style>
  @import url('https://fonts.googleapis.com/css2?family=Noto+Sans+JP:wght@300;400;500;700&family=Space+Mono:wght@400;700&display=swap');

  :root {
    --bg: #0f0f13;
    --surface: #16161e;
    --surface2: #1e1e2a;
    --border: #2a2a3a;
    --accent: #7c6af7;
    --accent2: #f76a8a;
    --accent3: #6af7c8;
    --text: #e8e8f0;
    --text-dim: #7a7a9a;
    --success: #6af7c8;
    --warning: #f7c86a;
  }

  * { box-sizing: border-box; margin: 0; padding: 0; }

  body {
    font-family: 'Noto Sans JP', sans-serif;
    background: var(--bg);
    color: var(--text);
    min-height: 100vh;
    display: flex;
    flex-direction: column;
    align-items: center;
    padding: 40px 20px;
  }

  .header {
    text-align: center;
    margin-bottom: 40px;
  }

  .header h1 {
    font-family: 'Space Mono', monospace;
    font-size: 2rem;
    font-weight: 700;
    letter-spacing: -1px;
    background: linear-gradient(135deg, var(--accent), var(--accent2));
    -webkit-background-clip: text;
    -webkit-text-fill-color: transparent;
    background-clip: text;
  }

  .header p {
    color: var(--text-dim);
    font-size: 0.9rem;
    margin-top: 8px;
    font-weight: 300;
  }

  .app {
    width: 100%;
    max-width: 820px;
    display: flex;
    flex-direction: column;
    gap: 20px;
  }

  .card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 28px;
  }

  .card-title {
    font-family: 'Space Mono', monospace;
    font-size: 0.75rem;
    color: var(--accent);
    text-transform: uppercase;
    letter-spacing: 3px;
    margin-bottom: 20px;
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .card-title::before {
    content: '';
    width: 4px;
    height: 14px;
    background: var(--accent);
    border-radius: 2px;
    display: inline-block;
  }

  /* File drop zone */
  .drop-zone {
    border: 2px dashed var(--border);
    border-radius: 12px;
    padding: 40px;
    text-align: center;
    cursor: pointer;
    transition: all 0.2s;
    position: relative;
  }

  .drop-zone:hover, .drop-zone.drag-over {
    border-color: var(--accent);
    background: rgba(124, 106, 247, 0.05);
  }

  .drop-zone input[type="file"] {
    position: absolute;
    inset: 0;
    opacity: 0;
    cursor: pointer;
    width: 100%;
    height: 100%;
  }

  .drop-zone .icon {
    font-size: 2.5rem;
    margin-bottom: 12px;
  }

  .drop-zone .label {
    font-size: 1rem;
    color: var(--text-dim);
  }

  .drop-zone .label span {
    color: var(--accent);
    font-weight: 500;
  }

  .file-chosen {
    margin-top: 12px;
    font-family: 'Space Mono', monospace;
    font-size: 0.8rem;
    color: var(--accent3);
    word-break: break-all;
  }

  /* Keywords */
  .keyword-row {
    display: flex;
    gap: 10px;
    margin-bottom: 10px;
  }

  .keyword-input {
    flex: 1;
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 14px;
    color: var(--text);
    font-family: 'Noto Sans JP', sans-serif;
    font-size: 1rem;
    transition: border-color 0.2s;
    outline: none;
  }

  .keyword-input:focus {
    border-color: var(--accent);
  }

  .keyword-input::placeholder {
    color: var(--text-dim);
  }

  .btn-remove {
    background: none;
    border: 1px solid var(--border);
    border-radius: 8px;
    color: var(--accent2);
    width: 40px;
    cursor: pointer;
    font-size: 1.2rem;
    transition: all 0.2s;
  }

  .btn-remove:hover {
    background: rgba(247, 106, 138, 0.1);
    border-color: var(--accent2);
  }

  .btn-add {
    background: none;
    border: 1px dashed var(--border);
    border-radius: 8px;
    color: var(--text-dim);
    padding: 10px;
    cursor: pointer;
    font-size: 0.9rem;
    width: 100%;
    transition: all 0.2s;
    font-family: 'Noto Sans JP', sans-serif;
  }

  .btn-add:hover {
    border-color: var(--accent);
    color: var(--accent);
  }

  /* Settings grid */
  .settings-grid {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 16px;
  }

  .field {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .field label {
    font-size: 0.8rem;
    color: var(--text-dim);
    font-weight: 500;
  }

  .field input[type="number"] {
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 10px 14px;
    color: var(--text);
    font-family: 'Space Mono', monospace;
    font-size: 1rem;
    outline: none;
    transition: border-color 0.2s;
  }

  .field input[type="number"]:focus {
    border-color: var(--accent);
  }

  .toggle-row {
    display: flex;
    gap: 12px;
    flex-wrap: wrap;
    margin-top: 4px;
  }

  .toggle-btn {
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 8px;
    color: var(--text-dim);
    padding: 8px 16px;
    cursor: pointer;
    font-size: 0.85rem;
    font-family: 'Noto Sans JP', sans-serif;
    transition: all 0.2s;
  }

  .toggle-btn.active {
    background: rgba(124, 106, 247, 0.15);
    border-color: var(--accent);
    color: var(--accent);
  }

  /* Search button */
  .btn-search {
    background: linear-gradient(135deg, var(--accent), var(--accent2));
    border: none;
    border-radius: 12px;
    color: white;
    padding: 16px;
    font-size: 1.1rem;
    font-weight: 700;
    cursor: pointer;
    width: 100%;
    font-family: 'Noto Sans JP', sans-serif;
    letter-spacing: 1px;
    transition: opacity 0.2s, transform 0.1s;
  }

  .btn-search:hover { opacity: 0.9; }
  .btn-search:active { transform: scale(0.99); }
  .btn-search:disabled { opacity: 0.4; cursor: not-allowed; }

  /* Progress */
  .progress-wrap {
    display: none;
  }

  .progress-wrap.visible {
    display: block;
  }

  .progress-bar-bg {
    background: var(--surface2);
    border-radius: 99px;
    height: 6px;
    overflow: hidden;
    margin-bottom: 10px;
  }

  .progress-bar-fill {
    height: 100%;
    background: linear-gradient(90deg, var(--accent), var(--accent2));
    border-radius: 99px;
    transition: width 0.3s ease;
    width: 0%;
  }

  .progress-label {
    font-family: 'Space Mono', monospace;
    font-size: 0.8rem;
    color: var(--text-dim);
    text-align: center;
  }

  /* Results */
  .results-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 16px;
  }

  .results-count {
    font-family: 'Space Mono', monospace;
    font-size: 0.85rem;
    color: var(--accent3);
  }

  .btn-save {
    background: rgba(106, 247, 200, 0.1);
    border: 1px solid var(--accent3);
    border-radius: 8px;
    color: var(--accent3);
    padding: 8px 16px;
    cursor: pointer;
    font-size: 0.85rem;
    font-family: 'Noto Sans JP', sans-serif;
    transition: all 0.2s;
  }

  .btn-save:hover {
    background: rgba(106, 247, 200, 0.2);
  }

  .result-item {
    background: var(--surface2);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 16px;
    margin-bottom: 10px;
    animation: fadeIn 0.3s ease;
  }

  @keyframes fadeIn {
    from { opacity: 0; transform: translateY(6px); }
    to   { opacity: 1; transform: translateY(0); }
  }

  .result-pages {
    font-family: 'Space Mono', monospace;
    font-size: 1rem;
    color: var(--accent);
    margin-bottom: 10px;
    display: flex;
    align-items: center;
    gap: 8px;
  }

  .result-pages .badge {
    background: rgba(124, 106, 247, 0.15);
    padding: 2px 10px;
    border-radius: 99px;
    font-size: 0.75rem;
  }

  .result-rows {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .result-row {
    display: flex;
    gap: 12px;
    font-size: 0.88rem;
  }

  .result-page-num {
    color: var(--text-dim);
    font-family: 'Space Mono', monospace;
    min-width: 70px;
  }

  .kw-tag {
    background: rgba(247, 106, 138, 0.12);
    border: 1px solid rgba(247, 106, 138, 0.3);
    color: var(--accent2);
    padding: 1px 8px;
    border-radius: 99px;
    font-size: 0.8rem;
    margin-right: 4px;
  }

  .empty-state {
    text-align: center;
    padding: 40px;
    color: var(--text-dim);
    font-size: 0.9rem;
  }

  .save-msg {
    margin-top: 12px;
    font-family: 'Space Mono', monospace;
    font-size: 0.78rem;
    color: var(--accent3);
    background: rgba(106, 247, 200, 0.08);
    border-radius: 8px;
    padding: 10px 14px;
    display: none;
  }

  .error-msg {
    color: var(--accent2);
    font-size: 0.9rem;
    text-align: center;
    padding: 16px;
  }

  .divider {
    height: 1px;
    background: var(--border);
    margin: 16px 0;
  }

  input[type=number]::-webkit-inner-spin-button { opacity: 1; }

  @media (max-width: 560px) {
    .settings-grid { grid-template-columns: 1fr; }
    .header h1 { font-size: 1.4rem; }
  }
</style>
</head>
<body>

<div class="header">
  <h1>PDF KEYWORD SEARCH</h1>
  <p>複数キーワードを連続ページにまたがって検索 · Japanese supported · 日本語対応</p>
</div>

<div class="app">

  <!-- PDF File -->
  <div class="card">
    <div class="card-title">01 · PDFファイル選択</div>
    <div class="drop-zone" id="dropZone">
      <input type="file" id="fileInput" accept=".pdf">
      <div class="icon">📄</div>
      <div class="label">クリックしてPDFを選択 · <span>or ドラッグ&ドロップ</span></div>
    </div>
    <div class="file-chosen" id="fileChosen"></div>
  </div>

  <!-- Keywords -->
  <div class="card">
    <div class="card-title">02 · キーワード設定</div>
    <div id="keywordList"></div>
    <button class="btn-add" onclick="addKeyword()">＋ キーワードを追加</button>

    <div class="divider"></div>

    <div class="field" style="margin-bottom:0">
      <label>マッチ条件</label>
      <div class="toggle-row">
        <button class="toggle-btn active" id="modeAll" onclick="setMode('all')">AND — すべて含む</button>
        <button class="toggle-btn" id="modeAny" onclick="setMode('any')">OR — いずれかを含む</button>
      </div>
    </div>
  </div>

  <!-- Settings -->
  <div class="card">
    <div class="card-title">03 · 検索設定</div>
    <div class="settings-grid">
      <div class="field">
        <label>ページウィンドウ幅（連続ページ数）</label>
        <input type="number" id="window" value="3" min="1" max="50">
      </div>
      <div class="field">
        <label>開始ページ（省略可）</label>
        <input type="number" id="startPage" value="1" min="1">
      </div>
      <div class="field">
        <label>終了ページ（省略＝最終ページ）</label>
        <input type="number" id="endPage" placeholder="最終ページ" min="1">
      </div>
      <div class="field">
        <label>大文字小文字を区別</label>
        <div class="toggle-row">
          <button class="toggle-btn" id="caseBtn" onclick="toggleCase()">区別しない</button>
        </div>
      </div>
    </div>
  </div>

  <!-- Search Button + Progress -->
  <button class="btn-search" id="searchBtn" onclick="runSearch()">🔍 検索開始</button>

  <div class="progress-wrap" id="progressWrap">
    <div class="progress-bar-bg">
      <div class="progress-bar-fill" id="progressFill"></div>
    </div>
    <div class="progress-label" id="progressLabel">処理中...</div>
  </div>

  <!-- Results -->
  <div class="card" id="resultsCard" style="display:none">
    <div class="results-header">
      <div class="card-title" style="margin-bottom:0">04 · 検索結果</div>
      <div style="display:flex;align-items:center;gap:12px">
        <div class="results-count" id="resultsCount"></div>
        <button class="btn-save" onclick="saveResults()">💾 保存</button>
      </div>
    </div>
    <div id="resultsList"></div>
    <div class="save-msg" id="saveMsg"></div>
  </div>

</div>

<script>
  let pdfPath = '';
  let searchResults = [];
  let matchMode = 'all';
  let caseSensitive = false;
  let pollTimer = null;

  // Init with 2 keyword fields
  window.onload = () => { addKeyword(''); addKeyword(''); };

  function addKeyword(val = '') {
    const list = document.getElementById('keywordList');
    const row = document.createElement('div');
    row.className = 'keyword-row';
    row.innerHTML = `
      <input class="keyword-input" type="text" placeholder="キーワードを入力 (例: 輸入, reagent)" value="${val}">
      <button class="btn-remove" onclick="this.parentElement.remove()">×</button>
    `;
    list.appendChild(row);
    row.querySelector('input').focus();
  }

  function getKeywords() {
    return [...document.querySelectorAll('.keyword-input')]
      .map(i => i.value.trim()).filter(Boolean);
  }

  function setMode(mode) {
    matchMode = mode;
    document.getElementById('modeAll').classList.toggle('active', mode === 'all');
    document.getElementById('modeAny').classList.toggle('active', mode === 'any');
  }

  function toggleCase() {
    caseSensitive = !caseSensitive;
    const btn = document.getElementById('caseBtn');
    btn.textContent = caseSensitive ? '区別する' : '区別しない';
    btn.classList.toggle('active', caseSensitive);
  }

  // File selection
  document.getElementById('fileInput').addEventListener('change', function() {
    if (this.files[0]) {
      pdfPath = this.files[0].path || this.files[0].name;
      document.getElementById('fileChosen').textContent = '✓ ' + (this.files[0].path || this.files[0].name);
    }
  });

  const dropZone = document.getElementById('dropZone');
  dropZone.addEventListener('dragover', e => { e.preventDefault(); dropZone.classList.add('drag-over'); });
  dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
  dropZone.addEventListener('drop', e => {
    e.preventDefault();
    dropZone.classList.remove('drag-over');
    const file = e.dataTransfer.files[0];
    if (file && file.name.endsWith('.pdf')) {
      pdfPath = file.path || file.name;
      document.getElementById('fileChosen').textContent = '✓ ' + pdfPath;
    }
  });

  async function runSearch() {
    const keywords = getKeywords();
    if (!pdfPath) { alert('PDFファイルを選択してください'); return; }
    if (keywords.length === 0) { alert('キーワードを1つ以上入力してください'); return; }

    const window_size = parseInt(document.getElementById('window').value) || 3;
    const start = parseInt(document.getElementById('startPage').value) || 1;
    const end = parseInt(document.getElementById('endPage').value) || 0;

    document.getElementById('searchBtn').disabled = true;
    document.getElementById('progressWrap').classList.add('visible');
    document.getElementById('resultsCard').style.display = 'none';
    setProgress(0, '検索準備中...');

    try {
      await fetch('/search', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          pdf_path: pdfPath,
          keywords,
          window: window_size,
          start_page: start,
          end_page: end || null,
          case_sensitive: caseSensitive,
          require_all: matchMode === 'all'
        })
      });
      pollProgress();
    } catch(e) {
      showError('サーバーエラー: ' + e.message);
    }
  }

  function pollProgress() {
    pollTimer = setInterval(async () => {
      const res = await fetch('/progress');
      const data = await res.json();
      setProgress(data.pct, data.pct < 40 ? 'テキスト抽出中...' : 'キーワード照合中...');

      if (data.status === 'done') {
        clearInterval(pollTimer);
        setProgress(100, '完了!');
        searchResults = data.results;
        renderResults(data.results);
        document.getElementById('searchBtn').disabled = false;
      } else if (data.status === 'error') {
        clearInterval(pollTimer);
        showError('エラー: ' + data.error);
        document.getElementById('searchBtn').disabled = false;
      }
    }, 400);
  }

  function setProgress(pct, label) {
    document.getElementById('progressFill').style.width = pct + '%';
    document.getElementById('progressLabel').textContent = label + ' (' + pct + '%)';
  }

  function renderResults(results) {
    document.getElementById('resultsCard').style.display = 'block';
    document.getElementById('resultsCount').textContent = results.length + ' 件 hit';
    const list = document.getElementById('resultsList');
    list.innerHTML = '';

    if (results.length === 0) {
      list.innerHTML = '<div class="empty-state">一致するページが見つかりませんでした</div>';
      return;
    }

    results.forEach((m, i) => {
      const item = document.createElement('div');
      item.className = 'result-item';
      item.style.animationDelay = (i * 0.04) + 's';

      let rows = '';
      for (const [pg, kws] of Object.entries(m.keyword_locations)) {
        const tags = kws.map(k => `<span class="kw-tag">${k}</span>`).join('');
        rows += `<div class="result-row"><span class="result-page-num">Page ${pg}</span><span>${tags}</span></div>`;
      }

      item.innerHTML = `
        <div class="result-pages">
          Pages ${m.window_start} – ${m.window_end}
          <span class="badge">${m.window_end - m.window_start + 1}ページ幅</span>
        </div>
        <div class="result-rows">${rows}</div>
      `;
      list.appendChild(item);
    });
  }

  async function saveResults() {
    if (!searchResults.length) return;
    const keywords = getKeywords();
    const res = await fetch('/save', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        results: searchResults,
        keywords,
        pdf_path: pdfPath,
        window: parseInt(document.getElementById('window').value) || 3
      })
    });
    const data = await res.json();
    const msg = document.getElementById('saveMsg');
    msg.style.display = 'block';
    msg.textContent = '保存完了 → ' + data.txt_path;
  }

  function showError(msg) {
    document.getElementById('progressLabel').innerHTML = '<span style="color:var(--accent2)">' + msg + '</span>';
    document.getElementById('searchBtn').disabled = false;
  }
</script>
</body>
</html>
"""

# ── HTTP Server ───────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # suppress request logs

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(HTML.encode("utf-8"))
        elif self.path == "/progress":
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(progress_state).encode())
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        body = json.loads(self.rfile.read(length))

        if self.path == "/search":
            t = threading.Thread(
                target=search_pdf_threaded,
                args=(
                    body["pdf_path"],
                    body["keywords"],
                    body.get("window", 3),
                    body.get("start_page", 1),
                    body.get("end_page"),
                    body.get("case_sensitive", False),
                    body.get("require_all", True),
                ),
                daemon=True,
            )
            t.start()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"started"}')

        elif self.path == "/save":
            jp, tp = save_results_to_disk(
                body["results"], body["keywords"],
                body["pdf_path"], body["window"],
                "search_results"
            )
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps({"json_path": jp, "txt_path": tp}).encode())


# ── Main ──────────────────────────────────────────────────────────────────────

PORT = 7777

if __name__ == "__main__":
    server = HTTPServer(("localhost", PORT), Handler)
    url = f"http://localhost:{PORT}"
    print(f"\n{'='*50}")
    print(f"  PDF Keyword Search App")
    print(f"  Open this URL in your browser:")
    print(f"  👉  {url}")
    print(f"{'='*50}\n")
    webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[Stopped]")
        