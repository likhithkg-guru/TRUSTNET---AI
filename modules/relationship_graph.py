"""Fraud intelligence graph (NetworkX analysis -> Cytoscape.js JSON) + intelligence summary.

Privacy: only incidents visible to the current session are included (synthetic demo + the session's own
non-draft cases). Victim name/contact details are never part of the graph payload.
An edge means a shared data point or recorded relationship - NOT identity, coordination or guilt.
"""
from collections import Counter, defaultdict
from datetime import timedelta

import networkx as nx

from database.db import db
from database.models import Incident, Identifier, IncidentIdentifier, Evidence, iso, utcnow
from .identifier_extractor import TYPE_LABELS
from . import risk_analyzer as risk

DISCLAIMER = ("A connection means the same identifier was found in more than one record, or that a record contains "
              "a piece of evidence. It does not establish identity, coordination or guilt. Demo data is synthetic.")
EDGE_LABELS = {"phone": "Same phone number", "upi": "Same UPI ID", "url": "Same URL", "txn_ref": "Same transaction reference",
               "qr": "Same QR code", "email": "Same email address"}


def _visible_rows(sid):
    return (db.session.query(IncidentIdentifier, Identifier, Incident)
            .join(Identifier, IncidentIdentifier.identifier_id == Identifier.id)
            .join(Incident, IncidentIdentifier.incident_id == Incident.id)
            .filter(risk.visible_filter(sid)).all())


def _collect(sid):
    by_ident = defaultdict(dict)   # identifier_id -> {incident_id: best link}
    idents, incidents = {}, {}
    for link, ident, inc in _visible_rows(sid):
        idents[ident.id], incidents[inc.id] = ident, inc
        prev = by_ident[ident.id].get(inc.id)
        w = risk.CONFIG["verification_weight"]
        if prev is None or w.get(link.verification_status, 0) > w.get(prev.verification_status, 0):
            by_ident[ident.id][inc.id] = link
    return by_ident, idents, incidents


def _mask(ident):
    v = ident.normalized_value
    if ident.identifier_type == "phone":
        return v[:3] + " " + v[3:5] + "XXX" + "XX" + v[-3:]
    if ident.identifier_type == "upi" and "@" in v:
        n, h = v.split("@", 1)
        return n[:2] + "***@" + h
    return v


