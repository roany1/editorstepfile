"""Minimal runtime i18n (English keys, Italian translations)."""

from __future__ import annotations

_LANG = "it"

IT = {
    # menus
    "File": "File", "Edit": "Modifica", "View": "Visualizza", "Selection": "Selezione", "Assembly": "Assieme",
    "Geometry": "Geometria", "Defeaturing": "Defeaturing", "Hole Management": "Gestione fori", "Repair": "Riparazione",
    "Electronics": "Elettronica", "Materials": "Materiali", "Thermal": "Termico", "CFD": "CFD",
    "Cadence Equipment": "Cadence Equipment", "Siemens FLOEFD": "Siemens FLOEFD", "STAR-CCM+": "STAR-CCM+",
    "Validation": "Validazione", "Export": "Esporta", "Tools": "Strumenti", "Settings": "Impostazioni",
    "Help": "Aiuto",
    # docks
    "Assembly Tree": "Albero assieme", "Properties": "Proprietà", "Console": "Console",
    # file
    "New": "Nuovo", "New demo assembly": "Nuovo assieme dimostrativo", "Open project...": "Apri progetto...",
    "Import CAD...": "Importa CAD...", "Save": "Salva", "Save as...": "Salva con nome...",
    "Export model...": "Esporta modello...", "Export selected...": "Esporta selezione...", "Quit": "Esci",
    # edit
    "Undo": "Annulla", "Redo": "Ripeti", "Delete": "Elimina", "Rename...": "Rinomina...", "Duplicate": "Duplica",
    "Create checkpoint...": "Crea checkpoint...", "Rollback to checkpoint...": "Torna al checkpoint...",
    "Restore original model": "Ripristina modello originale", "History log": "Storico operazioni",
    # view
    "Fit all": "Adatta tutto", "Isometric": "Isometrica", "Front": "Frontale", "Back": "Posteriore",
    "Left": "Sinistra", "Right": "Destra", "Top": "Superiore", "Bottom": "Inferiore",
    "Perspective": "Prospettica", "Shaded": "Ombreggiato", "Wireframe": "Wireframe",
    "Shaded with edges": "Ombreggiato con spigoli", "Transparency...": "Trasparenza...", "Color...": "Colore...",
    "Section X": "Sezione X", "Section Y": "Sezione Y", "Section Z": "Sezione Z",
    "Custom section...": "Sezione personalizzata...", "Clear sections": "Rimuovi sezioni",
    "Exploded view...": "Vista esplosa...", "Hide": "Nascondi", "Show": "Mostra", "Isolate": "Isola",
    "Show all": "Mostra tutto", "Save screenshot...": "Salva immagine...",
    # selection
    "Select components": "Seleziona componenti", "Select solids": "Seleziona solidi",
    "Select faces": "Seleziona facce", "Select edges": "Seleziona spigoli", "Select vertices": "Seleziona vertici",
    "Select all": "Seleziona tutto", "Clear selection": "Deseleziona", "Find...": "Cerca...",
    "Select identical": "Seleziona identici",
    # assembly
    "Group into sub-assembly...": "Raggruppa in sottoassieme...", "Move to sub-assembly...": "Sposta in sottoassieme...",
    "Make instance unique": "Rendi istanza indipendente", "Protect": "Proteggi", "Unprotect": "Rimuovi protezione",
    "Replace component...": "Sostituisci componente...", "Find repeated components": "Trova componenti ripetuti",
    # common
    "Cancel": "Annulla", "Ready": "Pronto", "Working...": "Elaborazione...",
}


def set_language(lang: str) -> None:
    global _LANG
    _LANG = lang if lang in ("it", "en") else "en"


def language() -> str:
    return _LANG


def tr(text: str) -> str:
    if _LANG == "it":
        return IT.get(text, text)
    return text
