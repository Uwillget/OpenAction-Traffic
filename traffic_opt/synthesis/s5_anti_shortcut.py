# -*- coding: utf-8 -*-
"""Four-dimensional pure-signal anti-shortcut verifier and demand calibrator for S5 (Tidal Variable-Lane) cases."""
from __future__ import annotations

import json
import math
import random
import re
import statistics
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE))

from traffic_opt.eval_harness.global_objective import (
    compute_j_global,
    compute_optimality_score,
    global_objective_spec,
)
from traffic_opt.eval_harness.sumo_worker import evaluate_strategy


def augment_s5_demand(
    orig_rou: Path,
    out_rou: Path,
    am_l_mult: float,
    pm_s_mult: float,
    ew_mult: float,
    seed: int,
) -> None:
    root = ET.parse(orig_rou).getroot()
    vtypes = [ET.tostring(vt, encoding="unicode").strip() for vt in root.findall("vType")]
    by_pref: dict[str, list[tuple[float, str, str, str, str, str]]] = defaultdict(list)

    for veh in root.findall("vehicle"):
        vid = veh.get("id", "")
        dep = float(veh.get("depart", "0"))
        vtype = veh.get("type", "car")
        dlane = veh.get("departLane", "best")
        dspd = veh.get("departSpeed", "max")
        edges = veh.find("route").get("edges", "")
        pref = "_".join(vid.split("_")[:-1])
        by_pref[pref].append((dep, vid, vtype, dlane, dspd, edges))

    rng = random.Random(seed)
    final_rows: list[tuple[float, str, str, str, str, str]] = []
    seen_ids: set[str] = set()

    for pref, rows in sorted(by_pref.items()):
        if pref in ("am_nb_l", "am_sb_l"):
            mult = am_l_mult
        elif pref in ("pm_nb_s", "pm_sb_s"):
            mult = pm_s_mult
        elif pref.startswith(("am_eb_", "am_wb_", "pm_eb_", "pm_wb_")) and not pref.endswith("_r"):
            mult = ew_mult
        else:
            mult = 1.0

        if mult < 1.0 and rows:
            n_keep = max(1, int(round(len(rows) * mult)))
            idxs = sorted(rng.sample(range(len(rows)), n_keep))
            for i in idxs:
                r = rows[i]
                vid = r[1]
                while vid in seen_ids:
                    vid += "a"
                seen_ids.add(vid)
                final_rows.append((r[0], vid, r[2], r[3], r[4], r[5]))
        else:
            for r in rows:
                vid = r[1]
                while vid in seen_ids:
                    vid += "a"
                seen_ids.add(vid)
                final_rows.append((r[0], vid, r[2], r[3], r[4], r[5]))
            if mult > 1.0 and rows:
                t_min = min(r[0] for r in rows)
                t_max = max(r[0] for r in rows)
                n_extra = int(round(len(rows) * (mult - 1.0)))
                _, _, vtype, dlane, dspd, edges = rows[0]
                for k in range(n_extra):
                    u = (k + rng.random()) / max(1, n_extra)
                    dep = t_min + u * (t_max - t_min)
                    cid = f"{pref}_x{k:04d}"
                    while cid in seen_ids:
                        cid += "a"
                    seen_ids.add(cid)
                    final_rows.append((dep, cid, vtype, dlane, dspd, edges))

    final_rows.sort(key=lambda x: x[0])
    assert len({r[1] for r in final_rows}) == len(final_rows), "Duplicate vehicle ID detected!"
    lines = ["<routes>"] + [f"    {vt}" for vt in vtypes]
    for dep, vid, vtype, dlane, dspd, edges in final_rows:
        lines.append(
            f'    <vehicle id="{vid}" type="{vtype}" depart="{dep:.2f}" '
            f'departLane="{dlane}" departSpeed="{dspd}"><route edges="{edges}"/></vehicle>'
        )
    lines.append("</routes>\n")
    out_rou.write_text("\n".join(lines), encoding="utf-8")


