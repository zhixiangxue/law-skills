"""Render a case graph (case-graph.json) to a self-contained interactive graph.

确定性脚本: CaseGraph JSON → 单文件 HTML（AntV G6 图 + 零外部网络依赖，离线可开）。
The host runs this script right after collecting the typed CaseGraph
(asend(..., returns=CaseGraph)), so the two file artifacts (json + html)
are delivered end-to-end — the model never touches HTML.

The view is rendered by AntV G6 (vendored at examples/vendor/g6.min.js and
inlined per page): a deterministic layered layout with parties | event
timeline | evidence | claims | issues as left-to-right columns. G6's native endArrow
follows each edge's final tangent and lands exactly on the target node
border; polyline routing never crosses node boxes. Interactions: drag
nodes / pan / wheel zoom, hover to highlight neighbours, click for a
detail panel, verdict filters, double-click to re-layout.

Validation: the graph is re-checked against schema.py (the same Pydantic
model the host's structured output used) — render never draws a broken
graph.

Input (stdin JSON), either:
  {"graph_path": "/abs/.../case-graph.json", "output_path": "/abs/.../case-graph.html"}
  {"graph": {...}, "output_path": "/abs/.../case-graph.html"}

Output (stdout JSON): {"ok": true, "output": ..., "bytes": ...} or {"error": ...}.
"""
from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

# examples/ holds this script and the sibling publish script (host-side
# render pipeline); the skill root holds schema.py.
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from schema import CaseGraph  # noqa: E402

VERDICT_LABELS = {"in-time": "在时效内", "expired": "已过时效", "borderline": "临界"}
ROLE_LABELS = {"plaintiff": "原告/申请人", "defendant": "被告/被申请人", "third": "第三人"}
KIND_LABELS = {"individual": "个人", "company": "公司", "organization": "组织"}
RELATION_LABELS = {
    "contract": "合同", "tort": "侵权", "employment": "劳动",
    "family": "亲属", "property": "物权", "loan": "借贷", "other": "其他",
}
EVIDENCE_FORM_LABELS = {
    "document": "书证", "electronic": "电子数据", "witness": "证人证言",
    "physical": "物证", "audio_video": "视听资料",
}
INTERRUPTION_LABELS = {
    "suit": "起诉/仲裁", "demand": "主张权利", "agreement": "义务人同意履行",
}


def _esc(s) -> str:
    return str(s if s is not None else "")


# ── Graph model (nodes + edges for the G6 view) ──

