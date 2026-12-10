"""Precompute the citation-network view: clusters and 2-D positions for every map paper.

The web page (/network) draws the literature as a network of papers joined by citations. The force
layout is too slow to run in a browser for ~6000 papers, so it is computed here and committed as
seed/corpus/network.json. Papers added later are placed in the browser next to their neighbours.

Method
  * Undirected citation graph over verified papers (background papers included).
  * Louvain communities (resolution 1.2, fixed seed) on the largest connected component.
  * ForceAtlas2 (networkx) started from cluster centres laid out by a spring layout of the
    cluster graph. Edges inside a community pull harder than edges between communities,
    which keeps clusters readable without hiding the bridges between them.
  * Papers outside the main component (no citation links yet) sit on an outer ring, ordered by area
    then year; the page shows them as "not yet wired in".

Cluster names are written by hand below, keyed by the cluster's most-cited paper; a cluster whose
hub is not listed gets an automatic name from its main area and hub paper.

Usage
  python scripts/corpus/network_layout.py GRAPH.json|URL [OUT.json]
  GRAPH is the output of /api/v1/graph?compact=true (default OUT: seed/corpus/network.json).
Needs networkx (build time only): pip install networkx scipy
"""
from __future__ import annotations

import collections
import json
import math
import sys
import urllib.request
from pathlib import Path

import networkx as nx
import numpy as np

RESOLUTION = 1.2
MIN_CLUSTER = 25
SEED = 7
ITERS = 250

NAMES = {  # hub paper id -> (name, one-line description)
    "shklovskii1966intelligent": ("SETI history & philosophy",
                                  "Books and essays on the cultural, historical and philosophical side of SETI."),
    "brin1983great": ("Fermi paradox",
                      "Why we see no one: colonisation, filters, zoo and rare-Earth arguments."),
    "cocconi1959searching": ("Radio SETI", "From Project Ozma to Breakthrough Listen: radio surveys and their methods."),
    "kasting1993habitable": ("Planetary technosignatures",
                             "Habitable zones, exoplanet statistics and atmospheric signs of technology."),
    "dyson1960search": ("Megastructures & waste heat",
                        "Waste heat, megastructures, Kardashev scales and infrared searches."),
    "bracewell1960communications": ("Probes & Solar-system SETI",
                                    "Bracewell probes, solar-system artifacts, 'Oumuamua and self-replicating probes."),
    "howard2004search": ("Optical SETI", "Searches for pulsed and continuous laser signals."),
    "peters2011implications": ("Societal impact (background)",
                               "Public, religious and policy responses; UAP studies are kept as background."),
    "crick1973directed": ("Early SETI theory",
                          "1960s-1970s work on how many civilisations there are and how they would signal."),
    "maccone2010statistical": ("Statistical Drake equation", "Maccone's lognormal treatment of the Drake equation."),
    "heidmann1991bioastronomy": ("Bioastronomy",
                                 "Conference proceedings, Soviet and Russian SETI, interstellar link design."),
    "crowe2008extraterrestrial": ("Plurality of worlds", "History of the extraterrestrial-life debate before SETI."),
}


def load(src: str) -> dict:
    if src.startswith("http"):
        with urllib.request.urlopen(src, timeout=120) as r:
            return json.loads(r.read().decode())
    return json.loads(Path(src).read_text(encoding="utf-8"))


