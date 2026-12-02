"""Render a case graph (case-graph.json) to a self-contained interactive graph.

确定性脚本: CaseGraph JSON → 单文件 HTML（内联 SVG + CSS/JS，零外部依赖，离线可开）。
The LLM never touches HTML — the host collects the typed CaseGraph
(asend(..., returns=CaseGraph)), persists case-graph.json, then invokes
this script to produce the lawyer-facing case-graph.html.

The view is a static layered diagram (no physics simulation, so it never
jitters): nodes sit in type columns that read left-to-right — 当事人 →
事件时间线 → 证据 → 诉请 → 争议焦点 — with events ordered top-to-bottom
by date, evidence rows aligned to the claim they prove, and issue rows
aligned to the claims they involve. Edges are bezier/straight paths with
arrowheads per direction (chain, proves, involves, party/against,
participate). Interactions: drag nodes (position kept), wheel zoom, pan,
hover to highlight neighbours, click for a detail panel, verdict filters.

Validation: the graph is re-checked against schema.py (the same Pydantic
model the host used) — render never draws a broken graph.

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

# scripts/ holds the sibling calc scripts; the skill root holds schema.py.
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


# ── Graph model (nodes + edges for the SVG view) ──

def _graph_model(graph: dict) -> dict:
    """Flatten the case graph into nodes/edges for the SVG view.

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
#canvas svg { position: absolute; inset: 0; width: 100%; height: 100%; display: block; cursor: grab; }
#canvas svg:active { cursor: grabbing; }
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
.node rect { fill: var(--panel); stroke: var(--line); stroke-width: 1.5; }
.node { cursor: pointer; }
.node.k-party rect { stroke-width: 2; }
.node.role-plaintiff rect { stroke: #2f81f7; }
.node.role-defendant rect { stroke: #e0554a; }
.node.role-third rect { stroke: var(--warn); }
.node.k-event rect { rx: 8; }
.node.k-evidence rect { fill: var(--bg); stroke-dasharray: 3 2; }
.node.k-issue rect { fill: var(--warnbg); stroke: var(--warn); stroke-dasharray: 4 3; }
.node.v-ok rect { stroke: var(--ok); }
.node.v-bad rect { stroke: var(--bad); }
.node.v-warn rect { stroke: var(--warn); }
.node.sel rect { stroke-width: 3; }
.node text { fill: var(--text); font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; }
.node .t-name { font-size: 13px; font-weight: 600; }
.node .t-sub { font-size: 9.5px; fill: var(--text2); }
.node .t-date { font-size: 9px; fill: var(--text2); font-family: var(--mono); }
.node .t-main { font-size: 12px; }
.node .t-amount { font-size: 11.5px; font-weight: 600; }
.node .t-amount.v-ok { fill: var(--ok); }
.node .t-amount.v-bad { fill: var(--bad); }
.node .t-amount.v-warn { fill: var(--warn); }
/* Edge lines: thin; the wide invisible hit path (inline-styled) sits on top
   for easy clicking. Keep kind overrides off the .hit selector. */
.edge path { fill: none; stroke: var(--line); stroke-width: 1.2; }
.edge .hit { pointer-events: stroke; }
.edge.e-chain path { stroke: var(--text2); stroke-width: 1.5; }
.edge.e-proves path { stroke: var(--ok); opacity: .8; }
.edge.e-involves path { stroke: var(--warn); opacity: .9; }
.edge.e-party path { stroke: #2f81f7; stroke-width: 1.3; }
.edge.e-against path { stroke: #e0554a; stroke-width: 1.3; stroke-dasharray: 5 3; }
.edge.e-participate path { opacity: .45; }
.edge.e-links path { opacity: .6; }
.edge.e-relation path { stroke: var(--text2); stroke-width: 2; }
.edge text { font-size: 10px; fill: var(--text2); }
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
  // Arrowhead per directed edge kind (markers are static defs in the page).
  var EDGE_MARKER = { chain: "arr-dark", proves: "arr-ok", involves: "arr-warn", party: "arr-blue", against: "arr-red", participate: "arr-dark", links: "arr-dark" };
  var NS = "http://www.w3.org/2000/svg";

  function svgEl(tag, cls) {
    var el = document.createElementNS(NS, tag);
    if (cls) el.setAttribute("class", cls);
    return el;
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (m) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[m];
    });
  }
  function money(v) { return v == null ? "—" : "¥" + Number(v).toLocaleString("en-US"); }
  function textW(s, px) { return String(s || "").length * px; }
  function short(s, n) { s = String(s || ""); return s.length > n ? s.slice(0, n) + "…" : s; }

  function nodeSize(n) {
    var w, h;
    if (n.kind === "party") { w = Math.max(96, textW(short(n.label, 20), 13.5) + 44); h = 46; }
    else if (n.kind === "event") {
      w = Math.max(140, textW(short(n.title || n.label, 16), 12) + 32, textW(String(n.date || ""), 8.6) + 32); h = 44;
    } else if (n.kind === "claim") { w = Math.max(168, textW(short(n.label, 22), 12.5) + 46); h = 46; }
    else if (n.kind === "evidence") { w = Math.max(88, textW(short(n.label, 14), 12) + 30); h = 30; }
    else { w = Math.max(150, textW(short(n.title || n.label, 16), 12) + 30); h = 34; }
    return { w: w, h: h };
  }

  var svg = document.getElementById("graph");
  var canvas = document.getElementById("canvas");
  var viewport = document.getElementById("viewport");
  var panel = document.getElementById("panel");

  var byId = {};
  var nodes = G.nodes.map(function (n) {
    var s = nodeSize(n);
    var o = { id: n.id, kind: n.kind, data: n, w: s.w, h: s.h, x: 0, y: 0, seedX: 0, seedY: 0, drag: false };
    byId[n.id] = o;
    return o;
  });
  var edges = G.edges.filter(function (e) { return byId[e.source] && byId[e.target]; }).map(function (e) {
    return { id: e.source + ">" + e.target + "#" + e.kind, kind: e.kind, data: e, source: byId[e.source], target: byId[e.target] };
  });

  // ── deterministic layered layout (static; no simulation) ──
  var eventsN = nodes.filter(function (n) { return n.kind === "event"; });
  var claimsN = nodes.filter(function (n) { return n.kind === "claim"; });
  var evdsN = nodes.filter(function (n) { return n.kind === "evidence"; });
  var issuesN = nodes.filter(function (n) { return n.kind === "issue"; });
  var partiesN = nodes.filter(function (n) { return n.kind === "party"; });
  var CX = 560, W = 1250;
  var H = Math.max(820, 90 + eventsN.length * 112 + 120);

  partiesN.forEach(function (n) {
    if (n.data.role === "plaintiff") { n.seedX = 140; n.seedY = H * 0.42; }
    else if (n.data.role === "defendant") { n.seedX = W - 90; n.seedY = H * 0.42; }
    else { n.seedX = W - 90; n.seedY = H * 0.42 + 180; }
  });
  eventsN.forEach(function (n, i) { n.seedX = CX; n.seedY = 80 + i * 112; });
  claimsN.forEach(function (n, i) { n.seedX = CX + 250; n.seedY = 90 + i * 132; });
  // Evidence rows align to the claim(s) they prove; issues to the claims
  // they involve, so related rows sit on the same horizontal band.
  var claimSeedY = {};
  claimsN.forEach(function (n) { claimSeedY[n.id] = n.seedY; });
  var band = {};
  evdsN.forEach(function (n, i) {
    var ys = (n.data.proves || []).map(function (id) { return claimSeedY[id]; }).filter(function (v) { return v != null; });
    var base = ys.length ? ys.reduce(function (a, b) { return a + b; }, 0) / ys.length : 70 + i * 58;
    var key = Math.round(base / 30);
    var off = (band[key] || 0) * 32;
    band[key] = (band[key] || 0) + 1;
    n.seedX = CX - 210;
    n.seedY = base + off - 16;
  });
  issuesN.forEach(function (n, i) {
    var ys = (n.data.claims || []).map(function (id) { return claimSeedY[id]; }).filter(function (v) { return v != null; });
    n.seedX = CX + 470;
    n.seedY = ys.length ? ys.reduce(function (a, b) { return a + b; }, 0) / ys.length : 100 + i * 132;
  });
  nodes.forEach(function (n) { n.x = n.seedX; n.y = n.seedY; });

  // ── build SVG ──
  function txt(g, x, y, s, cls) {
    var t = svgEl("text", cls || "");
    t.setAttribute("x", x); t.setAttribute("y", y);
    t.setAttribute("text-anchor", "middle");
    t.textContent = s; g.appendChild(t); return t;
  }
  // Edge paths: straight for the vertical event chain, horizontal bezier
  // for cross-column links so lines sweep around nodes instead of through.
  function edgePath(e) {
    var a = e.source, b = e.target;
    var dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1;
    var ux = dx / d, uy = dy / d;
    var ha = a.w / 2 * Math.abs(ux) + a.h / 2 * Math.abs(uy);
    var hb = b.w / 2 * Math.abs(ux) + b.h / 2 * Math.abs(uy);
    var sx = a.x + ux * (ha + 3), sy = a.y + uy * (ha + 3);
    var ex = b.x - ux * (hb + 5), ey = b.y - uy * (hb + 5);
    if (Math.abs(dx) < 42) return "M" + sx + "," + sy + " L" + ex + "," + ey;
    var cx = sx + (ex - sx) * 0.5;
    return "M" + sx + "," + sy + " C" + cx + "," + sy + " " + cx + "," + ey + " " + ex + "," + ey;
  }

  edges.forEach(function (e) {
    var g = svgEl("g", "edge e-" + e.kind);
    var line = svgEl("path");
    var hit = svgEl("path", "hit");
    // Inline styles so kind-specific CSS (e-chain etc.) can never leak onto
    // the wide invisible hit path.
    hit.setAttribute("stroke", "transparent");
    hit.setAttribute("stroke-width", "14");
    hit.setAttribute("fill", "none");
    if (EDGE_MARKER[e.kind]) line.setAttribute("marker-end", "url(#" + EDGE_MARKER[e.kind] + ")");
    g.appendChild(line); g.appendChild(hit);
    if (e.kind === "relation" && e.data.label) {
      var t = svgEl("text", "e-label");
      t.textContent = e.data.label; g.appendChild(t);
      e.label = t;
    }
    hit.addEventListener("pointerdown", function (ev) { ev.stopPropagation(); selectEdge(e); });
    viewport.appendChild(g);
    e.el = g; e.line = line; e.hit = hit;
  });

  nodes.forEach(function (n) {
    var g = svgEl("g");
    var cls = "node k-" + n.kind;
    if (n.kind === "party" && n.data.role) cls += " role-" + n.data.role;
    if (n.kind === "claim" && n.data.verdict) cls += " v-" + (VERDICT_CLASS[n.data.verdict] || "none");
    g.setAttribute("class", cls);
    var rect = svgEl("rect");
    rect.setAttribute("x", -n.w / 2); rect.setAttribute("y", -n.h / 2);
    rect.setAttribute("width", n.w); rect.setAttribute("height", n.h);
    rect.setAttribute("rx", 10); rect.setAttribute("ry", 10);
    g.appendChild(rect);
    if (n.kind === "party") {
      txt(g, 0, -4, short(n.data.label, 20), "t-name");
      txt(g, 0, 13, ROLE_LABELS[n.data.role] || "", "t-sub");
    } else if (n.kind === "event") {
      txt(g, 0, -12, n.data.date || "", "t-date");
      txt(g, 0, 8, short(n.data.title || n.data.label, 16), "t-main");
    } else if (n.kind === "claim") {
      txt(g, 0, -8, short(n.data.label, 22), "t-main");
      txt(g, 0, 12, money(n.data.amount), "t-amount v-" + (VERDICT_CLASS[n.data.verdict] || "none"));
    } else if (n.kind === "evidence") {
      txt(g, 0, 5, short(n.data.label, 14), "t-main");
    } else {
      txt(g, 0, 5, short(n.data.title || n.data.label, 16), "t-main");
    }
    g.addEventListener("pointerdown", function (ev) { ev.stopPropagation(); onNodeDown(n, ev); });
    g.addEventListener("pointermove", function (ev) { if (dragNode === n) { var p = graphPos(ev); n.x = p.x; n.y = p.y; render(); } });
    g.addEventListener("pointerup", function () { if (dragNode === n) dragNode = null; });
    g.addEventListener("mouseenter", function () { if (!dragNode) setHi(neigh(n), false); });
    g.addEventListener("mouseleave", function () { if (!dragNode && hi && !hi.sticky && hi.center === n.id) setHi(null); });
    viewport.appendChild(g);
    n.el = g;
  });

  // ── selection + highlight state ──
  var hi = null, dragNode = null, sel = null;
  var state = { filter: null };

  function neigh(n) {
    var ns = new Set([n.id]), es = new Set();
    edges.forEach(function (e) {
      if (e.source === n || e.target === n) { es.add(e.id); ns.add(e.source.id); ns.add(e.target.id); }
    });
    return { center: n.id, nodes: ns, edges: es };
  }
  function neighEdge(e) {
    return { center: e.id, nodes: new Set([e.source.id, e.target.id]), edges: new Set([e.id]) };
  }
  function setHi(h, sticky) { hi = h; if (hi) hi.sticky = !!sticky; recompute(); }

  function nodeOpacity(n) {
    if (state.filter) {
      var ok = n.kind === "claim" && state.filter.has(n.id);
      if (!ok) {
        for (var i = 0; i < edges.length; i++) {
          var e = edges[i];
          var o = e.source === n ? e.target : (e.target === n ? e.source : null);
          if (o && o.kind === "claim" && state.filter.has(o.id)) { ok = true; break; }
        }
      }
      if (!ok) return 0.07;
    }
    if (hi && !hi.nodes.has(n.id)) return 0.13;
    return 1;
  }
  function recompute() {
    nodes.forEach(function (n) { n.el.style.opacity = nodeOpacity(n); });
    edges.forEach(function (e) {
      var op = Math.min(nodeOpacity(e.source), nodeOpacity(e.target));
      if (hi && hi.edges.has(e.id)) op = Math.max(op, 0.85);
      e.el.style.opacity = op;
    });
  }

  // ── detail panel ──
  function chips(ids) {
    if (!ids || !ids.length) return '<span class="none">无</span>';
    return ids.map(function (id) { return '<span class="chip" data-ref="' + esc(id) + '">' + esc(id) + '</span>'; }).join(" ");
  }
  function sec(t, inner) { return "<h5>" + esc(t) + '</h5><div class="chips">' + inner + "</div>"; }
  function nameOf(id) { return byId[id] ? byId[id].data.label : id; }
  function showPanel(html) { panel.innerHTML = html; panel.scrollTop = 0; }
  function hidePanel() { panel.innerHTML = ""; }

  function panelNodeHTML(n) {
    var d = n.data, k = n.kind;
    var head = '<div class="p-head"><span class="p-tag k-' + k + '">' + esc(KIND_LABELS[k]) + "</span>" +
      '<span class="p-id">' + esc(n.id) + '</span><button class="p-close">×</button></div>';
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
    var d = e.data;
    var kindLab = EDGE_KIND_LABELS[e.kind] || e.kind;
    var head = '<div class="p-head"><span class="p-tag k-edge">' + esc(kindLab) + "</span>" +
      '<button class="p-close">×</button></div>';
    var body = "<h4>" + esc(e.source.data.label) + " → " + esc(e.target.data.label) + "</h4><dl>" +
      (d.label && e.kind === "relation" ? "<dt>类型</dt><dd>" + esc(d.label) + "</dd>" : "") +
      (d.description ? "<dt>说明</dt><dd>" + esc(d.description) + "</dd>" : "") +
      (d.start ? "<dt>期间</dt><dd>" + esc(d.start) + " 至 " + esc(d.end || "今") + "</dd>" : "") +
      "</dl>";
    return head + '<div class="p-body">' + body + "</div>";
  }
  function clearSel() { sel = null; hidePanel(); setHi(null); nodes.forEach(function (x) { x.el.classList.remove("sel"); }); }
  function selectNode(n) {
    sel = n;
    nodes.forEach(function (x) { x.el.classList.toggle("sel", x === n); });
    showPanel(panelNodeHTML(n));
    setHi(neigh(n), true);
  }
  function selectEdge(e) {
    sel = e;
    nodes.forEach(function (x) { x.el.classList.remove("sel"); });
    showPanel(panelEdgeHTML(e));
    setHi(neighEdge(e), true);
  }
  function onNodeDown(n, ev) {
    try { n.el.setPointerCapture(ev.pointerId); } catch (err) {}
    dragNode = n; n.drag = true;
    selectNode(n);
  }

  panel.addEventListener("click", function (ev) {
    if (ev.target.classList.contains("p-close")) { clearSel(); return; }
    if (ev.target.classList.contains("chip")) {
      var n = byId[ev.target.getAttribute("data-ref")];
      if (n) selectNode(n);
    }
  });

  // ── filters ──
  document.querySelectorAll(".filters button").forEach(function (b) {
    b.addEventListener("click", function () {
      document.querySelectorAll(".filters button").forEach(function (x) { x.classList.remove("on"); });
      b.classList.add("on");
      var v = b.getAttribute("data-v");
      if (v === "all") { state.filter = null; }
      else {
        var verdict = { ok: "in-time", bad: "expired", warn: "borderline" }[v];
        state.filter = new Set();
        nodes.forEach(function (n) { if (n.kind === "claim" && n.data.verdict === verdict) state.filter.add(n.id); });
      }
      recompute();
    });
  });

  // ── zoom / pan ──
  var zoom = 1, panX = 0, panY = 0, panning = null;
  function applyTransform() { viewport.setAttribute("transform", "translate(" + panX + "," + panY + ") scale(" + zoom + ")"); }
  function graphPos(ev) {
    var r = svg.getBoundingClientRect();
    return { x: (ev.clientX - r.left - panX) / zoom, y: (ev.clientY - r.top - panY) / zoom };
  }
  canvas.addEventListener("wheel", function (ev) {
    ev.preventDefault();
    var r = svg.getBoundingClientRect();
    var cx0 = ev.clientX - r.left, cy0 = ev.clientY - r.top;
    var f = ev.deltaY < 0 ? 1.12 : 1 / 1.12;
    var z2 = Math.min(2.5, Math.max(0.3, zoom * f));
    panX = cx0 - (cx0 - panX) * (z2 / zoom);
    panY = cy0 - (cy0 - panY) * (z2 / zoom);
    zoom = z2;
    applyTransform();
  }, { passive: false });
  svg.addEventListener("pointerdown", function (ev) {
    if (ev.target === svg || ev.target === viewport) {
      panning = { x: ev.clientX, y: ev.clientY, px: panX, py: panY };
      try { svg.setPointerCapture(ev.pointerId); } catch (err) {}
    }
  });
  svg.addEventListener("pointermove", function (ev) {
    if (panning) { panX = panning.px + (ev.clientX - panning.x); panY = panning.py + (ev.clientY - panning.y); applyTransform(); }
  });
  svg.addEventListener("pointerup", function () { panning = null; });
  svg.addEventListener("dblclick", function (ev) {
    if (ev.target === svg || ev.target === viewport) {
      clearSel();
      nodes.forEach(function (n) { n.x = n.seedX; n.y = n.seedY; });
      render(); fit();
    }
  });

  // ── render ──
  function render() {
    edges.forEach(function (e) {
      var d = edgePath(e);
      e.line.setAttribute("d", d);
      e.hit.setAttribute("d", d);
      if (e.label) {
        e.label.setAttribute("x", (e.source.x + e.target.x) / 2);
        e.label.setAttribute("y", (e.source.y + e.target.y) / 2 - 6);
      }
    });
    nodes.forEach(function (n) {
      n.el.setAttribute("transform", "translate(" + (n.x - n.w / 2) + "," + (n.y - n.h / 2) + ")");
    });
  }
  function fit() {
    var minX = 1e9, minY = 1e9, maxX = -1e9, maxY = -1e9;
    nodes.forEach(function (n) {
      minX = Math.min(minX, n.x - n.w / 2); maxX = Math.max(maxX, n.x + n.w / 2);
      minY = Math.min(minY, n.y - n.h / 2); maxY = Math.max(maxY, n.y + n.h / 2);
    });
    var pad = 48;
    var r = canvas.getBoundingClientRect();
    var bw = maxX - minX + pad * 2, bh = maxY - minY + pad * 2;
    var z = Math.min(r.width / bw, r.height / bh);
    zoom = Math.max(0.3, Math.min(z, 1.05));
    panX = r.width / 2 - (minX + (maxX - minX) / 2) * zoom;
    panY = r.height / 2 - (minY + (maxY - minY) / 2) * zoom;
    applyTransform();
  }
  window.addEventListener("resize", function () { if (!panning) fit(); });

  render();
  fit();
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
    <svg id="graph" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <marker id="arr-dark" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z" fill="#8a8a8a"></path>
        </marker>
        <marker id="arr-ok" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z" fill="#1a7f37"></path>
        </marker>
        <marker id="arr-warn" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z" fill="#b26a00"></path>
        </marker>
        <marker id="arr-blue" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z" fill="#2f81f7"></path>
        </marker>
        <marker id="arr-red" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5.5" markerHeight="5.5" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z" fill="#e0554a"></path>
        </marker>
      </defs>
      <g id="viewport"></g>
    </svg>
    <div class="hint">滚轮缩放 · 拖拽节点 · 点击查看详情 · 双击空白复位<br>{footer}</div>
  </div>
  <aside id="panel"></aside>
</div>
<script type="application/json" id="graph-data">{graph_json}</script>
<script>{js}</script>
</body>
</html>
"""


def render_html(graph: dict) -> str:
    """case graph dict → self-contained interactive HTML.

    The dict is re-validated against schema.py — render never draws a
    broken graph (bad references, bad enums, missing nodes).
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

    return _PAGE.format(
        title=_esc(case),
        sub=_esc(sub),
        footer=_esc(footer),
        css=_CSS,
        js=_JS,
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
