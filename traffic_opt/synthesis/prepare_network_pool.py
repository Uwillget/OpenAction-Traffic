# -*- coding: utf-8 -*-
"""Phase 1: Prepare and catalog the diverse multi-city real SUMO road network pool."""
from __future__ import annotations

import gzip
import hashlib
import json
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import sys
WORKSPACE = Path(__file__).resolve().parents[2]
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))
from traffic_opt.eval_harness.sumo_env import resolve_sumo_home, sumo_binary

POOL_DIR = WORKSPACE / "traffic_opt" / "data" / "networks_pool"
POOL_DIR.mkdir(parents=True, exist_ok=True)
NETCONVERT = sumo_binary("netconvert", resolve_sumo_home(None))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download_networks() -> None:
    downloads = [
        (
            "bologna_acosta.net.xml",
            "https://raw.githubusercontent.com/DLR-TS/sumo-scenarios/main/bologna/acosta/acosta_buslanes.net.xml",
            False,
        ),
        (
            "bologna_joined.net.xml",
            "https://raw.githubusercontent.com/DLR-TS/sumo-scenarios/main/bologna/joined/joined_buslanes.net.xml",
            False,
        ),
        (
            "wildau_de.net.xml",
            "https://raw.githubusercontent.com/DLR-TS/sumo-scenarios/main/Wildau/Netzmodell2.net.xml",
            False,
        ),
        (
            "hamburg_tavf.net.xml",
            "https://raw.githubusercontent.com/DLR-TS/sumo-scenarios/main/TAVF-Hamburg/network.net.xml.gz",
            True,
        ),
        (
            "delmenhorst_de.net.xml",
            "https://raw.githubusercontent.com/DLR-TS/sumo-scenarios/main/delmenhorst/net.net.xml.gz",
            True,
        ),
    ]
    for fname, url, is_gz in downloads:
        out_p = POOL_DIR / fname
        if out_p.exists() and out_p.stat().st_size > 50_000:
            print(f"[SKIP] {fname}: {out_p.stat().st_size:,} B", flush=True)
            continue
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "openaction-traffic/1.0"})
            with urllib.request.urlopen(req, timeout=90) as r:
                raw = r.read()
            data = gzip.decompress(raw) if is_gz else raw
            out_p.write_bytes(data)
            print(f"[OK]   {fname}: {len(data):,} B", flush=True)
        except Exception as ex:
            print(f"[ERR]  {fname}: {ex}", flush=True)