def _graph_model(graph: dict) -> dict:
    """Flatten the case graph into nodes/edges for the G6 view.

    Every cross-reference the panel needs (a claim's evidence, a party's
    events, an issue's claims...) is pre-computed here so the JS stays a
    dumb renderer.
    """
    verdicts = {l.get("claim"): l for l in graph.get("limitation") or []}
    fees = {f.get("claim"): f for f in graph.get("fees") or []}
    parties_by_id = {p.get("id"): p for p in graph.get("parties") or []}

    dated = [e for e in graph.get("events") or [] if e.get("date")]
    dated.sort(key=lambda e: str(e.get("date")))
    undated = [e for e in graph.get("events") or [] if not e.get("date")]
    events = dated + undated

    # Pre-computed cross-references.
    party_events = {pid: [] for pid in parties_by_id}
    party_claims = {pid: [] for pid in parties_by_id}
    claim_evidence = {c.get("id"): [] for c in graph.get("claims") or []}
    claim_issues = {c.get("id"): [] for c in graph.get("claims") or []}
    for e in events:
        for pid in (e.get("parties") or []):
            if pid in party_events:
                party_events[pid].append(e.get("id"))
    for c in (graph.get("claims") or []):
        if c.get("party") in party_claims:
            party_claims[c.get("party")].append(c.get("id"))
        if c.get("against") in party_claims:
            party_claims[c.get("against")].append(c.get("id"))
    for v in (graph.get("evidence") or []):
        for cid in (v.get("proves") or []):
            if cid in claim_evidence:
                claim_evidence[cid].append(v.get("id"))
    for i in (graph.get("issues") or []):
        for cid in (i.get("claims") or []):
            if cid in claim_issues:
                claim_issues[cid].append(i.get("id"))

    nodes = []
    edges = []

    for p in graph.get("parties") or []:
        nodes.append({
            "id": p.get("id"), "kind": "party",
            "label": p.get("name") or p.get("id"),
            "role": p.get("role"), "kind2": p.get("kind"), "note": p.get("note"),
            "events": party_events.get(p.get("id")) or [],
            "claims": party_claims.get(p.get("id")) or [],
        })
    for c in graph.get("claims") or []:
        v = verdicts.get(c.get("id")) or {}
        f = fees.get(c.get("id")) or {}
        nodes.append({
            "id": c.get("id"), "kind": "claim",
            "label": c.get("description") or c.get("id"),
            "amount": c.get("amount"), "legal_basis": c.get("legal_basis"),
            "party": c.get("party"), "against": c.get("against"),
            "verdict": v.get("verdict"), "basis": v.get("basis"),
            "start": v.get("start"), "expiry": v.get("expiry"),
            "interruptions": v.get("interruptions") or [],
            "fee": f.get("fee"), "fee_breakdown": f.get("breakdown"),
            "halved": f.get("halved"),
            "evidence": claim_evidence.get(c.get("id")) or [],
            "issues": claim_issues.get(c.get("id")) or [],
        })
    for e in events:
        nodes.append({
            "id": e.get("id"), "kind": "event",
            "label": e.get("title") or e.get("id"),
            "date": e.get("date"), "title": e.get("title"),
            "description": e.get("description"),
            "parties": e.get("parties") or [],
            "evidence": e.get("evidence") or [],
        })
    for v in graph.get("evidence") or []:
        nodes.append({
            "id": v.get("id"), "kind": "evidence",
            "label": v.get("name") or v.get("id"),
            "form": v.get("form"), "path": v.get("path"), "note": v.get("note"),
            "proves": v.get("proves") or [],
        })
    for i in graph.get("issues") or []:
        nodes.append({
            "id": i.get("id"), "kind": "issue",
            "label": i.get("title") or "（未命名焦点）",
            "title": i.get("title"), "summary": i.get("summary"),
            "claims": i.get("claims") or [],
        })

    for r in graph.get("relations") or []:
        edges.append({
            "source": r.get("from"), "target": r.get("to"),
            "kind": "relation",
            "label": RELATION_LABELS.get(r.get("type"), r.get("type") or "关系"),
            "description": r.get("description"),
            "start": r.get("start"), "end": r.get("end"),
        })
    for a, b in zip(events, events[1:]):
        edges.append({"source": a.get("id"), "target": b.get("id"), "kind": "chain"})
    for e in events:
        for pid in (e.get("parties") or []):
            if pid in parties_by_id:
                edges.append({"source": pid, "target": e.get("id"), "kind": "participate"})
        for vid in (e.get("evidence") or []):
            edges.append({"source": e.get("id"), "target": vid, "kind": "links"})
    for v in graph.get("evidence") or []:
        for cid in (v.get("proves") or []):
            edges.append({"source": v.get("id"), "target": cid, "kind": "proves"})
    for c in graph.get("claims") or []:
        if c.get("party") in parties_by_id:
            edges.append({"source": c.get("id"), "target": c.get("party"), "kind": "party"})
        if c.get("against") in parties_by_id:
            edges.append({"source": c.get("id"), "target": c.get("against"), "kind": "against"})
    for i in graph.get("issues") or []:
        for cid in (i.get("claims") or []):
            edges.append({"source": i.get("id"), "target": cid, "kind": "involves"})

    return {"nodes": nodes, "edges": edges}


# ── Page shell ──

