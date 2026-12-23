"""Capability probes for the openEMS/CSXCAD stack.

The GUI's embedded preview always runs on CSXCAD 0.6.3 / openEMS 0.0.36.
Simulation runs use the external Python selected in Settings, which may be
0.37.  Capabilities are detected with ``hasattr``/``dir`` probes instead of
version strings: 0.37 adds ports and material properties, while most of the
geometry API is shared by both versions.

Nothing here imports Qt, so the module is usable from the GUI, the generated
run-script preflight and plain tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any


from app.models.port_specs import PORT_SPECS


#: Port type stored in ``Project.ports`` -> method on the FDTD object.
#: Derived from the single port registry so new ports cannot drift between the
#: dialog, generator and capability probe.
PORT_METHODS: dict[str, str] = {
    kind: str(spec.method)
    for kind, spec in PORT_SPECS.items()
    if spec.method
}

#: Primitive kind stored in ``Project.primitives`` -> method on a CSX property.
PRIMITIVE_METHODS: dict[str, str] = {
    "box": "AddBox",
    "cylinder": "AddCylinder",
    "cylindrical_shell": "AddCylindricalShell",
    "sphere": "AddSphere",
    "spherical_shell": "AddSphericalShell",
    "polygon": "AddPolygon",
    "rotpoly": "AddRotPoly",
    "wire": "AddWire",
    "curve": "AddCurve",
}

#: Material capability -> method on ContinuousStructure (0.37 additions).
MATERIAL_METHODS: dict[str, str] = {
    "absorbing_bc": "AddAbsorbingBC",
    "disc_material": "AddDiscMaterial",
}

#: Geometry handled by dedicated builder code rather than one Add* call.
_PRIMITIVE_ALWAYS_SUPPORTED = frozenset({"lumped", "stl"})

#: Port types that only exist in openEMS >= 0.37.  Projects using one of these
#: pay for the subprocess capability probe; everything else skips it.
EXTENDED_PORT_TYPES = frozenset(
    kind for kind, spec in PORT_SPECS.items() if spec.extended
)

#: Project primitive kinds that need a 0.37-only API.  MultiBox is emulated
#: with ordinary boxes, so it is intentionally not listed here yet.
EXTENDED_PRIMITIVE_KINDS: frozenset[str] = frozenset()


def needs_extended_probe(project: Any) -> bool:
    """True when a project uses a feature that is not in the 0.36 core API."""
    for port in getattr(project, "ports", []) or []:
        if bool(getattr(port, "active", True)) and str(
            getattr(port, "type", "")
        ) in EXTENDED_PORT_TYPES:
            return True
    for prim in getattr(project, "primitives", None) or []:
        if str(prim.get("kind", "box")) in EXTENDED_PRIMITIVE_KINDS:
            return True
    return False

_PROBE_SOURCE = r"""
import json
import sys


def _version(module, name):
    value = getattr(module, "__version__", "")
    if value:
        return str(value)
    try:
        from importlib.metadata import version

        return version(name)
    except Exception:
        return ""


def _names(obj):
    return sorted(n for n in dir(obj) if not n.startswith("_"))


try:
    import CSXCAD
    import openEMS
    from openEMS.openEMS import openEMS as FDTD

    csx = CSXCAD.ContinuousStructure()
    prop = csx.AddMetal("__visualopenems_capability_probe__")
    payload = {
        "ok": True,
        "python": sys.version.split()[0],
        "openems": _version(openEMS, "openEMS"),
        "csxcad": _version(CSXCAD, "CSXCAD"),
        "openems_file": getattr(openEMS, "__file__", ""),
        "csxcad_file": getattr(CSXCAD, "__file__", ""),
        "fdtd_methods": [n for n in _names(FDTD) if n.startswith("Add")],
        "primitive_methods": [n for n in _names(prop) if n.startswith("Add")],
        "csx_methods": [n for n in _names(csx) if n.startswith("Add")],
    }
    print(json.dumps(payload))
except Exception as exc:
    print(json.dumps({"ok": False, "python": sys.version.split()[0],
                      "error": repr(exc)}))