def convert_local_osm() -> None:
    local_osms = [
        ("rome_eur_local.net.xml", WORKSPACE / "traffic_opt/work/wz_osm/rome_eur.osm"),
        ("rome_magliana_local.net.xml", WORKSPACE / "traffic_opt/work/wz_osm/magliana.osm"),
    ]
    for fname, osm_p in local_osms:
        out_p = POOL_DIR / fname
        if out_p.exists() and out_p.stat().st_size > 50_000:
            print(f"[SKIP] {fname}: {out_p.stat().st_size:,} B", flush=True)
            continue
        if not osm_p.exists():
            print(f"[MISS] {osm_p}", flush=True)
            continue
        proc = subprocess.run(
            [
                str(NETCONVERT),
                "--osm-files", str(osm_p),
                "-o", str(out_p),
                "--geometry.remove", "true",
                "--ramps.guess", "true",
                "--junctions.join", "true",
                "--tls.guess-signals", "true",
                "--tls.discard-simple", "true",
                "--tls.join", "true",
                "--remove-edges.by-vclass", "rail_slow,rail_fast,bicycle,pedestrian",
                "--no-turnarounds", "true",
                "--no-warnings", "true",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode == 0 and out_p.exists():
            print(f"[CONV] {fname}: {out_p.stat().st_size:,} B", flush=True)
        else:
            print(f"[ERR]  {fname}: {(proc.stderr or proc.stdout)[-300:]}", flush=True)


def catalog_networks() -> list[dict[str, Any]]:
    entries: list[tuple[str, str, str, Path]] = [
        ("lingang_shanghai", "Shanghai_Lingang_CN", "local_calibrated", POOL_DIR / "lingang_shanghai.net.xml"),
        ("bologna_pasubio", "Bologna_IT", "dlr_sumo_scenarios", WORKSPACE / "traffic_opt/data/raw/bologna_pasubio/pasubio_buslanes.net.xml"),
        ("bologna_acosta", "Bologna_IT", "dlr_sumo_scenarios", POOL_DIR / "bologna_acosta.net.xml"),
        ("bologna_joined", "Bologna_IT", "dlr_sumo_scenarios", POOL_DIR / "bologna_joined.net.xml"),
        ("rome_eur", "Rome_IT", "osm_netconvert", POOL_DIR / "rome_eur_local.net.xml"),
        ("rome_magliana", "Rome_IT", "osm_netconvert", POOL_DIR / "rome_magliana_local.net.xml"),
        ("lust_luxembourg", "Luxembourg_LU", "lcodeca_LuST", POOL_DIR / "lust_luxembourg.net.xml"),
        ("most_monaco", "Monaco_MC", "lcodeca_MoST", POOL_DIR / "most_monaco.net.xml"),
        ("intas_ingolstadt", "Ingolstadt_DE", "silaslobo_InTAS", POOL_DIR / "intas_ingolstadt.net.xml"),
        ("wildau_de", "Wildau_DE", "dlr_sumo_scenarios", POOL_DIR / "wildau_de.net.xml"),
        ("hamburg_tavf", "Hamburg_DE", "dlr_sumo_scenarios", POOL_DIR / "hamburg_tavf.net.xml"),
        ("delmenhorst_de", "Delmenhorst_DE", "dlr_sumo_scenarios", POOL_DIR / "delmenhorst_de.net.xml"),
        ("barcelona_eixample", "Barcelona_ES", "osm_netconvert", POOL_DIR / "barcelona_eixample.net.xml"),
        ("chicago_rivernorth", "Chicago_US", "osm_netconvert", POOL_DIR / "chicago_rivernorth.net.xml"),
        ("seoul_gangnam", "Seoul_KR", "osm_netconvert", POOL_DIR / "seoul_gangnam.net.xml"),
        ("toronto_downtown", "Toronto_CA", "osm_netconvert", POOL_DIR / "toronto_downtown.net.xml"),
        ("munich_central", "Munich_DE", "osm_netconvert", POOL_DIR / "munich_central.net.xml"),
        ("madrid_salamanca", "Madrid_ES", "osm_netconvert", POOL_DIR / "madrid_salamanca.net.xml"),
        ("phoenix_central", "Phoenix_US", "osm_netconvert", POOL_DIR / "phoenix_central.net.xml"),
        ("taipei_xinyi", "Taipei_TW", "osm_netconvert", POOL_DIR / "taipei_xinyi.net.xml"),
        ("la_downtown", "LosAngeles_US", "osm_netconvert", POOL_DIR / "la_downtown.net.xml"),
        ("berlin_mitte", "Berlin_DE", "osm_netconvert", POOL_DIR / "berlin_mitte.net.xml"),
    ]
    rows: list[dict[str, Any]] = []
    print("\n=== MULTI-CITY REAL NETWORK POOL CATALOG ===", flush=True)
    for net_id, city, source, path in entries:
        if not path.is_file():
            print(f"  [MISSING] {net_id}: {path}", flush=True)
            continue
        root = ET.parse(path).getroot()
        edges = [
            e for e in root.findall("edge")
            if e.get("function") != "internal" and not (e.get("id") or "").startswith(":")
        ]
        tls_ids = [t.get("id") for t in root.findall("tlLogic")]
        lane_dist: dict[int, int] = {}
        for e in edges:
            nl = len(e.findall("lane"))
            lane_dist[nl] = lane_dist.get(nl, 0) + 1
        ge3 = sum(v for k, v in lane_dist.items() if k >= 3)
        ge4 = sum(v for k, v in lane_dist.items() if k >= 4)
        row = {
            "network_id": net_id,
            "city": city,
            "source": source,
            "relative_path": str(path.relative_to(WORKSPACE)).replace("\\", "/"),
            "size_bytes": path.stat().st_size,
            "sha256": sha256_file(path),
            "edge_count": len(edges),
            "tls_count": len(tls_ids),
            "edges_ge3_lanes": ge3,
            "edges_ge4_lanes": ge4,
            "lane_distribution": {str(k): v for k, v in sorted(lane_dist.items())},
        }
        rows.append(row)
        print(
            f"  {net_id:20s} | {city:18s} | {row['size_bytes']/1e6:5.2f}MB | "
            f"edges={len(edges):5d} | tls={len(tls_ids):3d} | >=3L={ge3:4d} | >=4L={ge4:3d}",
            flush=True,
        )
    cat_path = POOL_DIR / "network_pool_catalog.json"
    cat_path.write_text(json.dumps({"networks": rows}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved catalog ({len(rows)} networks) -> {cat_path}", flush=True)
    return rows


if __name__ == "__main__":
    download_networks()
    convert_local_osm()
    catalog_networks()
