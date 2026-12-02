"""PCB Manager physics: equivalent thermal conductivity of a layered board.

Layer model (rule of mixtures, documented e.g. in JEDEC JESD51 practice and
in Lemczyk et al., "PCB trace thermal analysis and effective conductivity",
J. Electron. Packag. 114 (1992)):

* each layer has an in-plane conductivity
  ``k_l = c * k_cu + (1 - c) * k_d`` (c = copper coverage),
* in-plane (parallel heat paths):   ``k_xy = Σ k_l t_l / Σ t_l``,
* through-plane (series resistances): ``k_z = Σ t_l / Σ (t_l / k_l)``.

Vias are not included in k_z; thermal vias under a component should be
modelled as a separate block with its own conductivity
(:func:`via_array_conductivity`).
"""

from __future__ import annotations

import math
from dataclasses import dataclass


@dataclass
class Layer:
    name: str
    thickness_mm: float
    k_metal: float  # W/mK of the conductor (copper) or of the dielectric for dielectric layers
    k_dielectric: float
    coverage: float  # 0..1 metal coverage

    @property
    def k_in_layer(self) -> float:
        c = min(max(self.coverage, 0.0), 1.0)
        return c * self.k_metal + (1 - c) * self.k_dielectric


def equivalent_conductivity(layers: list[Layer]) -> tuple[float, float]:
    if not layers:
        raise ValueError("No layers")
    t = sum(l.thickness_mm for l in layers)
    if t <= 0 or any(l.thickness_mm <= 0 or l.k_in_layer <= 0 for l in layers):
        raise ValueError("Layer thickness and conductivity must be > 0")
    kxy = sum(l.k_in_layer * l.thickness_mm for l in layers) / t
    kz = t / sum(l.thickness_mm / l.k_in_layer for l in layers)
    return kxy, kz


def via_array_conductivity(n_vias: int, drill_d_mm: float, plating_mm: float, area_mm2: float,
                           k_cu: float, k_board_z: float, filled_k: float | None = None) -> float:
    """Through-plane conductivity of a region with plated thermal vias
    (area-weighted parallel model)."""
    if n_vias < 0 or drill_d_mm <= 0 or plating_mm <= 0 or area_mm2 <= 0:
        raise ValueError("Invalid via parameters")
    r_o = drill_d_mm / 2
    r_i = max(r_o - plating_mm, 0.0)
    a_cu = n_vias * math.pi * (r_o ** 2 - r_i ** 2)
    a_fill = n_vias * math.pi * r_i ** 2
    if a_cu + a_fill > area_mm2:
        raise ValueError("Vias exceed the region area")
    a_board = area_mm2 - a_cu - a_fill
    k_fill = filled_k if filled_k is not None else 0.0  # unfilled: air, neglected
    return (a_cu * k_cu + a_fill * k_fill + a_board * k_board_z) / area_mm2