def build_graph(sid=None, include_unshared=False, include_evidence=False):
    by_ident, idents, incidents = _collect(sid)
    G = nx.Graph()
    shown_idents = {i for i, d in by_ident.items() if len(d) >= 2 or include_unshared}
    for iid in shown_idents:
        G.add_node(f"d{iid}", kind="identifier")
        for inc_id in by_ident[iid]:
            G.add_node(f"i{inc_id}", kind="incident")
            G.add_edge(f"i{inc_id}", f"d{iid}")
    if include_unshared:
        for inc_id in incidents:
            G.add_node(f"i{inc_id}", kind="incident")
    comp_of = {}
    for ci, comp in enumerate(sorted(nx.connected_components(G), key=len, reverse=True)):
        for n in comp:
            comp_of[n] = ci

    nodes, edges = [], []
    for n in G.nodes:
        if n.startswith("i"):
            inc = incidents[int(n[1:])]
            ids = [{"type": TYPE_LABELS[i.identifier_type], "value": i.normalized_value}
                   for l in inc.identifier_links for i in [l.identifier]]
            nodes.append({"id": n, "kind": "incident", "type": "incident", "label": inc.reference,
                          "category": inc.category, "date": iso(inc.reported_at), "degree": G.degree(n),
                          "cluster": comp_of.get(n), "demo": inc.is_demo,
                          "details": {"Case reference": inc.reference, "Title": inc.title, "Category": inc.category,
                                      "Reported": iso(inc.reported_at),
                                      "Reported loss": (f"{inc.currency} {inc.amount:,.0f}" if inc.amount else "Not provided"),
                                      "Case status": inc.case_status,
                                      "Data type": "Synthetic demo record" if inc.is_demo else "Your case"},
                          "description": (inc.description or "")[:600],
                          "identifiers": ids,
                          "evidence": [{"name": e.original_filename, "type": e.file_type, "status": e.processing_status}
                                       for e in inc.evidence] if not inc.is_demo else [],
                          "url": f"/incidents/{inc.id}"})
        else:
            ident = idents[int(n[1:])]
            inc_links = by_ident[ident.id]
            ms = risk.find_matches(ident.identifier_type, ident.normalized_value, sid)
            score, _ = risk.score_matches(ms)
            dates = [incidents[i].reported_at for i in inc_links]
            nodes.append({"id": n, "kind": "identifier", "type": ident.identifier_type,
                          "label": ident.normalized_value if len(ident.normalized_value) <= 28
                          else ident.normalized_value[:26] + "…",
                          "masked": _mask(ident), "value": ident.normalized_value, "degree": G.degree(n),
                          "cluster": comp_of.get(n), "date": iso(max(dates)),
                          "details": {"Type": TYPE_LABELS[ident.identifier_type], "Value": ident.normalized_value,
                                      "Associated reports": len(inc_links),
                                      "First reported": iso(min(dates)), "Last reported": iso(max(dates)),
                                      "Prototype score": f"{score} ({risk.band_for(score)})"},
                          "records": [{"reference": incidents[i].reference, "title": incidents[i].title,
                                       "category": incidents[i].category, "reported": iso(incidents[i].reported_at),
                                       "verification": risk.VERIFICATION_LABELS.get(l.verification_status),
                                       "source": risk.SOURCE_LABELS.get(l.source_type), "url": f"/incidents/{i}"}
                                      for i, l in sorted(inc_links.items(), key=lambda kv: incidents[kv[0]].reported_at)],
                          "linked_identifiers": sorted({
                              f"{TYPE_LABELS[o.identifier_type]}: {o.normalized_value}"
                              for i in inc_links for ol in incidents[i].identifier_links for o in [ol.identifier]
                              if o.id != ident.id})[:12],
                          "limits": "Based only on the records available here; confidence is limited."})
    for a, b in G.edges:
        inc_n, id_n = (a, b) if a.startswith("i") else (b, a)
        ident = idents[int(id_n[1:])]
        edges.append({"id": f"{inc_n}-{id_n}", "source": inc_n, "target": id_n, "kind": "has",
                      "label": TYPE_LABELS[ident.identifier_type], "itype": ident.identifier_type})
    # direct incident-to-incident links (one per pair per identifier)
    seen = set()
    for iid in shown_idents:
        incs = sorted(by_ident[iid])
        for x in range(len(incs)):
            for y in range(x + 1, len(incs)):
                key = (incs[x], incs[y], iid)
                if key in seen:
                    continue
                seen.add(key)
                t = idents[iid].identifier_type
                edges.append({"id": f"s{incs[x]}-{incs[y]}-{iid}", "source": f"i{incs[x]}", "target": f"i{incs[y]}",
                              "kind": "shared", "label": EDGE_LABELS.get(t, "Shared identifier"), "itype": t})
    if include_evidence:
        node_ids = {n["id"] for n in nodes}
        for inc_id, inc in incidents.items():
            if f"i{inc_id}" not in node_ids:
                continue
            for e in inc.evidence:
                nodes.append({"id": f"e{e.id}", "kind": "evidence", "type": "evidence", "label": e.original_filename[:24],
                              "degree": 1, "cluster": comp_of.get(f"i{inc_id}"), "date": iso(e.uploaded_at),
                              "details": {"File": e.original_filename, "Type": e.file_type,
                                          "Processing": e.processing_status, "Uploaded": iso(e.uploaded_at)}})
                edges.append({"id": f"ev{e.id}", "source": f"i{inc_id}", "target": f"e{e.id}", "kind": "evidence",
                              "label": "contains evidence", "itype": "evidence"})
    cats = sorted({n["category"] for n in nodes if n["kind"] == "incident"})
    return {"nodes": nodes, "edges": edges, "categories": cats, "disclaimer": DISCLAIMER,
            "stats": {"incident_nodes": sum(1 for n in nodes if n["kind"] == "incident"),
                      "identifier_nodes": sum(1 for n in nodes if n["kind"] == "identifier"),
                      "edges": len(edges), "clusters": len(set(comp_of.values()))},
            "intelligence": intelligence_summary(sid)}


