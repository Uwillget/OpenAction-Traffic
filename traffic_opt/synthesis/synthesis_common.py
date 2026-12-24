# -*- coding: utf-8 -*-
"""Shared utilities for OpenAction-Traffic benchmark synthesis (S1-S6) across multi-city real SUMO road networks."""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.sumo_env import resolve_sumo_home, run_checked, sha256_file, sumo_binary
from traffic_opt.eval_harness.global_objective import (  # noqa: E402
    OBJECTIVE_VERSION,
    compute_j_global,
    compute_optimality_score,
    global_objective_spec,
)
from traffic_opt.eval_harness.sumo_worker import evaluate_strategy  # noqa: E402

SUMO_HOME = resolve_sumo_home(None)
SUMO_EXE = sumo_binary("sumo", SUMO_HOME)
NETCONVERT = sumo_binary("netconvert", SUMO_HOME)

POOL_DIR = WORKSPACE / "traffic_opt" / "data" / "networks_pool"
CASES_ROOT = WORKSPACE / "traffic_opt" / "cases"
CONFIGS_ROOT = WORKSPACE / "traffic_opt" / "configs"
BATCH_WORK_ROOT = WORKSPACE / "traffic_opt" / "work" / "synthesis_runs"
BATCH_WORK_ROOT.mkdir(parents=True, exist_ok=True)
_STAGE_LOCK = threading.Lock()

NOOP_STRATEGY = """
def build(ctx):
    pass

class Controller:
    def __init__(self, env):
        self.env = env
    def step(self, t):
        pass
"""


def hash_u01(key: str) -> float:
    return int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:8], "big") / float(1 << 64)


def rel_ws(path: Path) -> str:
    """Return path relative to WORKSPACE (pure ASCII for traffic_opt/*, avoiding Windows non-ASCII netconvert issues)."""
    return os.path.relpath(path.resolve(), WORKSPACE)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def allocate_disjoint_seeds(case_code: str, instance_idx: int) -> dict[str, list[int]]:
    """Allocate deterministic, globally disjoint 8/8/8 seeds (range >= 100000, zero overlap with anchors)."""
    s_num = int(case_code[1:])
    base = 100_000 + s_num * 10_000 + instance_idx * 100
    return {
        "calibration": [base + i for i in range(1, 9)],
        "validation": [base + 20 + i for i in range(1, 9)],
        "heldout": [base + 40 + i for i in range(1, 9)],
    }


def _allows_passenger_el(lane_el: ET.Element) -> bool:
    alw = (lane_el.get("allow") or "").split()
    dis = (lane_el.get("disallow") or "").split()
    if alw:
        return "passenger" in alw or "all" in alw
    if dis:
        return "passenger" not in dis and "all" not in dis
    return True


