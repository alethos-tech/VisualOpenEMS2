# VisualopenEMS Ports — SolidCraft plugin

Native SolidCraft command plugin for ports stored in the design metadata
`com.visualopenems.ports`. It writes the same block as
`tools/solidcraft_ports.py` and consumes the faces selected in SolidCraft.

## Entries

| Entry | Effect | What it does |
|---|---|---|
| `set-port` | edit | Reads the selected face(s) (or `BODY\|FACE` entries), writes a port definition |
| `list-ports` | edit (read-only behavior) | Returns the stored port block |
| `remove-port` | edit | Removes one port by name |

`list-ports` is declared `edit` because SolidCraft classifies
`document.metadata` as an edit command; it does not change the design.

## Build

Requires Rust with `wasm32-unknown-unknown` and `wasm-tools`.

```powershell
cargo build --release --target wasm32-unknown-unknown --manifest-path visualopenems-ports-src/Cargo.toml
wasm-tools component new `
  visualopenems-ports-src/target/wasm32-unknown-unknown/release/visualopenems_ports.wasm `
  -o visualopenems-ports/visualopenems-ports.wasm
solidcraft-cli plugin check visualopenems-ports
solidcraft-cli plugin test visualopenems-ports --require-cases
```

The WIT file is copied from SolidCraft v0.53.0
(`crates/craft-plugin/wit/plugin.wit`, package `craft:plugin@0.2.0`).

## Install

In SolidCraft: **Preferences → Plugins → Install plugin…** and pick
`visualopenems-ports.zip` (not the `tests` folder). The entries appear in the
**Model** ribbon and the **Plugins** menu.

## Use

1. Select one face in SolidCraft (or two faces for a lumped port between their
   centroids).
2. Run **VisualopenEMS Ports → set-port**.
3. Set name, type, resistance and `excite`; leave **Faces** empty to use the
   current selection, or enter `BODY|FACE` entries for automation.
4. Export the handoff package with `tools/solidcraft_export.py`; the ports are
   resolved from the current faces and written to the manifest.

The exporter rejects a port whose face no longer exists instead of guessing.
