# Configuration

| File | Purpose |
|------|---------|
| `default_settings.yaml` | Documented defaults (UI language, theme, autosave, import limits, worker count). The GUI stores the user's choices with Qt `QSettings`. |
| `../src/resources/simplification_profiles.yaml` | Default Smart Thermal Simplification profiles (shipped inside the package). |

To customise the simplification profiles, copy the default file to the user data
directory and edit it there; it takes precedence over the packaged default:

* Windows: `%APPDATA%\ThermalCADStudio\simplification_profiles.yaml`
* macOS: `~/Library/Application Support/ThermalCADStudio/simplification_profiles.yaml`
* Linux: `~/.local/share/ThermalCADStudio/simplification_profiles.yaml`

Environment variables: `TCAD_DATA_DIR` (override user data directory),
`TCAD_MAX_IMPORT_BYTES` (maximum CAD file size accepted, default 4 GiB).