def extract_clean_passenger_subnet(
    src_net: Path,
    keep_edges: list[str],
    out_net: Path,
    work_dir: Path,
    *,
    tls_nodes: list[str] | None = None,
    tls_unset: list[str] | None = None,
    preserve_connections: bool = False,
) -> dict[str, Any]:
    """Extract a real-network subnet and normalize mixed sidewalk/bike lanes into clean passenger lanes."""
    work_dir.mkdir(parents=True, exist_ok=True)
    out_net.parent.mkdir(parents=True, exist_ok=True)
    raw_sub = work_dir / "raw_subnet.net.xml"
    src_rel = rel_ws(src_net)
    if not src_rel.isascii():
        staged_dir = BATCH_WORK_ROOT / "_staged_nets"
        staged_dir.mkdir(parents=True, exist_ok=True)
        staged_src = staged_dir / f"{src_net.stem}_{src_net.stat().st_size}.net.xml"
        with _STAGE_LOCK:
            if not staged_src.is_file() or staged_src.stat().st_size != src_net.stat().st_size:
                tmp_src = staged_dir / f"{staged_src.name}.tmp.{os.getpid()}"
                shutil.copy2(src_net, tmp_src)
                tmp_src.replace(staged_src)
        src_rel = rel_ws(staged_src)
    cmd_extract = [
        str(NETCONVERT),
        "-s", src_rel,
        "--keep-edges.explicit", ",".join(sorted(set(keep_edges))),
        "--no-turnarounds", "true",
        "--no-warnings", "true",
        "-o", rel_ws(raw_sub),
    ]
    run_checked(cmd_extract, cwd=WORKSPACE, log_path=work_dir / "netconvert_extract.log")

    raw_root = ET.parse(raw_sub).getroot()
    has_non_pass = False
    edge_pass_lanes: dict[str, list[dict[str, str]]] = {}
    for e in raw_root.findall("edge"):
        eid = e.get("id", "")
        if not eid or eid.startswith(":") or e.get("function") == "internal":
            continue
        lanes = sorted(e.findall("lane"), key=lambda x: int(x.get("index", "0")))
        pl = [l for l in lanes if _allows_passenger_el(l)]
        if len(pl) != len(lanes):
            has_non_pass = True
        edge_pass_lanes[eid] = [dict(l.attrib) for l in pl]

    plain_prefix = work_dir / "plain"
    run_checked(
        [
            str(NETCONVERT),
            "-s", "raw_subnet.net.xml",
            "--plain-output-prefix", "plain",
            "--no-turnarounds", "true",
            "--no-warnings", "true",
        ],
        cwd=work_dir,
        log_path=work_dir / "netconvert_plain.log",
    )

    nod_p = Path(str(plain_prefix) + ".nod.xml")
    edg_p = Path(str(plain_prefix) + ".edg.xml")
    con_p = Path(str(plain_prefix) + ".con.xml")

    # Clean edge lanes so every lane 0..N-1 is passenger-drivable (no sidewalk/bus-only offsets)
    edg_tree = ET.parse(edg_p)
    edg_root = edg_tree.getroot()
    for e in list(edg_root.findall("edge")):
        eid = e.get("id", "")
        pl = edge_pass_lanes.get(eid)
        if not pl:
            edg_root.remove(e)
            continue
        e.set("numLanes", str(len(pl)))
        # Remove any disallow/allow on edge level that blocks passenger/custom1/custom2
        for attr in ("allow", "disallow"):
            if attr in e.attrib:
                del e.attrib[attr]
        # Remove child <lane> tags (sidewalks/bike/bus restrictions) and keep uniform passenger speed
        speeds = [float(l.get("speed", "13.89")) for l in pl if l.get("speed")]
        if speeds:
            e.set("speed", f"{max(speeds):.2f}")
        for ch in list(e.findall("lane")):
            e.remove(ch)
    edg_tree.write(edg_p, encoding="utf-8", xml_declaration=True)

    # Clean node types so non-TLS nodes don't keep stale TLS logic unless explicitly requested
    nod_tree = ET.parse(nod_p)
    nod_root = nod_tree.getroot()
    tls_set_s = set(tls_nodes or [])
    tls_unset_s = set(tls_unset or [])
    for n in nod_root.findall("node"):
        nid = n.get("id", "")
        if nid in tls_set_s:
            n.set("type", "traffic_light")
        elif nid in tls_unset_s or (tls_nodes is not None and nid not in tls_set_s and n.get("type") == "traffic_light"):
            n.set("type", "priority")
    nod_tree.write(nod_p, encoding="utf-8", xml_declaration=True)

    cmd_build = [
        str(NETCONVERT),
        "-n", rel_ws(nod_p),
        "-e", rel_ws(edg_p),
        "--no-turnarounds", "true",
        "--no-warnings", "true",
        "-o", rel_ws(out_net),
    ]
    if preserve_connections and (not has_non_pass) and con_p.is_file():
        cmd_build.extend(["-x", rel_ws(con_p)])
    # Note: tls_nodes already have type='traffic_light' written in plain.nod.xml;
    # passing --tls.set on top of type='traffic_light' causes a SUMO 1.29 netconvert access violation.
    run_checked(cmd_build, cwd=WORKSPACE, log_path=work_dir / "netconvert_clean.log")

    # Read back edge metadata from compiled network
    out_root = ET.parse(out_net).getroot()
    edges_meta: dict[str, dict[str, Any]] = {}
    for e in out_root.findall("edge"):
        eid = e.get("id", "")
        if not eid or eid.startswith(":") or e.get("function") == "internal":
            continue
        lanes = sorted(e.findall("lane"), key=lambda x: int(x.get("index", "0")))
        edges_meta[eid] = {
            "from": e.get("from", ""),
            "to": e.get("to", ""),
            "lanes": len(lanes),
            "length": round(max(float(l.get("length", "0")) for l in lanes), 2),
            "speed": round(max(float(l.get("speed", "13.89")) for l in lanes), 2),
        }
    return {
        "had_non_passenger_lanes": has_non_pass,
        "edges": edges_meta,
        "plain_prefix": str(plain_prefix),
    }