_CSS = """
:root { color-scheme: light dark;
  --bg: #f7f7f5; --panel: #ffffff; --text: #1a1a1a; --text2: #555;
  --line: #e3e3dd; --ok: #1a7f37; --okbg: #e6f4ea; --bad: #c62828; --badbg: #fdecea;
  --warn: #b26a00; --warnbg: #fff4e5; --brand: #2f81f7;
  --mono: ui-monospace, SFMono-Regular, Menlo, monospace; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #17171a; --panel: #202024; --text: #ececec; --text2: #a0a0a8;
    --line: #30303a; --ok: #4ac26b; --okbg: #12301c; --bad: #ff7b72; --badbg: #3b1515;
    --warn: #d29922; --warnbg: #33260c; }
}
* { box-sizing: border-box; }
html, body { height: 100%; }
body { margin: 0; background: var(--bg); color: var(--text);
  font: 14px/1.7 -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif;
  display: flex; flex-direction: column; overflow: hidden; }
header { flex: none; display: flex; align-items: center; flex-wrap: wrap; gap: 8px 18px;
  padding: 10px 16px; border-bottom: 1px solid var(--line); background: var(--panel); }
.h-title h1 { font-size: 16px; margin: 0; display: inline-block; margin-right: 12px; }
.h-title .sub { color: var(--text2); font-size: 11px; font-family: var(--mono); display: inline-block; }
.legend { display: flex; gap: 12px; align-items: center; font-size: 11px; color: var(--text2); flex-wrap: wrap; }
.lg { display: inline-flex; align-items: center; gap: 4px; }
.sw { width: 11px; height: 11px; border-radius: 3px; display: inline-block; border: 1px solid var(--line); background: var(--panel); }
.sw.p-plaintiff { border: 2px solid #2f81f7; }
.sw.p-defendant { border: 2px solid #e0554a; }
.sw.k-event { background: var(--panel); }
.sw.k-evidence { background: var(--bg); border-style: dashed; }
.sw.k-issue { background: var(--warnbg); border: 1px dashed var(--warn); }
.sw.k-claim { border: 2px solid var(--ok); }
.sw.v-ok { background: var(--okbg); border-color: var(--ok); }
.sw.v-bad { background: var(--badbg); border-color: var(--bad); }
.filters { margin-left: auto; display: flex; gap: 6px; }
.filters button { border: 1px solid var(--line); background: var(--panel); color: var(--text);
  padding: 3px 12px; border-radius: 14px; cursor: pointer; font-size: 12px; }
.filters button.on { border-color: #888; background: var(--text); color: var(--bg); }
.main { flex: 1; display: flex; min-height: 0; }
#canvas { flex: 1; position: relative; overflow: hidden; }
#graph { position: absolute; inset: 0; }
#graph canvas { display: block; cursor: grab; }
#graph canvas:active { cursor: grabbing; }
.hint { position: absolute; right: 12px; bottom: 10px; text-align: right;
  color: var(--text2); font-size: 10.5px; font-family: var(--mono); pointer-events: none; opacity: .85; }
#panel { flex: none; width: 340px; border-left: 1px solid var(--line); background: var(--panel);
  overflow-y: auto; padding: 14px 16px; }
#panel:empty { display: none; }
.p-head { display: flex; align-items: center; gap: 8px; padding-bottom: 10px;
  border-bottom: 1px solid var(--line); margin-bottom: 10px; }
.p-tag { font-size: 11px; padding: 1px 8px; border-radius: 10px; background: var(--bg);
  border: 1px solid var(--line); color: var(--text2); }
.p-tag.k-party { border-color: #2f81f7; color: #2f81f7; }
.p-tag.k-event { border-color: var(--text2); }
.p-tag.k-evidence { border-style: dashed; }
.p-tag.k-claim { border-color: var(--ok); color: var(--ok); }
.p-tag.k-issue { border-color: var(--warn); color: var(--warn); background: var(--warnbg); }
.p-id { font-family: var(--mono); font-size: 11px; color: var(--text2); }
.p-close { margin-left: auto; border: 0; background: none; color: var(--text2);
  font-size: 16px; cursor: pointer; padding: 0 4px; }
.p-close:hover { color: var(--text); }
.p-body h4 { margin: 0 0 6px; font-size: 14.5px; }
.p-amount { font-size: 20px; font-weight: 700; margin-bottom: 8px; }
.p-date { font-family: var(--mono); font-size: 12px; color: var(--text2); margin-bottom: 8px; }
.p-body p { margin: 0 0 8px; font-size: 13px; }
.p-body dl { margin: 0 0 8px; font-size: 13px; }
.p-body dt { float: left; clear: left; width: 66px; color: var(--text2); }
.p-body dd { margin: 0 0 4px 74px; }
.p-body h5 { margin: 10px 0 4px; font-size: 12px; color: var(--text2); }
.chips { display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 8px; }
.chip { font-family: var(--mono); font-size: 11px; padding: 1px 8px; border-radius: 10px;
  background: var(--bg); border: 1px solid var(--line); cursor: pointer; }
.chip:hover { border-color: var(--brand); color: var(--brand); }
.none { color: var(--text2); font-size: 12px; }
.ints { margin: 0 0 8px; padding-left: 18px; font-size: 12.5px; }
.ints li { margin-bottom: 3px; }
.badge { font-size: 11px; padding: 1px 8px; border-radius: 10px; margin-left: 6px; }
.badge.v-ok { background: var(--okbg); color: var(--ok); }
.badge.v-bad { background: var(--badbg); color: var(--bad); }
.badge.v-warn { background: var(--warnbg); color: var(--warn); }
.badge.v-none { background: var(--bg); color: var(--text2); }
.mono { font-family: var(--mono); font-size: 11px; color: var(--text2); }
"""

