"""Thermal Material Manager: local, user-editable SQLite material library.

Data policy
-----------
Seed values are taken only from a cited reference and carry their source,
validity temperature and (when known) uncertainty. Materials whose
properties depend on the specific product (FR4 laminates, plastics, resins,
thermal pads, greases, refrigerants) are seeded **without numeric values**:
the user must enter them from the supplier datasheet. Missing properties are
never invented; consumers must handle ``None``.

Units: density kg/m^3, conductivity W/(m K), specific heat J/(kg K),
dynamic viscosity Pa s, temperatures K.
"""

from __future__ import annotations

import csv
import json
import sqlite3
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

REF_INCROPERA = ("F.P. Incropera, D.P. DeWitt et al., Fundamentals of Heat and Mass Transfer, "
                 "6th ed., Wiley, 2007")


@dataclass
class Material:
    id: str
    name: str
    category: str
    density: float | None = None
    conductivity: float | None = None
    kx: float | None = None
    ky: float | None = None
    kz: float | None = None
    specific_heat: float | None = None
    emissivity: float | None = None
    absorptivity: float | None = None
    viscosity: float | None = None
    t_min: float | None = None
    t_max: float | None = None
    source: str = ""
    uncertainty: str = ""
    notes: str = ""
    temperature_table: list = field(default_factory=list)  # [[T, k, cp, rho], ...]
    user_defined: bool = False

    @property
    def is_anisotropic(self) -> bool:
        return any(v is not None for v in (self.kx, self.ky, self.kz))

    @property
    def is_complete_for_conduction(self) -> bool:
        k_ok = self.conductivity is not None or all(v is not None for v in (self.kx, self.ky, self.kz))
        return k_ok and self.density is not None and self.specific_heat is not None

    def missing(self) -> list[str]:
        out = []
        if self.conductivity is None and not self.is_anisotropic:
            out.append("conductivity")
        if self.density is None:
            out.append("density")
        if self.specific_heat is None:
            out.append("specific_heat")
        return out


def _seed() -> list[Material]:
    t300 = dict(t_min=300.0, t_max=300.0)
    a1 = REF_INCROPERA + ", Table A.1 (300 K)"
    return [
        Material("al_pure", "Aluminum, pure", "metal", 2702, 237, specific_heat=903, source=a1, **t300),
        Material("al_2024_t6", "Aluminum alloy 2024-T6", "metal", 2770, 177, specific_heat=875, source=a1, **t300),
        Material("cu_pure", "Copper, pure", "metal", 8933, 401, specific_heat=385, source=a1, **t300),
        Material("steel_plain_carbon", "Steel, plain carbon", "metal", 7854, 60.5, specific_heat=434, source=a1,
                 **t300),
        Material("ss_aisi304", "Stainless steel AISI 304", "metal", 7900, 14.9, specific_heat=477, source=a1, **t300),
        Material("ti_pure", "Titanium", "metal", 4500, 21.9, specific_heat=522, source=a1, **t300),
        Material("brass_70_30", "Brass, cartridge (70Cu-30Zn)", "metal", 8530, 110, specific_heat=380, source=a1,
                 **t300),
        Material("si_pure", "Silicon", "semiconductor", 2330, 148, specific_heat=712, source=a1, **t300),
        Material("alumina_poly", "Aluminum oxide, polycrystalline", "ceramic", 3970, 36.0, specific_heat=765,
                 source=REF_INCROPERA + ", Table A.2 (300 K)", **t300),
        Material("air_1atm", "Air (1 atm)", "fluid", 1.1614, 0.0263, specific_heat=1007, viscosity=184.6e-7,
                 source=REF_INCROPERA + ", Table A.4 (300 K)", **t300),
        Material("water_sat", "Water, saturated liquid", "fluid", 997.0, 0.613, specific_heat=4179,
                 viscosity=855e-6, source=REF_INCROPERA + ", Table A.6 (300 K)", **t300),
        # product-specific: values intentionally empty
        Material("fr4_generic", "FR4 laminate (enter datasheet values)", "pcb_substrate",
                 notes="Laminate-specific; in-plane and through-plane conductivity differ. Enter supplier data."),
        Material("plastic_generic", "Plastic (enter datasheet values)", "polymer",
                 notes="Grade-specific. Enter supplier data."),
        Material("resin_generic", "Resin / potting (enter datasheet values)", "polymer",
                 notes="Product-specific. Enter supplier data."),
        Material("tim_pad_generic", "Thermal pad (enter datasheet values)", "tim",
                 notes="Conductivity depends on product and compression. Enter supplier data."),
        Material("tim_grease_generic", "Thermal grease (enter datasheet values)", "tim",
                 notes="Product-specific; bond-line thickness required for Rth."),
        Material("refrigerant_generic", "Refrigerant (enter property data)", "fluid",
                 notes="Use a reference property source for the chosen refrigerant and state."),
    ]


_COLUMNS = [f.name for f in fields(Material)]