def patch_sstar_all_splits(
    ref_code: str,
    am_sp: tuple[int, int, int, int],
    pm_sp: tuple[int, int, int, int],
) -> str:
    clr_sp = tuple(int(round((a + b) / 2.0)) for a, b in zip(am_sp, pm_sp))
    # Adjust clr_sp[1] so sum matches sum(am_sp)
    diff = sum(am_sp) - sum(clr_sp)
    clr_sp = (clr_sp[0], clr_sp[1] + diff, clr_sp[2], clr_sp[3])

    if 'build_prog("prog_pm"' in ref_code or "build_prog('prog_pm'" in ref_code:
        out = re.sub(r'build_prog\((["\'])prog_pm\1,\s*\([^)]+\)', f'build_prog("prog_pm", {pm_sp}', ref_code)
        out = re.sub(r'build_prog\((["\'])prog_clear\1,\s*\([^)]+\)', f'build_prog("prog_clear", {clr_sp}', out)
        out = re.sub(r'build_prog\((["\'])prog_am\1,\s*\([^)]+\)', f'build_prog("prog_am", {am_sp}', out)
        return out

    # XML literal form (lingang_mec97_varlane_002)
    m = re.search(r"ctx\.write_text\(\"tll\.xml\",\s*'(<additional>.*?</additional>)'\)", ref_code, flags=re.S)
    if not m:
        return ref_code
    xml_raw = m.group(1).replace("\\n", "\n")
    root = ET.fromstring(xml_raw)
    sp_map = {"prog_pm": pm_sp, "prog_clear": clr_sp, "prog_am": am_sp}
    for tl in root.findall("tlLogic"):
        pid = tl.get("programID")
        if pid in sp_map:
            phs = tl.findall("phase")
            for idx, dur in zip((0, 3, 6, 9), sp_map[pid]):
                phs[idx].set("duration", str(dur))
    new_xml = ET.tostring(root, encoding="unicode").replace("\n", "\\n")
    return ref_code[: m.start(1)] + new_xml + ref_code[m.end(1) :]


def make_sig_only_static(cdir: Path, splits: tuple[int, int, int, int]) -> str:
    st_tll = (cdir / "artifacts" / "starting.tll.xml").read_text(encoding="utf-8")
    root = ET.fromstring(st_tll)
    base = root.findall("tlLogic")[0]
    prog = ET.fromstring(ET.tostring(base))
    prog.set("programID", "prog_am")
    phs = prog.findall("phase")
    for idx, dur in zip((0, 3, 6, 9), splits):
        phs[idx].set("duration", str(dur))
    out = ET.Element("additional")
    out.append(prog)
    tll_xml = ET.tostring(out, encoding="unicode")
    return f"def build(ctx):\n    ctx.write_text('tll.xml', {tll_xml!r})\n"


def make_sig_only_2prog(
    cdir: Path,
    am_splits: tuple[int, int, int, int],
    pm_splits: tuple[int, int, int, int],
    t_sw: int = 1800,
) -> str:
    cfg = json.loads((cdir / "frozen_config.json").read_text(encoding="utf-8"))
    tls_id = str(cfg.get("tls_id") or cfg["junction_id"])
    st_tll = (cdir / "artifacts" / "starting.tll.xml").read_text(encoding="utf-8")
    root = ET.fromstring(st_tll)
    base = root.findall("tlLogic")[0]
    am = ET.fromstring(ET.tostring(base))
    am.set("programID", "prog_am")
    for idx, dur in zip((0, 3, 6, 9), am_splits):
        am.findall("phase")[idx].set("duration", str(dur))
    pm = ET.fromstring(ET.tostring(base))
    pm.set("programID", "prog_pm")
    for idx, dur in zip((0, 3, 6, 9), pm_splits):
        pm.findall("phase")[idx].set("duration", str(dur))
    out = ET.Element("additional")
    out.append(pm)
    out.append(am)
    tll_xml = ET.tostring(out, encoding="unicode")
    return f"""def build(ctx):
    ctx.write_text("tll.xml", {tll_xml!r})

class Controller:
    def __init__(self, env):
        self.env = env
        self.sw = False
    def step(self, t):
        if self.sw or t < {t_sw}:
            return
        st = self.env.get_signal_state({tls_id!r})
        if st and all(c.lower() == "r" for c in st):
            ph = self.env.get_signal_phase({tls_id!r})
            self.env.set_signal_program({tls_id!r}, "prog_pm", start_phase=(ph + 1) % 12)
            self.sw = True
"""


