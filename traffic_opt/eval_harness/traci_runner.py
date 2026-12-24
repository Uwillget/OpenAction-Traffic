# -*- coding: utf-8 -*-
"""Isolated TraCI process launcher, deadlock-free stdout drainer, and SUMO output parsers."""
from __future__ import annotations

import os
import socket
import statistics
import subprocess
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

_TRACI_LOCK = threading.Lock()


class _DrainedPopen:
    """Popen wrapper that continuously drains stdout/stderr in a daemon thread to prevent OS pipe deadlocks."""

    def __init__(self, proc: subprocess.Popen, max_tail_chars: int = 32768):
        self._proc = proc
        self._max_tail = max_tail_chars
        self._buf: list[str] = []
        self._buf_len = 0
        self._lock = threading.Lock()
        self._drainer = threading.Thread(target=self._drain_loop, daemon=True)
        self._drainer.start()

    def _drain_loop(self) -> None:
        stream = self._proc.stdout
        if stream is None:
            return
        try:
            for chunk in iter(lambda: stream.read(4096), ""):
                with self._lock:
                    self._buf.append(chunk)
                    self._buf_len += len(chunk)
                    while self._buf_len > self._max_tail * 2 and len(self._buf) > 1:
                        removed = self._buf.pop(0)
                        self._buf_len -= len(removed)
        except Exception:
            pass
        finally:
            try:
                stream.close()
            except Exception:
                pass

    @property
    def returncode(self) -> int | None:
        return self._proc.returncode

    @property
    def pid(self) -> int:
        return self._proc.pid

    def poll(self) -> int | None:
        return self._proc.poll()

    def kill(self) -> None:
        self._proc.kill()

    def terminate(self) -> None:
        self._proc.terminate()

    def wait(self, timeout: float | None = None) -> int:
        return self._proc.wait(timeout=timeout)

    def communicate(self, input: Any = None, timeout: float | None = None) -> tuple[str, str]:
        self._proc.wait(timeout=timeout)
        self._drainer.join(timeout=2.0)
        with self._lock:
            out = "".join(self._buf)[-self._max_tail:]
        return out, ""


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _connect_traci_isolated(traci_mod: Any, cmd: list[str], cwd: Path, label_prefix: str):
    last_out = ""
    for attempt in range(5):
        if attempt > 0:
            time.sleep(0.25 * attempt)
        port = _free_port()
        label = f"{label_prefix}_{os.getpid()}_{threading.get_ident()}_{uuid.uuid4().hex[:8]}"
        raw_proc = subprocess.Popen(
            cmd + ["--remote-port", str(port)],
            cwd=str(cwd),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        proc = _DrainedPopen(raw_proc)
        conn = None
        time.sleep(0.40)
        for _ in range(150):
            try:
                with _TRACI_LOCK:
                    conn = traci_mod.connect(port, numRetries=1, host="127.0.0.1", label=label)
                break
            except Exception:
                if proc.poll() is not None:
                    break
                time.sleep(0.08)
        if conn is not None:
            return conn, proc
        try:
            out = proc.communicate(timeout=10)[0]
        except Exception:
            proc.kill()
            out = proc.communicate()[0]
        last_out = out or ""
        transient = any(
            tok in last_out.lower()
            for tok in ("address already in use", "unable to create listening socket", "connection refused")
        )
        if transient and attempt < 4:
            continue
        raise RuntimeError(f"SUMO failed to start ({label_prefix}): {last_out[-1000:]}")
    raise RuntimeError(f"SUMO failed to start after retries ({label_prefix}): {last_out[-1000:]}")


def _parse_safety(stat_path: Path) -> dict[str, int]:
    sroot = ET.parse(stat_path).getroot()
    saf = sroot.find("safety")
    tp = sroot.find("teleports")
    return {
        "teleports": int(tp.get("total", 0)) if tp is not None else 0,
        "collisions": int(saf.get("collisions", 0)) if saf is not None else 0,
        "emergency_stops": int(saf.get("emergencyStops", 0)) if saf is not None else 0,
        "emergency_braking": int(saf.get("emergencyBraking", 0)) if saf is not None else 0,
    }


def _slice_trip_stats(
    trips: dict[str, ET.Element],
    veh_departs: dict[str, float],
    cohort_ids: list[str],
    horizon: float,
    slice_seconds: int = 300,
    group_fn=None,
) -> dict[str, Any]:
    """Build spatiotemporal diagnostic breakdowns (time slices + movement groups) from tripinfo."""
    by_slice: dict[str, list[float]] = {}
    by_group: dict[str, list[float]] = {}
    unarrived_by_group: dict[str, int] = {}
    depart_delays: list[float] = []
    time_losses: list[float] = []

    for vid in cohort_ids:
        ti = trips.get(vid)
        dep = veh_departs.get(vid, float(ti.get("depart", 0)) if ti is not None else 0.0)
        b0 = int(dep // slice_seconds) * slice_seconds
        b_key = f"{b0}-{b0 + slice_seconds}s"
        grp = group_fn(vid) if group_fn else "all"

        if ti is not None and float(ti.get("arrival", -1)) >= 0:
            tt = float(ti.get("departDelay", 0.0)) + float(ti.get("duration", 0.0))
            depart_delays.append(float(ti.get("departDelay", 0.0)))
            time_losses.append(float(ti.get("timeLoss", 0.0)))
        else:
            tt = horizon
            unarrived_by_group[grp] = unarrived_by_group.get(grp, 0) + 1

        by_slice.setdefault(b_key, []).append(tt)
        by_group.setdefault(grp, []).append(tt)

    slice_summary = {
        k: {
            "count": len(v),
            "mean_tt_s": round(statistics.fmean(v), 2),
            "p90_tt_s": round(sorted(v)[int(0.9 * (len(v) - 1))], 2),
        }
        for k, v in sorted(by_slice.items(), key=lambda kv: int(kv[0].split("-")[0]))
    }
    group_summary = {
        k: {
            "count": len(v),
            "mean_tt_s": round(statistics.fmean(v), 2),
            "p90_tt_s": round(sorted(v)[int(0.9 * (len(v) - 1))], 2),
            "unarrived": unarrived_by_group.get(k, 0),
        }
        for k, v in sorted(by_group.items())
    }
    return {
        "by_time_slice": slice_summary,
        "by_movement_group": group_summary,
        "mean_depart_delay_s": round(statistics.fmean(depart_delays), 2) if depart_delays else None,
        "mean_time_loss_s": round(statistics.fmean(time_losses), 2) if time_losses else None,
    }