"""


@dataclass(frozen=True)
class EngineCapabilities:
    """What one openEMS installation can actually build and run."""

    openems: str = ""
    csxcad: str = ""
    python: str = ""
    openems_file: str = ""
    csxcad_file: str = ""
    source: str = "unknown"  # "embedded" | "external" | "unknown"
    fdtd_methods: frozenset[str] = field(default_factory=frozenset)
    primitive_methods: frozenset[str] = field(default_factory=frozenset)
    csx_methods: frozenset[str] = field(default_factory=frozenset)
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error

    @classmethod
    def from_payload(
        cls, payload: dict[str, Any], *, source: str = "external"
    ) -> "EngineCapabilities":
        if not payload.get("ok"):
            return cls(
                python=str(payload.get("python") or ""),
                source=source,
                error=str(payload.get("error") or "unknown probe error"),
            )
        return cls(
            openems=str(payload.get("openems") or ""),
            csxcad=str(payload.get("csxcad") or ""),
            python=str(payload.get("python") or ""),
            openems_file=str(payload.get("openems_file") or ""),
            csxcad_file=str(payload.get("csxcad_file") or ""),
            source=source,
            fdtd_methods=frozenset(payload.get("fdtd_methods") or ()),
            primitive_methods=frozenset(payload.get("primitive_methods") or ()),
            csx_methods=frozenset(payload.get("csx_methods") or ()),
        )

    def supports_port(self, port_type: str) -> bool:
        kind = str(port_type or "").strip().lower()
        method = PORT_METHODS.get(kind)
        if kind == "waveguide":
            # AddWaveGuidePort exists in 0.36 too, but only 0.37 takes the
            # mode files the 2-D mode solver writes; AddCoaxialPort marks 0.37.
            return bool(
                method in self.fdtd_methods and "AddCoaxialPort" in self.fdtd_methods
            )
        return bool(method and method in self.fdtd_methods)

    def supports_primitive(self, kind: str) -> bool:
        kind = str(kind or "box").strip().lower()
        if kind in _PRIMITIVE_ALWAYS_SUPPORTED:
            return True
        method = PRIMITIVE_METHODS.get(kind)
        return bool(method and method in self.primitive_methods)

    def supports_material(self, feature: str) -> bool:
        method = MATERIAL_METHODS.get(str(feature or "").strip().lower())
        return bool(method and method in self.csx_methods)

    def missing_for_project(self, project: Any) -> list[str]:
        """Human-readable features the selected engine cannot provide."""
        missing: list[str] = []
        for port in getattr(project, "ports", []) or []:
            if not bool(getattr(port, "active", True)):
                continue
            if not self.supports_port(getattr(port, "type", "")):
                missing.append(
                    f"port '{getattr(port, 'name', '?')}' ({getattr(port, 'type', '?')})"
                )
        for prim in getattr(project, "primitives", None) or []:
            kind = str(prim.get("kind", "box"))
            if not self.supports_primitive(kind):
                missing.append(f"primitive '{prim.get('name', '?')}' ({kind})")
        return missing

    def summary(self) -> str:
        if self.error:
            return f"probe failed: {self.error}"
        extra = sum(
            1
            for method in (
                "AddCoaxialPort",
                "AddStripLinePort",
                "AddCPWPort",
                "AddCurvePort",
                "AddCircWaveGuidePort",
            )
            if method in self.fdtd_methods
        )
        text = (
            f"openEMS {self.openems or '?'} / CSXCAD {self.csxcad or '?'} "
            f"({self.python or '?'})"
        )
        if extra:
            text += f", {extra} extended port API(s)"
        return text


def _caps_from_modules(source: str) -> EngineCapabilities:
    try:
        import CSXCAD
        import openEMS
        from openEMS.openEMS import openEMS as FDTD
    except Exception as exc:  # noqa: BLE001 - no importable stack
        return EngineCapabilities(source=source, error=repr(exc))

    def names(obj: Any, prefix: str = "") -> list[str]:
        return sorted(
            n for n in dir(obj) if not n.startswith("_") and n.startswith(prefix)
        )

    try:
        csx = CSXCAD.ContinuousStructure()
        prop = csx.AddMetal("__visualopenems_capability_probe__")
    except Exception as exc:  # noqa: BLE001 - broken bindings/DLLs
        return EngineCapabilities(
            python=sys.version.split()[0],
            source=source,
            error=repr(exc),
        )

    def version(module: Any, name: str) -> str:
        value = getattr(module, "__version__", "")
        if value:
            return str(value)
        try:
            from importlib.metadata import version as dist_version

            return dist_version(name)
        except Exception:  # noqa: BLE001 - metadata optional
            return ""

    return EngineCapabilities(
        openems=version(openEMS, "openEMS"),
        csxcad=version(CSXCAD, "CSXCAD"),
        python=sys.version.split()[0],
        openems_file=str(getattr(openEMS, "__file__", "") or ""),
        csxcad_file=str(getattr(CSXCAD, "__file__", "") or ""),
        source=source,
        fdtd_methods=frozenset(names(FDTD, "Add")),
        primitive_methods=frozenset(names(prop, "Add")),
        csx_methods=frozenset(names(csx, "Add")),
    )


def probe_local(*, source: str = "embedded") -> EngineCapabilities:
    """Capabilities of the openEMS package imported by this process."""
    return _caps_from_modules(source)


def probe_external(
    python_path: str | Path,
    openems_root: str | Path | None = None,
    *,
    timeout: float = 30.0,
) -> EngineCapabilities:
    """Run the capability probe in the selected simulation Python."""
    python = Path(str(python_path or "").strip())
    if not python.is_file():
        return EngineCapabilities(
            source="external",
            error=f"Simulation Python not found: {python_path or '(empty)'}",
        )

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    root_text = str(openems_root or "").strip()
    if root_text:
        root = Path(root_text)
        if root.is_dir():
            env["PATH"] = str(root) + os.pathsep + env.get("PATH", "")

    kwargs: dict[str, Any] = dict(
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
    )
    try:
        from app.winproc import hidden_console_kwargs

        extra = hidden_console_kwargs()
    except Exception:  # noqa: BLE001 - non-Windows/standalone test
        extra = {}
    try:
        proc = subprocess.run(
            [str(python), "-c", _PROBE_SOURCE], **kwargs, **extra
        )
    except OSError:
        proc = subprocess.run([str(python), "-c", _PROBE_SOURCE], **kwargs)

    for line in reversed((proc.stdout or "").strip().splitlines()):
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict):
            return EngineCapabilities.from_payload(payload, source="external")
    detail = (proc.stderr or proc.stdout or "").strip()
    return EngineCapabilities(
        source="external",
        error=f"no probe result (exit {proc.returncode}): {detail[:1200]}",
    )


def probe_script() -> str:
    """The self-contained probe source (kept public for diagnostics/tests)."""
    return _PROBE_SOURCE


def missing_features(
    capabilities: EngineCapabilities, project: Any
) -> list[str]:
    """Alias with a discoverable name for GUI/preflight callers."""
    return capabilities.missing_for_project(project)
