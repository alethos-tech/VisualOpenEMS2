"""Optional Model Context Protocol (MCP) server for VisualopenEMS.

The package is a thin, headless layer over the existing project, patch,
preflight and mesh modules.  It does not import Qt and does not start the GUI.

The prototype exposes the project lifecycle, geometry import, mesh
validation/refinement, asynchronous solver jobs and sweeps, result/export
helpers and deterministic diagnosis.  See ``docs/MCP_PROTOTYPE_DE.md`` and
``docs/MCP_PROTOTYPE_EN.md``.
"""

from __future__ import annotations

__all__ = ["__version__"]

__version__ = "0.2.2"
