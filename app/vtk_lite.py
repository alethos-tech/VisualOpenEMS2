"""Load only the VTK modules VisualopenEMS uses, not the whole library.

``import vtk`` imports every compiled VTK module: about 160 extension modules
and some 300 MB of DLLs. On Windows, where on-access antivirus scanning checks
each DLL as it is mapped, that was measured at well over five minutes. Done on
the GUI thread, it froze the window ("not responding") the first time the Field
Viewer or the 3D Design view was shown and when field dumps were converted
after a run.

``load()`` imports only the modules that provide the classes the app uses, plus
the two that register the OpenGL render window and the font renderer, and
returns a module-like namespace with the same attribute names as ``vtk``. So
callers keep writing ``vtk.vtkActor()``.

A name outside that set still works: it falls back to the full ``import vtk``
(slow, but correct) and prints the name, so the set below can be extended.
``tests/test_vtk_lite.py`` checks that every ``vtk.vtk*`` name used under
``app/`` is covered.

The imports are written out statically, not built from strings, so that
PyInstaller (``build_exe.py``) still finds and bundles these modules.
"""

from __future__ import annotations

import types
from typing import Any

_namespace: types.ModuleType | None = None


class _VtkNamespace(types.ModuleType):
    """Module-like holder of the light VTK classes, with a full-import fallback."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__"):
            raise AttributeError(name)
        print(
            f"vtk_lite: {name!r} is not in the light VTK set; "
            "importing the full vtk package (slow)"
        )
        import vtk as _full_vtk

        value = getattr(_full_vtk, name)
        setattr(self, name, value)
        return value


def load() -> types.ModuleType:
    """Return the light VTK namespace, importing its modules on the first call."""
    global _namespace
    if _namespace is not None:
        return _namespace

    # Modules that provide the classes used under app/.
    from vtkmodules import (
        vtkCommonCore,
        vtkCommonDataModel,
        vtkFiltersCore,
        vtkFiltersFlowPaths,
        vtkFiltersModeling,
        vtkFiltersSources,
        vtkInteractionStyle,
        vtkInteractionWidgets,
        vtkIOImage,
        vtkIOLegacy,
        vtkIOXML,
        vtkRenderingAnnotation,
        vtkRenderingCore,
    )

    # Object-factory registrations: the OpenGL render window and text rendering.
    import vtkmodules.vtkRenderingFreeType  # noqa: F401
    import vtkmodules.vtkRenderingOpenGL2  # noqa: F401

    namespace = _VtkNamespace("vtk_lite")
    for module in (
        vtkCommonCore,
        vtkCommonDataModel,
        vtkFiltersCore,
        vtkFiltersFlowPaths,
        vtkFiltersModeling,
        vtkFiltersSources,
        vtkInteractionStyle,
        vtkInteractionWidgets,
        vtkIOImage,
        vtkIOLegacy,
        vtkIOXML,
        vtkRenderingAnnotation,
        vtkRenderingCore,
    ):
        for name in dir(module):
            if name.startswith(("vtk", "VTK_")):
                setattr(namespace, name, getattr(module, name))
    _namespace = namespace
    return namespace
