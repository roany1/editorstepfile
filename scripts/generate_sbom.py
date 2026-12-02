#!/usr/bin/env python3
"""Generate a CycloneDX 1.5 JSON Software Bill of Materials from the
installed Python distributions of the build environment (offline)."""
from __future__ import annotations

import argparse
import datetime
import json
import uuid
from importlib.metadata import distributions


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    comps = []
    for d in sorted(distributions(), key=lambda d: (d.metadata["Name"] or "").lower()):
        name = d.metadata["Name"]
        if not name:
            continue
        lic = d.metadata.get("License-Expression") or d.metadata.get("License") or ""
        classifiers = [c.split("::")[-1].strip() for c in d.metadata.get_all("Classifier") or []
                       if c.startswith("License ::")]
        entry = {"type": "library", "name": name, "version": d.version,
                 "purl": f"pkg:pypi/{name.lower()}@{d.version}"}
        lic_text = (lic if len(lic) < 120 else "") or ", ".join(classifiers)
        if lic_text:
            entry["licenses"] = [{"license": {"name": lic_text}}]
        comps.append(entry)
    bom = {"bomFormat": "CycloneDX", "specVersion": "1.5", "serialNumber": f"urn:uuid:{uuid.uuid4()}", "version": 1,
           "metadata": {"timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
                        "component": {"type": "application", "name": "Thermal CAD Studio Professional",
                                      "version": "0.1.0", "author": "Roany Romano"}},
           "components": comps}
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(bom, fh, indent=1)
    print(f"SBOM: {len(comps)} components -> {a.out}")


if __name__ == "__main__":
    main()