def main(src: str, out: str = "seed/corpus/network.json") -> None:
    d = load(src)
    nodes, areas = d["nodes"], [a[0] for a in d["areas"]]
    n = len(nodes)
    ids = [x[0] for x in nodes]
    G = nx.Graph()
    G.add_nodes_from(range(n))
    G.add_edges_from((s, t) for s, t, _ in d["edges"] if s != t)
    indeg = collections.Counter(t for s, t, _ in d["edges"] if s != t)
    main_c = max(nx.connected_components(G), key=len)
    H = G.subgraph(main_c).copy()
    comms = sorted(nx.community.louvain_communities(H, resolution=RESOLUTION, seed=SEED), key=len, reverse=True)
    big = [c for c in comms if len(c) >= MIN_CLUSTER]
    small = set().union(*[c for c in comms if len(c) < MIN_CLUSTER]) if len(big) < len(comms) else set()
    cl = {i: k for k, c in enumerate(big) for i in c}
    # tiny communities join the cluster most of their neighbours belong to
    for i in small:
        votes = collections.Counter(cl.get(j) for j in H[i] if j in cl)
        cl[i] = votes.most_common(1)[0][0] if votes else 0
    print(f"{n} papers; main component {len(main_c)}; {len(big)} clusters; {n - len(main_c)} outside")

    # initial positions: cluster centres from a layout of the cluster graph, members around them
    CG = nx.Graph()
    for s, t in H.edges():
        a, b = cl[s], cl[t]
        if a != b:
            CG.add_edge(a, b, weight=CG.get_edge_data(a, b, {"weight": 0})["weight"] + 1)
    CG.add_nodes_from(range(len(big)))
    centre = nx.spring_layout(CG, weight="weight", seed=SEED, k=2.0)
    order = sorted(H.nodes())
    local = {v: k for k, v in enumerate(order)}
    rng = np.random.default_rng(SEED)
    sizes = collections.Counter(cl.values())
    init = np.array([np.array(centre[cl[v]]) * 40 + rng.normal(0, math.sqrt(sizes[cl[v]]) * 0.4, 2) for v in order])
    for s, t in H.edges():
        H[s][t]["w"] = 1.0 if cl[s] == cl[t] else 0.15
    fa = nx.forceatlas2_layout(H, pos={v: init[local[v]] for v in order}, weight="w", max_iter=ITERS,
                               scaling_ratio=3.0, gravity=1.0, seed=SEED)
    pos = np.array([fa[v] for v in order])
    pos -= pos.mean(0)
    r = np.percentile(np.linalg.norm(pos, axis=1), 99.5)
    pos /= r  # 99.5% of the main web inside the unit circle

    # outer ring for papers without links into the main web: by area, then year
    rest = sorted(set(range(n)) - main_c, key=lambda i: (nodes[i][4], nodes[i][3] or 0, ids[i]))
    out_pos = {}
    for k, i in enumerate(rest):
        ang = 2 * math.pi * k / max(1, len(rest)) - math.pi / 2
        rad = 1.22 + 0.10 * ((k * 0.618034) % 1.0)
        out_pos[i] = (rad * math.cos(ang), rad * math.sin(ang))

    clusters = []
    for k, c in enumerate(big):
        mem = [v for v in order if cl[v] == k]
        hub = max(mem, key=lambda v: (indeg[v], -(nodes[v][3] or 9999)))
        top_area = collections.Counter(areas[nodes[v][4]] for v in mem).most_common(3)
        years = sorted(nodes[v][3] for v in mem if nodes[v][3])
        xy = pos[[local[v] for v in mem]]
        name, desc = NAMES.get(ids[hub], (f"{d['areas'][areas.index(top_area[0][0])][1]}: around "
                                          f"{nodes[hub][2]} {nodes[hub][3]}", ""))
        clusters.append({"id": k, "name": name, "desc": desc, "hub": ids[hub], "size": len(mem),
                         "areas": [[a, m] for a, m in top_area],
                         "years": [years[len(years) // 10], years[len(years) // 2], years[9 * len(years) // 10]] if years else None,
                         "x": round(float(np.median(xy[:, 0])), 4), "y": round(float(np.median(xy[:, 1])), 4),
                         "top": [ids[v] for v in sorted(mem, key=lambda v: -indeg[v])[:8]]})
        if ids[hub] not in NAMES:
            print(f"  unnamed cluster {k} ({len(mem)}): hub {ids[hub]}")
    res = {"method": "Louvain (resolution %.1f) + ForceAtlas2 LinLog; see scripts/corpus/network_layout.py" % RESOLUTION,
           "clusters": clusters,
           "pos": {**{ids[v]: [round(float(pos[local[v], 0]), 4), round(float(pos[local[v], 1]), 4), cl[v]] for v in order},
                   **{ids[i]: [round(p[0], 4), round(p[1], 4), -1] for i, p in out_pos.items()}}}
    Path(out).write_text(json.dumps(res, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")
    print(f"wrote {out}: {len(clusters)} clusters, {len(res['pos'])} positions")
    for c in clusters:
        print(f"  {c['size']:5d}  {c['name']}")


if __name__ == "__main__":
    main(*sys.argv[1:])
