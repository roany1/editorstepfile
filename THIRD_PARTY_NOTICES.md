# Third-party notices

| Component | Use | Licence |
|-----------|-----|---------|
| Open CASCADE Technology (via `cadquery-ocp` / OCP bindings) | geometry kernel, data exchange, visualisation | LGPL 2.1 with Open CASCADE exception (OCCT); OCP bindings: Apache 2.0 |
| Qt 6 / PySide6 | graphical user interface | LGPL v3 (Qt for Python) |
| PyYAML | configuration files | MIT |
| openpyxl | Excel import/export | MIT |
| Python | runtime | PSF License |
| PyInstaller (build only) | packaging | GPL 2.0 with bootloader exception |
| Inno Setup (build only, Windows) | installer | Inno Setup License |

LGPL compliance: Open CASCADE and Qt are shipped as separate dynamic
libraries inside the application folder (PyInstaller *onedir* layout), so the
user can replace them with modified versions. The exact versions of all
bundled Python distributions are listed in the SBOM (`*.sbom.json`) generated
with each build by `scripts/generate_sbom.py`.

Material data seeded in the material library is cited from: F.P. Incropera,
D.P. DeWitt et al., *Fundamentals of Heat and Mass Transfer*, 6th ed., Wiley
(tables A.1, A.2, A.4, A.6). The values are reproduced for engineering use with
their source attached to every record.
