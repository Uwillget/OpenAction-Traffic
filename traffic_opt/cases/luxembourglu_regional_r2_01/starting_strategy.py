# -*- coding: utf-8 -*-
"""Baseline Field Deployment Package (`starting_strategy.py` — read-only reference).

Baseline state (`submission/` initially empty -> falls back to `inputs/`):
  - Network : `inputs/starting.net.xml`
  - Signals : `inputs/starting.tll.xml`
  - Sensors : 0 roadside E1/E2 detectors deployed (`submission/extra.add.xml` absent)
  - Online  : open-loop static baseline (`submission/controller.py` absent)

Place your engineered artifacts in `submission/`:
  - `submission/network.net.xml` (optional; must conserve bidirectional cross-section lanes & speed)
  - `submission/tll.xml`         (optional; validated signal timing / multi-program library)
  - `submission/extra.add.xml`   (up to 6 single-lane <e1Detector>/<e2Detector length="<=120"> + authorized VMS <rerouter>)
  - `submission/controller.py`   (optional `class Controller` using sensor-only TraCI + `traci.vms` + all-red TLS switches)
"""