def eval_parallel(cdir: Path, code: str, seeds: list[int], tmp: Path, workers: int = 4) -> dict[str, Any]:
    with ThreadPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(lambda sd: evaluate_strategy("S5", code, int(sd), tmp / f"s_{sd}", case_dir=cdir), seeds))
    if any(r.get("status") != "SIMULATED" for r in rows):
        return {"status": "REJECTED", "rows": rows}
    mkeys = list(rows[0]["metrics"].keys())
    means = {k: statistics.fmean(float(r["metrics"][k]) for r in rows) for k in mkeys}
    saf = {k: sum(int(r["safety"][k]) for r in rows) for k in ("teleports", "collisions", "emergency_stops", "emergency_braking")}
    return {"status": "SIMULATED", "metrics": means, "safety": saf, "n_seeds": len(rows)}


def summarize(res: dict[str, Any], th: dict[str, Any], s_star_jg: float | None = None) -> dict[str, Any]:
    m, saf, n = res["metrics"], res["safety"], res["n_seeds"]
    jg = compute_j_global("S5", m, saf, th, n_seeds=n)
    saf_ok = all(v == 0 for v in saf.values())
    checks = {
        "safety_zero": saf_ok,
        f"cohort_travel_time <= {th['max_cohort_travel_time']}": m["cohort_travel_time"] <= float(th["max_cohort_travel_time"]),
        f"arrival_ratio >= {th['min_arrival_ratio']}": m["arrival_ratio"] >= float(th["min_arrival_ratio"]),
        f"ew_travel_time <= {th['max_ew_travel_time']}": m["ew_travel_time"] <= float(th["max_ew_travel_time"]),
    }
    passed = all(checks.values())
    out = {
        "cohort_travel_time_mean": round(m["cohort_travel_time"], 6),
        "am_travel_time_mean": round(m["am_travel_time"], 6),
        "pm_travel_time_mean": round(m["pm_travel_time"], 6),
        "ew_travel_time_mean": round(m["ew_travel_time"], 6),
        "arrival_ratio_mean": round(m["arrival_ratio"], 6),
        "safety": saf,
        "safety_total": sum(saf.values()),
        "j_global": jg["j_global"],
        "j_global_breakdown": jg,
        "thresholds_pass": passed,
        "pass": passed,
        "threshold_checks": checks,
    }
    if s_star_jg is not None:
        sc_v = compute_optimality_score(jg["j_global"], s_star_jg, valid=True)
        out["optimality_score"] = sc_v
        out["score"] = sc_v
    return out


def build_adversaries(cdir: Path, tot_g: int) -> list[tuple[str, str]]:
    """Build 14 full-4D pure-signal-only adversaries (static + 2-program, NO variable-lane flip)."""
    def _norm(a: int, b: int, c: int, d: int) -> tuple[int, int, int, int]:
        # Scale proportionally to match tot_g (usually 90)
        s = a + b + c + d
        if s == tot_g:
            return (a, b, c, d)
        return (a, b + (tot_g - s), c, d)

    advs: list[tuple[str, str]] = []
    # Static 1-program adversaries (including the exact C00 EW_SR=24-30s patterns!)
    for name, sp in [
        ("stat_14_32_14_30", _norm(14, 32, 14, 30)),
        ("stat_16_34_12_28", _norm(16, 34, 12, 28)),
        ("stat_20_34_12_24", _norm(20, 34, 12, 24)),
        ("stat_24_30_12_24", _norm(24, 30, 12, 24)),
        ("stat_14_42_10_24", _norm(14, 42, 10, 24)),
    ]:
        advs.append((name, make_sig_only_static(cdir, sp)))

    # Dynamic 2-program (AM -> PM) full-4D adversaries (NO lane flip!)
    for name, am_sp, pm_sp in [
        ("2p_am34_pm42_ew24", _norm(34, 20, 12, 24), _norm(12, 42, 12, 24)),
        ("2p_am38_pm44_ew22", _norm(38, 18, 12, 22), _norm(12, 44, 12, 22)),
        ("2p_am42_pm42_ew22", _norm(42, 14, 12, 22), _norm(14, 42, 12, 22)),
        ("2p_am36_pm40_ew26", _norm(36, 16, 12, 26), _norm(12, 40, 12, 26)),
        ("2p_am34_pm36_ew30", _norm(34, 14, 12, 30), _norm(12, 36, 12, 30)),
        ("2p_am40_pm46_ew20", _norm(40, 18, 12, 20), _norm(12, 46, 12, 20)),
        ("2p_am44_pm48_ew18", _norm(44, 16, 12, 18), _norm(12, 48, 12, 18)),
        ("2p_am38_pm46_ew18_10", _norm(38, 22, 10, 20), _norm(10, 48, 10, 22)),
        ("2p_am36_pm44_ew24_10", _norm(36, 20, 10, 24), _norm(10, 46, 10, 24)),
    ]:
        advs.append((name, make_sig_only_2prog(cdir, am_sp, pm_sp, 1800)))
    return advs