def check_route_connectivity(net_path: Path, routes: list[list[str]]) -> tuple[bool, list[str]]:
    """Verify that every consecutive edge pair in every route has at least one SUMO connection."""
    root = ET.parse(net_path).getroot()
    conn_pairs: set[tuple[str, str]] = set()
    for c in root.findall("connection"):
        fe, te = c.get("from", ""), c.get("to", "")
        if fe and te and not fe.startswith(":"):
            conn_pairs.add((fe, te))
    missing: list[str] = []
    for rt in routes:
        for a, b in zip(rt, rt[1:]):
            if (a, b) not in conn_pairs:
                missing.append(f"{a} -> {b}")
    return (len(missing) == 0), sorted(set(missing))


def build_2phase_tll_xml(
    net_path: Path,
    jid: str,
    main_in_edges: set[str],
    g_main: int,
    g_cross: int,
    pid: str,
    yellow: int = 3,
    all_red: int = 2,
    offset: int = 0,
) -> list[str]:
    root = ET.parse(net_path).getroot()
    links: dict[int, str] = {}
    for c in root.findall("connection"):
        if c.get("tl") == jid and not (c.get("from") or "").startswith(":"):
            links[int(c.get("linkIndex"))] = c.get("from", "")
    if not links:
        raise ValueError(f"No TLS connections found for junction {jid} in {net_path}")
    n = max(links) + 1
    st_m = "".join("G" if links.get(i) in main_in_edges else "r" for i in range(n))
    st_c = "".join("G" if (i in links and links.get(i) not in main_in_edges) else "r" for i in range(n))
    ym = "".join("y" if ch == "G" else "r" for ch in st_m)
    yc = "".join("y" if ch == "G" else "r" for ch in st_c)
    ar = "r" * n
    return [
        f'    <tlLogic id="{jid}" type="static" programID="{pid}" offset="{int(offset)}">',
        f'        <phase duration="{int(g_main)}" state="{st_m}"/>',
        f'        <phase duration="{int(yellow)}" state="{ym}"/>',
        f'        <phase duration="{int(all_red)}" state="{ar}"/>',
        f'        <phase duration="{int(g_cross)}" state="{st_c}"/>',
        f'        <phase duration="{int(yellow)}" state="{yc}"/>',
        f'        <phase duration="{int(all_red)}" state="{ar}"/>',
        "    </tlLogic>",
    ]