class MaterialDatabase:
    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            from tcad.utils.paths import user_data_dir

            path = user_data_dir() / "materials.sqlite"
        self.path = Path(path)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self._init()

    def _init(self) -> None:
        cols = ", ".join(f"{c} TEXT" if c in ("id", "name", "category", "source", "uncertainty", "notes",
                                                "temperature_table") else f"{c} REAL" for c in _COLUMNS)
        self.conn.execute(f"CREATE TABLE IF NOT EXISTS materials ({cols}, PRIMARY KEY(id))")
        self.conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        if self.conn.execute("SELECT COUNT(*) FROM materials").fetchone()[0] == 0:
            for m in _seed():
                self.upsert(m, commit=False)
            self.conn.execute("INSERT OR REPLACE INTO meta VALUES ('schema_version', '1')")
            self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    @staticmethod
    def _row_to_material(row) -> Material:
        d = dict(row)
        d["temperature_table"] = json.loads(d["temperature_table"] or "[]")
        d["user_defined"] = bool(d["user_defined"])
        return Material(**d)

    def all(self) -> list[Material]:
        return [self._row_to_material(r) for r in self.conn.execute("SELECT * FROM materials ORDER BY category, name")]

    def get(self, mat_id: str) -> Material | None:
        r = self.conn.execute("SELECT * FROM materials WHERE id=?", (mat_id,)).fetchone()
        return self._row_to_material(r) if r else None

    def upsert(self, m: Material, commit: bool = True) -> None:
        validate(m)
        d = asdict(m)
        d["temperature_table"] = json.dumps(d["temperature_table"])
        d["user_defined"] = 1 if m.user_defined else 0
        q = f"INSERT OR REPLACE INTO materials ({', '.join(_COLUMNS)}) VALUES ({', '.join('?' * len(_COLUMNS))})"
        self.conn.execute(q, [d[c] for c in _COLUMNS])
        if commit:
            self.conn.commit()

    def delete(self, mat_id: str) -> None:
        self.conn.execute("DELETE FROM materials WHERE id=?", (mat_id,))
        self.conn.commit()

    # --- import / export ---------------------------------------------------
    def export_json(self, path) -> None:
        Path(path).write_text(json.dumps({"format": "tcad-materials", "version": 1,
                                          "materials": [asdict(m) for m in self.all()]}, indent=2))

    def import_json(self, path) -> int:
        data = json.loads(Path(path).read_text())
        if data.get("format") != "tcad-materials":
            raise ValueError("Not a Thermal CAD Studio material library")
        n = 0
        for d in data["materials"]:
            self.upsert(Material(**{k: d.get(k) for k in _COLUMNS if k in d}), commit=False)
            n += 1
        self.conn.commit()
        return n

    def export_csv(self, path) -> None:
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=_COLUMNS)
            w.writeheader()
            for m in self.all():
                d = asdict(m)
                d["temperature_table"] = json.dumps(d["temperature_table"])
                w.writerow(d)

    def import_csv(self, path) -> int:
        n = 0
        with open(path, newline="", encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                self.upsert(_from_strings(row), commit=False)
                n += 1
        self.conn.commit()
        return n

    def export_xml(self, path) -> None:
        """Documented XML: <materials version="1"><material id=".."><name>..</name>...</material></materials>"""
        root = ET.Element("materials", version="1", format="tcad-materials")
        for m in self.all():
            el = ET.SubElement(root, "material", id=m.id)
            for k, v in asdict(m).items():
                if k == "id" or v is None or v == "" or v == []:
                    continue
                ET.SubElement(el, k).text = json.dumps(v) if k == "temperature_table" else str(v)
        ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)

    def import_xml(self, path) -> int:
        root = ET.parse(path).getroot()
        if root.tag != "materials":
            raise ValueError("Not a material XML library")
        n = 0
        for el in root.findall("material"):
            row = {"id": el.get("id")}
            for child in el:
                row[child.tag] = child.text or ""
            self.upsert(_from_strings(row), commit=False)
            n += 1
        self.conn.commit()
        return n


def _from_strings(row: dict) -> Material:
    kw = {}
    for f in fields(Material):
        v = row.get(f.name)
        if v in (None, ""):
            continue
        if f.name == "temperature_table":
            kw[f.name] = json.loads(v)
        elif f.name == "user_defined":
            kw[f.name] = str(v).lower() in ("1", "true", "yes")
        elif f.name in ("id", "name", "category", "source", "uncertainty", "notes"):
            kw[f.name] = v
        else:
            kw[f.name] = float(v)
    kw.setdefault("category", "user")
    return Material(**kw)


def validate(m: Material) -> None:
    if not m.id or not m.name:
        raise ValueError("Material id and name are required")
    for k in ("density", "conductivity", "kx", "ky", "kz", "specific_heat", "viscosity"):
        v = getattr(m, k)
        if v is not None and v <= 0:
            raise ValueError(f"{m.name}: {k} must be > 0")
    for k in ("emissivity", "absorptivity"):
        v = getattr(m, k)
        if v is not None and not (0 <= v <= 1):
            raise ValueError(f"{m.name}: {k} must be in [0, 1]")
    if m.t_min is not None and m.t_max is not None and m.t_min > m.t_max:
        raise ValueError(f"{m.name}: t_min > t_max")