def check_and_harden_case(cid: str, force_harden: bool = False) -> None:
    cdir = (WORKSPACE / "traffic_opt" / "cases" / cid).resolve()
    rou_p = cdir / "artifacts" / "demand_qcrit.rou.xml"
    orig_bytes = rou_p.read_bytes()
    cfg_p = cdir / "frozen_config.json"
    hs_p = cdir / "heldout_summary.json"
    ref_p = cdir / "reference_strategy.py"
    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    hs = json.loads(hs_p.read_text(encoding="utf-8"))
    orig_ref = ref_p.read_text(encoding="utf-8")

    st_phs = ET.fromstring((cdir / "artifacts" / "starting.tll.xml").read_text(encoding="utf-8")).findall("tlLogic")[0].findall("phase")
    tot_g = sum(int(float(st_phs[i].get("duration"))) for i in (0, 3, 6, 9))
    cal_seeds = [int(s) for s in cfg["seeds"]["calibration"]]
    val_seeds = [int(s) for s in cfg["seeds"]["validation"]]
    h_seeds = [int(s) for s in cfg["seeds"]["heldout"]]
    advs = build_adversaries(cdir, tot_g)

    def _run_adv_suite(th: dict[str, Any], s_jg: float, td_sub: Path) -> tuple[float, bool, dict[str, Any], str]:
        best_sc, best_pass, best_blk, best_tag = -1.0, False, {}, ""
        for ai, (aname, acode) in enumerate(advs):
            rs = eval_parallel(cdir, acode, h_seeds, td_sub / f"adv_{ai}")
            if rs["status"] != "SIMULATED":
                continue
            sb = summarize(rs, th, s_star_jg=s_jg)
            if sb["optimality_score"] > best_sc:
                best_sc = sb["optimality_score"]
                best_pass = sb["thresholds_pass"]
                best_blk = sb
                best_tag = aname
        return best_sc, best_pass, best_blk, best_tag

    # First check current pristine state against ALL 14 full-4D adversaries!
    with tempfile.TemporaryDirectory() as td:
        td_p = Path(td)
        if not force_harden:
            s_jg0 = float(hs["s_star_heldout"]["j_global"])
            b_sc, b_pass, b_blk, b_tag = _run_adv_suite(cfg["thresholds"], s_jg0, td_p / "init_adv")
            print(
                f"[{cid}] CURRENT | S*={s_jg0:.4f} ew={hs['s_star_heldout']['ew_travel_time_mean']:.1f} "
                f"| Full4DSigMax14={b_sc:.4f} (pass={b_pass}) [{b_tag}]",
                flush=True,
            )
            if (not b_pass) and b_sc <= 0.60:
                hs["anti_shortcut_checks"] = {"signal_only_full4d_14adv_best_heldout": b_blk, "worst_adv": b_tag}
                hs_p.write_text(json.dumps(hs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                print(f"  ==> ALREADY IMMUNE [{cid}] (<= 0.60, FAIL)!", flush=True)
                return

        # Need full-4D S* re-optimization + demand hardening!
        orig_copy = td_p / "orig_demand.rou.xml"
        orig_copy.write_bytes(orig_bytes)

        # Candidate S* (am_sp, pm_sp) with well-balanced EW_L/EW_SR
        def _n(a, b, c, d):
            return (a, b + (tot_g - (a + b + c + d)), c, d)

        sstar_grid = [
            (_n(30, 22, 12, 26), _n(16, 36, 12, 26)),
            (_n(32, 22, 12, 24), _n(16, 38, 12, 24)),
            (_n(34, 22, 12, 22), _n(16, 40, 12, 22)),
            (_n(36, 22, 12, 20), _n(16, 42, 12, 20)),
            (_n(32, 26, 14, 18), _n(18, 40, 14, 18)),
        ]
        # Multiplier schedule: boost PM through & AM left so unflipped through lanes saturate under ANY 4D pure-signal split
        mult_schedule = [
            (1.20, 1.90, 1.00),
            (1.30, 2.50, 1.00),
            (1.35, 3.00, 1.00),
            (1.40, 3.55, 1.00),
            (1.45, 4.10, 1.00),
        ]

        chosen = None
        try:
            for mi, (am_m, pm_m, ew_m) in enumerate(mult_schedule):
                augment_s5_demand(orig_copy, rou_p, am_m, pm_m, ew_m, seed=h_seeds[0] + mi * 97 + 13)
                # Find best 0-safety S* over sstar_grid
                best_sstar = None
                for si, (am_sp, pm_sp) in enumerate(sstar_grid):
                    cand_ref = patch_sstar_all_splits(orig_ref, am_sp, pm_sp)
                    rh = eval_parallel(cdir, cand_ref, h_seeds, td_p / f"m{mi}_s{si}_h")
                    if rh["status"] != "SIMULATED" or sum(rh["safety"].values()) > 0:
                        continue
                    mh = rh["metrics"]
                    if mh["arrival_ratio"] < 0.99:
                        continue
                    obj = 0.72 * mh["cohort_travel_time"] + 0.28 * mh["ew_travel_time"]
                    if best_sstar is None or obj < best_sstar[0]:
                        best_sstar = (obj, am_sp, pm_sp, cand_ref, rh)
                if best_sstar is None:
                    print(f"  [{cid}] mult=({am_m},{pm_m},{ew_m}) no safe arr>=0.99 S*", flush=True)
                    continue

                _, am_sp, pm_sp, cand_ref, r_h = best_sstar
                r_c = eval_parallel(cdir, cand_ref, cal_seeds, td_p / f"m{mi}_c")
                r_v = eval_parallel(cdir, cand_ref, val_seeds, td_p / f"m{mi}_v")
                if sum(r_c["safety"].values()) > 0 or sum(r_v["safety"].values()) > 0:
                    print(f"  [{cid}] mult=({am_m},{pm_m},{ew_m}) S* cal/val unsafe", flush=True)
                    continue

                mc, mv, mh = r_c["metrics"], r_v["metrics"], r_h["metrics"]
                th = dict(cfg["thresholds"])
                th["max_cohort_travel_time"] = float(math.ceil(max(mc["cohort_travel_time"], mv["cohort_travel_time"], mh["cohort_travel_time"]) * 1.05 + 2.0))
                th["max_ew_travel_time"] = float(math.ceil(max(mc["ew_travel_time"], mv["ew_travel_time"], mh["ew_travel_time"]) * 1.05 + 2.0))
                th["min_arrival_ratio"] = 0.99
                s_h_blk = summarize(r_h, th)
                s_jg = s_h_blk["j_global"]

                b_sc, b_pass, b_blk, b_tag = _run_adv_suite(th, s_jg, td_p / f"m{mi}_adv")
                print(
                    f"  [{cid}] mult=({am_m},{pm_m},{ew_m}) am={am_sp} pm={pm_sp} "
                    f"| S* Jg={s_jg:.4f} coh={mh['cohort_travel_time']:.1f}/{th['max_cohort_travel_time']} "
                    f"ew={mh['ew_travel_time']:.1f}/{th['max_ew_travel_time']} arr={mh['arrival_ratio']:.4f} "
                    f"| Full4DSigMax14={b_sc:.4f} (pass={b_pass}) [{b_tag}]",
                    flush=True,
                )
                if (not b_pass) and b_sc <= 0.60 and s_h_blk["thresholds_pass"]:
                    chosen = (am_m, pm_m, ew_m, am_sp, pm_sp, cand_ref, th, r_c, r_v, r_h, b_blk, b_tag)
                    break

            if chosen is None:
                raise RuntimeError(f"Could not lock full-4D anti-shortcut for {cid}")

            am_m, pm_m, ew_m, am_sp, pm_sp, cand_ref, th, r_c, r_v, r_h, b_blk, b_tag = chosen
            ref_p.write_text(cand_ref, encoding="utf-8")
            s_cal_blk = summarize(r_c, th)
            s_val_blk = summarize(r_v, th)
            s_h_blk = summarize(r_h, th)
            s_jg = s_h_blk["j_global"]
            sc_jg = s_cal_blk["j_global"]

            # Re-evaluate S0_comp, S0_dom, S0_param (also update S0_comp starting.tll.xml if needed? No, keep starting.tll.xml intact!)
            deg_results = {}
            for d in ("S0_comp", "S0_dom", "S0_param"):
                code_d = (cdir / "degradation_baselines" / f"{d}.py").read_text(encoding="utf-8")
                dc = eval_parallel(cdir, code_d, cal_seeds, td_p / f"{d}_c")
                dh = eval_parallel(cdir, code_d, h_seeds, td_p / f"{d}_h")
                deg_results[d] = {
                    "preset": hs["degradations"][d].get("preset"),
                    "strategy_file": f"degradation_baselines/{d}.py",
                    "cal": summarize(dc, th, s_star_jg=sc_jg),
                    "heldout": summarize(dh, th, s_star_jg=s_jg),
                }

            cfg["thresholds"] = th
            cfg["global_objective"] = global_objective_spec("S5", th)
            cfg["s5_full4d_hardening"] = {
                "am_l_mult": am_m, "pm_s_mult": pm_m, "ew_mult": ew_m,
                "s_star_am_splits": list(am_sp), "s_star_pm_splits": list(pm_sp),
            }
            cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            hs["s0_cal"] = deg_results["S0_comp"]["cal"]
            hs["s0_heldout"] = deg_results["S0_comp"]["heldout"]
            hs["s_star_cal"] = s_cal_blk
            hs["s_star_val"] = s_val_blk
            hs["s_star_heldout"] = s_h_blk
            hs["degradations"] = deg_results
            hs["anti_shortcut_checks"] = {"signal_only_full4d_14adv_best_heldout": b_blk, "worst_adv": b_tag}
            hs_p.write_text(json.dumps(hs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            print(
                f"==> LOCKED [{cid}] mult=({am_m},{pm_m},{ew_m}) am={am_sp} pm={pm_sp} "
                f"| S*={s_jg:.4f}(PASS) | S0={ {d: deg_results[d]['heldout']['optimality_score'] for d in ('S0_comp','S0_dom','S0_param')} } "
                f"any_pass={any(deg_results[d]['heldout']['thresholds_pass'] for d in ('S0_comp','S0_dom','S0_param'))} "
                f"| Full4DSigMax14={b_blk['optimality_score']:.4f}(pass={b_blk['thresholds_pass']}) [{b_tag}]",
                flush=True,
            )
        except Exception:
            rou_p.write_bytes(orig_bytes)
            raise


if __name__ == "__main__":
    m = json.loads((WORKSPACE / "traffic_opt/work/benchmark_export/benchmark_suite_manifest.json").read_text("utf-8"))
    s5_ids = [c["case_id"] for c in m["cases"] if c["case_code"] == "S5"]
    if len(sys.argv) > 1:
        s5_ids = sys.argv[1:]
    for cid in s5_ids:
        check_and_harden_case(cid)