def intelligence_summary(sid=None):
    by_ident, idents, incidents = _collect(sid)
    now = utcnow()
    top = []
    for iid, d in by_ident.items():
        ident = idents[iid]
        dates = [incidents[i].reported_at for i in d]
        top.append({"type": TYPE_LABELS[ident.identifier_type], "value": ident.normalized_value, "reports": len(d),
                    "first": iso(min(dates)), "last": iso(max(dates)),
                    "categories": sorted({incidents[i].category for i in d})})
    top.sort(key=lambda t: (-t["reports"], t["value"]))
    G = nx.Graph()
    for iid, d in by_ident.items():
        for i in d:
            G.add_edge(f"i{i}", f"d{iid}")
    clusters = []
    for comp in nx.connected_components(G):
        inc_ids = sorted(int(n[1:]) for n in comp if n.startswith("i"))
        if len(inc_ids) < 2:
            continue
        id_types = Counter(idents[int(n[1:])].identifier_type for n in comp if n.startswith("d"))
        dates = [incidents[i].reported_at for i in inc_ids]
        clusters.append({"cases": [incidents[i].reference for i in inc_ids], "size": len(inc_ids),
                         "identifier_types": {TYPE_LABELS[k]: v for k, v in id_types.items()},
                         "categories": sorted({incidents[i].category for i in inc_ids}),
                         "first": iso(min(dates)), "last": iso(max(dates))})
    clusters.sort(key=lambda c: -c["size"])
    cats = Counter(i.category for i in incidents.values()).most_common()
    degree = []
    for n in G.nodes:
        if n.startswith("i"):
            others = {m for nb in G[n] for m in G[nb] if m != n}
            degree.append({"reference": incidents[int(n[1:])].reference,
                           "title": incidents[int(n[1:])].title, "connected_cases": len(others)})
    degree.sort(key=lambda d: -d["connected_cases"])
    patterns = []
    for c in clusters:
        if len(c["identifier_types"]) >= 2:
            patterns.append(f"Cases {', '.join(c['cases'][:5])} share multiple identifier types "
                            f"({', '.join(c['identifier_types'])}).")
        if len(c["categories"]) >= 2:
            patterns.append(f"Linked cases span several categories ({', '.join(c['categories'][:3])}); the same "
                            "identifier appears under different reported scenarios.")
    for t in top:
        if t["reports"] >= 3:
            patterns.append(f"{t['type']} {t['value']} is reused across {t['reports']} reports.")
    emerging = []
    for iid, d in by_ident.items():
        recent = [i for i in d if (now - incidents[i].reported_at) <= timedelta(days=30)]
        if len(d) >= 2 and recent:
            ident = idents[iid]
            emerging.append({"type": TYPE_LABELS[ident.identifier_type], "value": ident.normalized_value,
                             "recent_reports": len(recent), "total_reports": len(d)})
    emerging.sort(key=lambda e: (-e["recent_reports"], -e["total_reports"]))
    timeline = sorted(({"date": iso(i.reported_at), "reference": i.reference, "category": i.category}
                       for iid, d in by_ident.items() if len(d) >= 2 for i in [incidents[k] for k in d]),
                      key=lambda r: r["date"])
    seen, uniq = set(), []
    for t in timeline:
        if t["reference"] not in seen:
            seen.add(t["reference"])
            uniq.append(t)
    return {"top_indicators": top[:8], "most_connected_cases": degree[:5], "clusters": clusters[:6],
            "categories": cats, "patterns": list(dict.fromkeys(patterns))[:8], "emerging": emerging[:6],
            "timeline": uniq[:20],
            "note": "Heuristic summaries over the records visible here (synthetic demo + your cases). "
                    "They are leads for review, not findings about any person."}


def case_graph_summary(incident_id, sid=None):
    """Small summary for the PDF/package: who this case connects to and through which identifiers."""
    by_ident, idents, incidents = _collect(sid)
    rows, cases = [], set()
    for iid, d in by_ident.items():
        if incident_id in d and len(d) >= 2:
            others = sorted(incidents[i].reference for i in d if i != incident_id)
            cases.update(others)
            rows.append({"identifier": f"{TYPE_LABELS[idents[iid].identifier_type]}: {idents[iid].normalized_value}",
                         "also_in": others})
    return {"connected_cases": sorted(cases), "shared_identifiers": rows,
            "note": "Connections are shared data points only; they do not prove any relationship between people."}