def build_4phase_tll_xml(
    net_path: Path,
    jid: str,
    ew_edges: set[str],
    ns_edges: set[str],
    phase_order: list[str],
    splits: dict[str, int],
    pid: str,
    *,
    yellow: int = 3,
    all_red: int = 2,
    offset: int = 0,
    var_lane_info: dict[str, Any] | None = None,
) -> list[str]:
    """Build a 4-phase protected tlLogic XML snippet aligned with compiled linkIndex bindings."""
    root = ET.parse(net_path).getroot()
    links: dict[int, tuple[str, int, str]] = {}
    for c in root.findall("connection"):
        if c.get("tl") == jid and not (c.get("from") or "").startswith(":"):
            links[int(c.get("linkIndex"))] = (
                c.get("from", ""),
                int(c.get("fromLane", "0")),
                (c.get("dir") or "").lower(),
            )
    if not links:
        raise ValueError(f"No TLS connections found for junction {jid} in {net_path}")
    n = max(links) + 1
    ar = "r" * n

    var_edges = set(var_lane_info.get("edges", [])) if var_lane_info else set()
    var_idx_map = var_lane_info.get("lane_index_by_edge", {}) if var_lane_info else {}
    var_left = bool(var_lane_info.get("var_left", False)) if var_lane_info else False
    var_thru = bool(var_lane_info.get("var_thru", False)) if var_lane_info else False

    def phase_state(grp: str) -> str:
        chars = []
        for i in range(n):
            if i not in links:
                chars.append("r")
                continue
            fe, fl, d = links[i]
            is_ew = fe in ew_edges
            is_ns = fe in ns_edges
            if var_lane_info and fe in var_edges and fl == int(var_idx_map[fe]):
                if grp == "NS_L" and d == "l" and var_left:
                    chars.append("G")
                elif grp == "NS_SR" and d in ("s", "r") and var_thru:
                    chars.append("G")
                else:
                    chars.append("r")
                continue
            if grp == "EW_L" and is_ew and d == "l":
                chars.append("G")
            elif grp == "EW_SR" and is_ew and d in ("s", "r"):
                chars.append("G")
            elif grp == "NS_L" and is_ns and d == "l":
                chars.append("G")
            elif grp == "NS_SR" and is_ns and d in ("s", "r"):
                chars.append("G")
            else:
                chars.append("r")
        return "".join(chars)

    lines = [f'    <tlLogic id="{jid}" type="static" programID="{pid}" offset="{int(offset)}">']
    for grp in phase_order:
        g = phase_state(grp)
        y = "".join("y" if ch == "G" else "r" for ch in g)
        lines.append(f'        <phase duration="{int(splits[grp])}" state="{g}"/>')
        lines.append(f'        <phase duration="{int(yellow)}" state="{y}"/>')
        lines.append(f'        <phase duration="{int(all_red)}" state="{ar}"/>')
    lines.append("    </tlLogic>")
    return lines


def write_routes_from_specs(
    specs: list[dict[str, Any]],
    out_path: Path,
    *,
    vtypes: list[dict[str, str]] | None = None,
    demand_scale: float = 1.0,
    salt: str = "demand",
) -> dict[str, Any]:
    """Generate deterministic vehicles from flow specs (with optional nested thinning or uniform scaling)."""
    root = ET.Element("routes")
    default_vt_attrs = {
        "length": "4.8",
        "accel": "2.6",
        "decel": "4.5",
        "sigma": "0.5",
        "maxSpeed": "16.67",
    }
    if vtypes:
        for vt in vtypes:
            merged = {**default_vt_attrs, **vt}
            ET.SubElement(root, "vType", merged)
        default_vtype_id = None
    else:
        ET.SubElement(root, "vType", {"id": "car_pass", "vClass": "passenger", **default_vt_attrs})
        default_vtype_id = "car_pass"
    all_vehs: list[tuple[float, str, ET.Element]] = []
    for sp in specs:
        t0, t1 = float(sp["begin"]), float(sp["end"])
        rate = float(sp["rate_vph"]) * float(demand_scale)
        n = int(round(rate * (t1 - t0) / 3600.0))
        if n <= 0:
            continue
        step = (t1 - t0) / n
        prefix = str(sp["id"])
        edges = str(sp["edges"])
        vtype = sp.get("type") or default_vtype_id
        for k in range(n):
            dep = round(t0 + (k + 0.5) * step, 2)
            vid = f"{prefix}_{k:04d}"
            attrs = {"id": vid, "depart": f"{dep:.2f}", "departLane": "best", "departSpeed": "max"}
            if vtype:
                attrs["type"] = str(vtype)
            el = ET.Element("vehicle", attrs)
            ET.SubElement(el, "route", {"edges": edges})
            all_vehs.append((dep, vid, el))
    all_vehs.sort(key=lambda x: (x[0], x[1]))
    for _, _, el in all_vehs:
        root.append(el)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    ET.ElementTree(root).write(out_path, encoding="utf-8", xml_declaration=True)
    return {"vehicle_count": len(all_vehs), "sha256": sha256_file(out_path)}