_JS = """
(function () {
  "use strict";
  var G = JSON.parse(document.getElementById("graph-data").textContent);
  var KIND_LABELS = { party: "当事人", event: "事件", evidence: "证据", claim: "诉请", issue: "争议焦点" };
  var VERDICT_LABELS = { "in-time": "在时效内", "expired": "已过时效", "borderline": "临界" };
  var VERDICT_CLASS = { "in-time": "ok", "expired": "bad", "borderline": "warn" };
  var ROLE_LABELS = { plaintiff: "原告", defendant: "被告", third: "第三人" };
  var KIND2_LABELS = { individual: "个人", company: "公司", organization: "组织" };
  var EVIDENCE_FORM_LABELS = { document: "书证", electronic: "电子数据", witness: "证人证言", physical: "物证", audio_video: "视听资料" };
  var INTERRUPTION_LABELS = { suit: "起诉/仲裁", demand: "主张权利", agreement: "同意履行" };
  var EDGE_KIND_LABELS = { relation: "关系", chain: "时间线", participate: "参与", proves: "证明", involves: "涉及", party: "请求", against: "相对", links: "关联" };
  // G6 canvas colors are fixed light-theme (the page chrome still adapts).
  var C = { ok: "#1a7f37", bad: "#c62828", warn: "#b26a00", brand: "#2f81f7", dark: "#8a8a8a", text: "#1a1a1a" };

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (m) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m];
    });
  }
  function money(v) { return v == null ? "—" : "¥" + Number(v).toLocaleString("en-US"); }
  function textW(s, px) { return String(s || "").length * px; }
  function short(s, n) { s = String(s || ""); return s.length > n ? s.slice(0, n) + "…" : s; }
  // G6-native end arrow: follows the edge's final tangent and lands exactly
  // on the target node's border — no hand-drawn SVG markers.
  function arrow(fill, w) { return { path: G6.Arrow.triangle(w || 7, (w || 7) * 1.3, 0), fill: fill }; }

  var panel = document.getElementById("panel");
  var container = document.getElementById("graph");

  // ── deterministic layered layout (upstream requirement 1.1, adapted to
  //    flat node fields) ──
  // Columns: parties (left, stacked) | event timeline | evidence | claims
  // | issues. All cross-links are short horizontal hops; only party/against
  // edges span several columns and they route through top/bottom corridors.
  var LAY = { H: 0, pos: {}, size: {}, claimIndex: {} };
  function layoutLayered(nodes) {
    var eventsN = nodes.filter(function (n) { return n.kind === "event"; });
    var claimsN = nodes.filter(function (n) { return n.kind === "claim"; });
    var evdsN = nodes.filter(function (n) { return n.kind === "evidence"; });
    var issuesN = nodes.filter(function (n) { return n.kind === "issue"; });
    var partiesN = nodes.filter(function (n) { return n.kind === "party"; });
    var CX = 480;
    var H = Math.max(690, 90 + eventsN.length * 96 + 100);
    LAY.H = H;
    var seed = {};
    partiesN.forEach(function (n) {
      seed[n.id] = [140, n.role === "plaintiff" ? H * 0.42 : (n.role === "defendant" ? H * 0.75 : H * 0.9)];
    });
    eventsN.forEach(function (n, i) { seed[n.id] = [CX, 80 + i * 96]; });
    claimsN.forEach(function (n, i) { seed[n.id] = [900, 90 + i * 96]; });
    var claimSeedY = {};
    claimsN.forEach(function (n) { claimSeedY[n.id] = seed[n.id][1]; });
    function baseY(n, key) {
      var ys = (n[key] || []).map(function (id) { return claimSeedY[id]; }).filter(function (v) { return v != null; });
      return ys.length ? ys.reduce(function (a, b) { return a + b; }, 0) / ys.length : 70;
    }
    // Greedy stacking: nearest free slot to the target band, so nodes never
    // overlap even when several rows target the same claim.
    function stack(arr, step, x, key) {
      arr.sort(function (a, b) { return baseY(a, key) - baseY(b, key); });
      var taken = [];
      arr.forEach(function (n) {
        var y = baseY(n, key);
        for (var k = 0; k < 80; k++) {
          var clash = false;
          for (var j = 0; j < taken.length; j++) { if (Math.abs(taken[j] - y) < step) { clash = true; break; } }
          if (!clash) break;
          y += step;
        }
        taken.push(y);
        seed[n.id] = [x, y];
      });
    }
    stack(evdsN, 34, 690, "proves");
    stack(issuesN, 46, 1150, "claims");
    nodes.forEach(function (n) { LAY.pos[n.id] = seed[n.id]; });
    claimsN.forEach(function (n, i) { LAY.claimIndex[n.id] = i; });
  }
  // END layoutLayered

  // ── visual models (G6 rect nodes + line/polyline edges) ──
  // No custom edge types: corridor and curve routes are computed here as
  // explicit controlPoints on built-in polyline/quadratic edges, so the
  // whole render path stays on G6's own battle-tested code.
  function nodeModel(n) {
    var m = { id: n.id, kind: n.kind, data: n };
    m.x = LAY.pos[n.id][0];
    m.y = LAY.pos[n.id][1];
    if (n.kind === "party") {
      m.size = [Math.max(96, textW(short(n.label, 20), 13.5) + 44), 46];
      // n is the flat graph-model node — role/verdict/amount sit on it
      // directly (only the G6 item model wraps them under .data).
      m.style = { stroke: n.role === "plaintiff" ? C.brand : (n.role === "defendant" ? C.bad : C.warn), lineWidth: 2, radius: 10 };
      m.label = short(n.label, 20) + "\\n" + (ROLE_LABELS[n.role] || "");
      m.labelCfg = { position: "center", style: { fontSize: 13, fontWeight: 600, fill: C.text } };
    } else if (n.kind === "event") {
      m.size = [Math.max(140, textW(short(n.title || n.label, 16), 12) + 32, textW(String(n.date || ""), 8.6) + 32), 44];
      m.style = { stroke: "#c8c8c0", lineWidth: 1.5, radius: 8 };
      m.label = (n.date || "") + "\\n" + short(n.title || n.label, 16);
      m.labelCfg = { position: "center", style: { fontSize: 12, fill: C.text, lineHeight: 15 } };
    } else if (n.kind === "claim") {
      m.size = [Math.max(168, textW(short(n.label, 14), 12.5) + 46), 46];
      m.style = { stroke: C[VERDICT_CLASS[n.verdict] || "ok"], lineWidth: 2, radius: 10 };
      m.label = short(n.label, 14) + "\\n" + money(n.amount);
      m.labelCfg = { position: "center", style: { fontSize: 12, fill: C.text } };
    } else if (n.kind === "evidence") {
      m.size = [Math.max(88, textW(short(n.label, 14), 12) + 30), 30];
      m.style = { stroke: "#9a9a92", lineWidth: 1.5, lineDash: [3, 2], radius: 6 };
      m.label = short(n.label, 14);
      m.labelCfg = { position: "center", style: { fontSize: 12, fill: C.text } };
    } else if (n.kind === "issue") {
      m.size = [Math.max(150, textW(short(n.title || n.label, 16), 12) + 30), 34];
      m.style = { stroke: C.warn, lineWidth: 1.5, lineDash: [4, 3], fill: "#fff4e5", radius: 8 };
      m.label = short(n.title || n.label, 16);
      m.labelCfg = { position: "center", style: { fontSize: 12, fill: C.text } };
    }
    LAY.size[n.id] = m.size;
    return m;
  }
  function edgeModel(e) {
    var m = { source: e.source, target: e.target, kind: e.kind, data: e };
    var st = { lineWidth: 1.2 };
    if (e.kind === "chain") {
      // Vertical timeline connector: bottom of one event to the top of
      // the next (events are stacked in a single column). Rect anchors:
      // 0=left, 1=right, 2=bottom, 3=top.
      m.type = "line";
      m.sourceAnchor = 2;
      m.targetAnchor = 3;
      st.stroke = C.dark;
      st.lineWidth = 1.5;
      st.endArrow = arrow(C.dark, 6);
    } else if (e.kind === "relation") {
      // Quadratic curve beside the party column — parties are stacked
      // vertically; one explicit control point bends the line left of the
      // column. G6 recomputes the live endpoints on every redraw.
      var rs = LAY.pos[e.source];
      var rt = LAY.pos[e.target];
      m.type = "quadratic";
      m.controlPoints = [{ x: (rs[0] + rt[0]) / 2 - 40, y: (rs[1] + rt[1]) / 2 }];
      st.stroke = "#e8710a";
      st.lineWidth = 1.6;
      if (e.label) m.label = e.label;
    } else if (e.kind === "proves") {
      st.stroke = C.ok; st.opacity = 0.8; st.endArrow = arrow(C.ok, 7);
    } else if (e.kind === "involves") {
      st.stroke = C.warn; st.opacity = 0.9; st.endArrow = arrow(C.warn, 7);
    } else if (e.kind === "party" || e.kind === "against") {
      // Corridor route (upstream requirement 1.2) as explicit polyline
      // control points: party edges ride the top corridor, against edges
      // the bottom one, staggered by claim index. Endpoints stay live —
      // G6 re-anchors them to the node borders on every redraw.
      var ps = LAY.pos[e.source];
      var pt = LAY.pos[e.target];
      var ci = LAY.claimIndex[e.source] || 0;
      var sx = ps[0] - LAY.size[e.source][0] / 2 - ci * 3;
      var ex = pt[0] + LAY.size[e.target][0] / 2;
      var corr = e.kind === "party" ? 10 - ci * 5 : LAY.H + 34 + ci * 5;
      m.type = "polyline";
      m.controlPoints = [{ x: sx, y: ps[1] }, { x: sx, y: corr }, { x: ex, y: corr }];
      if (e.kind === "party") {
        st.stroke = C.brand; st.endArrow = arrow(C.brand, 7);
      } else {
        st.stroke = C.bad; st.lineDash = [5, 3]; st.endArrow = arrow(C.bad, 7);
      }
    } else if (e.kind === "participate") {
      st.stroke = C.dark; st.opacity = 0.45; st.endArrow = arrow(C.dark, 6);
    } else if (e.kind === "links") {
      st.stroke = C.dark; st.opacity = 0.6; st.endArrow = arrow(C.dark, 6);
    } else {
      st.stroke = C.dark; st.lineWidth = 2;
    }
    m.style = st;
    return m;
  }

  // ── graph init ──
  var graph = new G6.Graph({
    container: "graph",
    width: container.clientWidth,
    height: container.clientHeight,
    fitView: true,
    fitViewPadding: 36,
    // Positions come from layoutLayered (x/y on each node); the "preset"
    // layout keeps them untouched. Polyline routing never crosses boxes.
    layout: { type: "preset" },
    modes: { default: ["drag-canvas", "zoom-canvas", "drag-node"] },
    defaultNode: { type: "rect", labelCfg: { position: "center", style: { fill: C.text, fontFamily: '-apple-system, "PingFang SC", "Microsoft YaHei", sans-serif' } } },
    // Straight lines: columns sit in empty bands, so every edge is its own
    // distinct line. (Orthogonal polyline routing makes same-source edges
    // share segments and collapse into one visual bundle.)
    defaultEdge: { type: "line" },
    nodeStateStyles: { dim: { opacity: 0.1 }, hov: { opacity: 0.15 } },
    edgeStateStyles: { dim: { opacity: 0.1 }, hov: { opacity: 0.15 } }
  });
  layoutLayered(G.nodes);
  graph.data({
    nodes: G.nodes.map(nodeModel),
    edges: G.edges.map(edgeModel)
  });
  // Expose the graph for console debugging; never let a render hiccup
  // kill the handlers below.
  window.__g = graph;
  try {
    graph.render();
  } catch (err) {
    console.error("render failed:", err);
  }

  // ── hover highlight + sticky selection ──
  var hi = null;
  function neighSets(id) {
    var ns = new Set([id]), es = new Set();
    graph.getEdges().forEach(function (e) {
      var s = e.getSource().getModel().id, t = e.getTarget().getModel().id;
      if (s === id || t === id) { es.add(e); ns.add(s); ns.add(t); }
    });
    return { nodes: ns, edges: es };
  }
  function clearHov() {
    graph.getNodes().forEach(function (it) { it.clearStates("hov"); });
    graph.getEdges().forEach(function (e) { e.clearStates("hov"); });
  }
  function applyHi(s) {
    clearHov();
    graph.getNodes().forEach(function (it) { it.setState("hov", !s.nodes.has(it.getModel().id)); });
    graph.getEdges().forEach(function (e) { e.setState("hov", !s.edges.has(e)); });
  }
  function setSticky(s) { hi = s; applyHi(s); }
  function clearHi() { hi = null; clearHov(); }

  graph.on("node:mouseenter", function (ev) { if (!hi) applyHi(neighSets(ev.item.getModel().id)); });
  graph.on("node:mouseleave", function () { if (!hi) clearHov(); });

  // ── detail panel ──
  function chips(ids) {
    if (!ids || !ids.length) return '<span class="none">无</span>';
    return ids.map(function (id) { return '<span class="chip" data-ref="' + esc(id) + '">' + esc(id) + '</span>'; }).join(" ");
  }
  function sec(t, inner) { return "<h5>" + esc(t) + '</h5><div class="chips">' + inner + "</div>"; }
  function nameOf(id) {
    var it = graph.findById(id);
    return it ? it.getModel().data.label : id;
  }
  function showPanel(html) { panel.innerHTML = html; panel.scrollTop = 0; }
  function hidePanel() { panel.innerHTML = ""; }

  function panelNodeHTML(m) {
    var d = m.data, k = m.kind;
    var head = '<div class="p-head"><span class="p-tag k-' + k + '">' + esc(KIND_LABELS[k]) + "</span>" +
      '<span class="p-id">' + esc(m.id) + '</span><button class="p-close">×</button></div>';
    var body = "";
    if (k === "party") {
      body = "<h4>" + esc(d.label) + "</h4><dl>" +
        "<dt>角色</dt><dd>" + esc(ROLE_LABELS[d.role] || d.role || "—") + "</dd>" +
        "<dt>类型</dt><dd>" + esc(KIND2_LABELS[d.kind2] || d.kind2 || "—") + "</dd>" +
        (d.note ? "<dt>备注</dt><dd>" + esc(d.note) + "</dd>" : "") +
        "</dl>" + sec("参与事件", chips(d.events)) + sec("涉及诉请", chips(d.claims));
    } else if (k === "claim") {
      var ints = (d.interruptions || []).map(function (i) {
        return "<li>" + esc(i.date || "?") + " · " + esc(INTERRUPTION_LABELS[i.type] || i.type || "?") +
          (i.note ? " · " + esc(i.note) : "") + "</li>";
      }).join("");
      body = "<h4>" + esc(d.label) + "</h4>" +
        '<div class="p-amount">' + money(d.amount) + "</div><dl>" +
        "<dt>请求方</dt><dd>" + esc(nameOf(d.party)) + "</dd>" +
        "<dt>相对方</dt><dd>" + esc(nameOf(d.against)) + "</dd>" +
        "<dt>法律依据</dt><dd>" + esc(d.legal_basis || "—") + "</dd>" +
        (d.basis ? "<dt>时效</dt><dd>" + esc(d.basis) + "：" + esc(d.start || "?") + " 起算，" + esc(d.expiry || "?") + " 届满" +
          ' <span class="badge v-' + (VERDICT_CLASS[d.verdict] || "none") + '">' + esc(VERDICT_LABELS[d.verdict] || "未判定") + "</span></dd>" : "") +
        (d.fee != null ? "<dt>诉讼费</dt><dd>" + money(d.fee) + (d.halved ? "（减半）" : "") +
          (d.fee_breakdown ? '<br><span class="mono">' + esc(d.fee_breakdown) + "</span>" : "") + "</dd>" : "") +
        "</dl>" +
        (ints ? '<h5>时效中断</h5><ul class="ints">' + ints + "</ul>" : "") +
        sec("证明证据", chips(d.evidence)) + sec("争议焦点", chips(d.issues));
    } else if (k === "event") {
      body = "<h4>" + esc(d.title || d.label) + "</h4>" +
        '<div class="p-date">' + esc(d.date || "日期不详") + "</div>" +
        (d.description ? "<p>" + esc(d.description) + "</p>" : "") +
        sec("参与人", chips(d.parties)) + sec("关联证据", chips(d.evidence));
    } else if (k === "evidence") {
      body = "<h4>" + esc(d.label) + "</h4><dl>" +
        "<dt>形式</dt><dd>" + esc(EVIDENCE_FORM_LABELS[d.form] || d.form || "—") + "</dd>" +
        (d.path ? '<dt>位置</dt><dd class="mono">' + esc(d.path) + "</dd>" : "") +
        (d.note ? "<dt>备注</dt><dd>" + esc(d.note) + "</dd>" : "") +
        "</dl>" + sec("证明诉请", chips(d.proves));
    } else {
      body = "<h4>" + esc(d.title || d.label) + "</h4>" +
        (d.summary ? "<p>" + esc(d.summary) + "</p>" : "") +
        sec("涉及诉请", chips(d.claims));
    }
    return head + '<div class="p-body">' + body + "</div>";
  }
  function panelEdgeHTML(e) {
    var m = e.getModel(), d = m.data;
    var kindLab = EDGE_KIND_LABELS[m.kind] || m.kind;
    var head = '<div class="p-head"><span class="p-tag k-edge">' + esc(kindLab) + "</span>" +
      '<button class="p-close">×</button></div>';
    var body = "<h4>" + esc(nameOf(d.source)) + " → " + esc(nameOf(d.target)) + "</h4><dl>" +
      (d.label && m.kind === "relation" ? "<dt>类型</dt><dd>" + esc(d.label) + "</dd>" : "") +
      (d.description ? "<dt>说明</dt><dd>" + esc(d.description) + "</dd>" : "") +
      (d.start ? "<dt>期间</dt><dd>" + esc(d.start) + " 至 " + esc(d.end || "今") + "</dd>" : "") +
      "</dl>";
    return head + '<div class="p-body">' + body + "</div>";
  }
  function selectNode(item) {
    showPanel(panelNodeHTML(item.getModel()));
    setSticky(neighSets(item.getModel().id));
  }
  function selectEdge(item) {
    showPanel(panelEdgeHTML(item));
    clearHi();
  }
  function clearSel() { hidePanel(); clearHi(); }
  graph.on("node:click", function (ev) { selectNode(ev.item); });
  graph.on("edge:click", function (ev) { selectEdge(ev.item); });
  graph.on("canvas:click", function () { clearSel(); });

  panel.addEventListener("click", function (ev) {
    if (ev.target.classList.contains("p-close")) { clearSel(); return; }
    if (ev.target.classList.contains("chip")) {
      var it = graph.findById(ev.target.getAttribute("data-ref"));
      if (it) selectNode(it);
    }
  });

  // ── verdict filters ──
  var state = { filter: null };
  function applyFilter() {
    var dimSet = new Set();
    if (state.filter) {
      graph.getNodes().forEach(function (it) {
        var m = it.getModel();
        var ok = m.kind === "claim" && state.filter.has(m.id);
        if (!ok) {
          var es = it.getEdges();
          for (var i = 0; i < es.length; i++) {
            var o = es[i].getSource() === it ? es[i].getTarget() : es[i].getSource();
            var om = o.getModel();
            if (om.kind === "claim" && state.filter.has(om.id)) { ok = true; break; }
          }
        }
        if (!ok) dimSet.add(m.id);
      });
    }
    graph.getNodes().forEach(function (it) { it.setState("dim", dimSet.has(it.getModel().id)); });
    graph.getEdges().forEach(function (e) {
      var s = e.getSource().getModel().id, t = e.getTarget().getModel().id;
      e.setState("dim", dimSet.has(s) || dimSet.has(t));
    });
  }
  document.querySelectorAll(".filters button").forEach(function (b) {
    b.addEventListener("click", function () {
      document.querySelectorAll(".filters button").forEach(function (x) { x.classList.remove("on"); });
      b.classList.add("on");
      var v = b.getAttribute("data-v");
      if (v === "all") { state.filter = null; }
      else {
        var verdict = { ok: "in-time", bad: "expired", warn: "borderline" }[v];
        state.filter = new Set();
        graph.getNodes().forEach(function (it) {
          var m = it.getModel();
          if (m.kind === "claim" && m.data.verdict === verdict) state.filter.add(m.id);
        });
      }
      applyFilter();
    });
  });

  // ── viewport ──
  window.addEventListener("resize", function () {
    graph.changeSize(container.clientWidth, container.clientHeight);
    graph.fitView(36);
  });
  // Double-click re-fits the viewport (positions are static).
  container.addEventListener("dblclick", function () {
    clearSel();
    graph.fitView(36);
  });
})();
"""

_PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{css}</style>
</head>
<body>
<header>
  <div class="h-title">
    <h1>{title}</h1>
    <div class="sub">{sub}</div>
  </div>
  <div class="legend">
    <span class="lg"><i class="sw p-plaintiff"></i>原告</span>
    <span class="lg"><i class="sw p-defendant"></i>被告</span>
    <span class="lg"><i class="sw k-event"></i>事件</span>
    <span class="lg"><i class="sw k-evidence"></i>证据</span>
    <span class="lg"><i class="sw k-claim"></i>诉请</span>
    <span class="lg"><i class="sw k-issue"></i>争议焦点</span>
    <span class="lg"><i class="sw v-ok"></i>时效内</span>
    <span class="lg"><i class="sw v-bad"></i>已过时效</span>
  </div>
  <div class="filters">
    <button class="on" data-v="all">全部</button>
    <button data-v="ok">在时效内</button>
    <button data-v="bad">已过时效</button>
    <button data-v="warn">临界</button>
  </div>
</header>
<div class="main">
  <div id="canvas">
    <div id="graph"></div>
    <div class="hint">滚轮缩放 · 拖拽节点/画布 · 点击查看详情 · 双击复位布局<br>{footer}</div>
  </div>
  <aside id="panel"></aside>
</div>
<script type="application/json" id="graph-data">{graph_json}</script>
<script>{vendor}</script>
<script>{js}</script>
</body>
</html>
"""

_VENDOR_PATH = Path(__file__).resolve().parent / "vendor" / "g6.min.js"


def render_html(graph: dict) -> str:
    """case graph dict → self-contained interactive HTML.

    The dict is re-validated against schema.py — render never draws a
    broken graph (bad references, bad enums, missing nodes). G6 is
    vendored (examples/vendor/g6.min.js) and inlined so the page stays a
    single offline-capable file.
    """
    typed = CaseGraph.model_validate(graph)
    graph = typed.model_dump(by_alias=True, mode="json")

    case = graph.get("case") or "案件图谱"
    today = date.today().isoformat()
    sub = f"生成于 {today} · {len(graph.get('parties') or [])} 方当事人 · "
    sub += f"{len(graph.get('claims') or [])} 项诉请 · "
    sub += f"{len(graph.get('events') or [])} 个事件 · "
    sub += f"{len(graph.get('evidence') or [])} 份证据"
    footer = "由 case-analysis skill 生成 · 数据源 case-graph.json · 仅供办案参考，不构成法律意见"

    model = _graph_model(graph)
    graph_json = json.dumps(model, ensure_ascii=False).replace("<", "\\u003c")

    vendor = _VENDOR_PATH.read_text(encoding="utf-8")

    return _PAGE.format(
        title=_esc(case),
        sub=_esc(sub),
        footer=_esc(footer),
        css=_CSS,
        js=_JS,
        vendor=vendor,
        graph_json=graph_json,
    )


def main() -> int:
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw or "{}")
    except json.JSONDecodeError as exc:
        print(json.dumps({"error": f"bad JSON: {exc}"}, ensure_ascii=False))
        return 2

    try:
        if "graph" in payload:
            graph = payload["graph"]
        elif payload.get("graph_path"):
            graph = json.loads(Path(payload["graph_path"]).read_text(encoding="utf-8"))
        else:
            raise ValueError("expect {\"graph\": ...} or {\"graph_path\": ...}")

        output_path = Path(payload["output_path"])
        if output_path.suffix.lower() != ".html":
            raise ValueError("output_path must end in .html")

        doc = render_html(graph)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(doc, encoding="utf-8")
        print(json.dumps(
            {"ok": True, "output": str(output_path), "bytes": len(doc.encode("utf-8"))},
            ensure_ascii=False))
        return 0
    except Exception as exc:  # noqa: BLE001 — the host reads the error and retries
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
