"""VisualopenEMS ODB++ layout add-on.

Loadable optional module: the base application has no ODB++ parser code; when
``plugins/odbpp`` is installed, ``app.addons`` activates this package via the
package-path extension and the main window attaches its menu actions.
"""

from __future__ import annotations

from app.odbpp.importer import (
    OdbppImportOptions,
    OdbppImportResult,
    OdbppInspection,
    OdbppStackupLayer,
    apply_odbpp_to_project,
    import_odbpp,
    inspect_odbpp,
)
from app.odbpp.ports import (
    OdbppBoardModel,
    PortCandidate,
    apply_port_candidates,
    load_odbpp_board_model,
    suggest_odbpp_ports,
)

ADDON_ID = "visualopenems.odbpp"

__all__ = [
    "ADDON_ID",
    "OdbppBoardModel",
    "OdbppImportOptions",
    "OdbppImportResult",
    "OdbppInspection",
    "OdbppStackupLayer",
    "PortCandidate",
    "apply_odbpp_to_project",
    "apply_port_candidates",
    "import_odbpp",
    "inspect_odbpp",
    "load_odbpp_board_model",
    "suggest_odbpp_ports",
]