def _eval_single_seed_retry(
    case_code: str,
    code_text: str,
    seed: int,
    work_dir: Path,
    case_dir: Path,
    attempts: int = 3,
) -> dict[str, Any]:
    last: dict[str, Any] = {"status": "FAILED", "errors": ["no attempt"]}
    for k in range(attempts):
        if k > 0:
            time.sleep(0.6 * k)
        try:
            r = evaluate_strategy(case_code, code_text, int(seed), work_dir / f"s_{seed}" / f"try{k}", case_dir)
        except Exception as exc:
            r = {"status": "FAILED", "errors": [str(exc)]}
        if r.get("status") == "SIMULATED" and isinstance(r.get("metrics"), dict) and r["metrics"]:
            return r
        last = r
        msg = " ".join(str(e) for e in (r.get("errors") or [])).lower()
        if not any(tok in msg for tok in (
            "address already in use", "unable to create listening socket", "connection refused",
            "connection closed", "could not connect to traci", "failed to start",
        )):
            return r
    return last


def bounded_rate(value: Any, default: float, lo: float = 0.55, hi: float = 1.65) -> float:
    """Clamp an LLM-proposed flow rate into a physically sane band around the geometry-derived default."""
    try:
        v = float(value)
    except Exception:
        return float(default)
    if v <= 0:
        return float(default)
    return max(float(default) * lo, min(float(default) * hi, v))


def resolve_node_tls_ids(net_path: Path) -> dict[str, str]:
    """Map junction node id -> controlled tlLogic id from a compiled SUMO network."""
    root = ET.parse(net_path).getroot()
    edge_to_node: dict[str, str] = {}
    for e in root.findall("edge"):
        eid = e.get("id", "")
        if eid and not eid.startswith(":") and e.get("function") != "internal":
            edge_to_node[eid] = e.get("to", "")
    mapping: dict[str, str] = {}
    for c in root.findall("connection"):
        tl = c.get("tl")
        if tl:
            node = edge_to_node.get(c.get("from", ""))
            if node:
                mapping[node] = tl
    return mapping


def eval_strategy_on_seeds(
    case_code: str,
    code_text: str,
    seeds: list[int],
    work_dir: Path,
    case_dir: Path,
    thresholds: dict[str, Any],
    max_workers: int = 4,
) -> dict[str, Any]:
    """Evaluate strategy.py across seeds using sumo_worker directly (100% consistent with harness)."""
    with ThreadPoolExecutor(max_workers=min(max_workers, max(1, len(seeds)))) as ex:
        futs = {
            ex.submit(_eval_single_seed_retry, case_code, code_text, int(sd), work_dir, case_dir): int(sd)
            for sd in seeds
        }
        by_sd = {futs[f]: f.result() for f in as_completed(futs)}
    rows = [by_sd[int(sd)] for sd in seeds]
    if any(r.get("status") != "SIMULATED" or not (r.get("metrics") or {}) for r in rows):
        errs = [r.get("errors") for r in rows if r.get("status") != "SIMULATED" or not (r.get("metrics") or {})]
        return {"status": "FAILED", "errors": errs[:3]}

    mkeys = list(rows[0]["metrics"].keys())
    out: dict[str, Any] = {"status": "SIMULATED"}
    plain_m: dict[str, float] = {}
    for k in mkeys:
        mv = statistics.fmean(float(r["metrics"][k]) for r in rows)
        out[f"{k}_mean"] = round(mv, 4)
        plain_m[k] = mv
    saf = {
        k: sum(int(r["safety"][k]) for r in rows)
        for k in ("teleports", "collisions", "emergency_stops", "emergency_braking")
    }
    out["safety"] = saf
    jg = compute_j_global(case_code, plain_m, saf, thresholds, n_seeds=len(seeds))
    out["j_global"] = jg["j_global"]
    out["j_global_breakdown"] = jg
    checks = {"safety_zero": all(v == 0 for v in saf.values())}
    for tk, tv in thresholds.items():
        tv_f = float(tv)
        if tk.startswith("max_"):
            mk = tk[4:]
            if mk in plain_m:
                checks[f"{mk} <= {tv_f}"] = plain_m[mk] <= tv_f
        elif tk.startswith("min_"):
            mk = tk[4:]
            if mk in plain_m:
                checks[f"{mk} >= {tv_f}"] = plain_m[mk] >= tv_f
    out["thresholds_pass"] = all(checks.values())
    out["threshold_checks"] = checks
    return out


def cleanup_dir(path: Path) -> None:
    if path.exists():
        shutil.rmtree(path, ignore_errors=True)
