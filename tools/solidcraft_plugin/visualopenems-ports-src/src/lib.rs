wit_bindgen::generate!({ path: "wit", world: "command-plugin" });

use craft::plugin::commands;
use craft::plugin::types::{CommandFailure, FieldFailure, PluginError};
use exports::craft::plugin::entry::Guest;
use serde_json::{json, Value};

const METADATA_KEY: &str = "com.visualopenems.ports";
const METADATA_FORMAT: &str = "visualopenems-ports-v1";

struct Plugin;

fn invalid(field: &str, reason: impl ToString) -> PluginError {
    PluginError::InvalidInput(FieldFailure {
        field: field.into(),
        reason: reason.to_string(),
    })
}

fn command_failed(command: &str, reason: impl ToString) -> PluginError {
    PluginError::CommandFailed(CommandFailure {
        command: command.into(),
        reason: reason.to_string(),
    })
}

fn run_json(command: &str, args: Value) -> Result<Value, PluginError> {
    let reply = commands::run(command, &args.to_string())?;
    serde_json::from_str(&reply).map_err(|error| command_failed(command, error))
}

fn metadata() -> Result<Value, PluginError> {
    let reply = run_json("document.metadata", json!({}))?;
    Ok(reply
        .get("metadata")
        .cloned()
        .unwrap_or_else(|| json!({})))
}

fn port_block(metadata: &Value) -> Value {
    metadata
        .get(METADATA_KEY)
        .filter(|value| value.is_object())
        .cloned()
        .unwrap_or_else(|| json!({"format": METADATA_FORMAT, "units": "mm", "ports": []}))
}

fn port_list(block: &Value) -> Vec<Value> {
    block
        .get("ports")
        .and_then(|value| value.as_array())
        .map(|items| {
            items
                .iter()
                .filter(|item| item.is_object())
                .cloned()
                .collect()
        })
        .unwrap_or_default()
}

fn face_name(item: &Value) -> Option<String> {
    for key in ["face", "name", "face_name"] {
        if let Some(text) = item.get(key).and_then(|value| value.as_str()) {
            if !text.trim().is_empty() {
                return Some(text.trim().to_string());
            }
        }
    }
    None
}

fn selection_faces() -> Result<Vec<Value>, PluginError> {
    let reply = run_json("selection.get", json!({"detail": true}))?;
    let items = reply
        .get("items")
        .and_then(|value| value.as_array())
        .cloned()
        .unwrap_or_default();
    let mut faces = Vec::new();
    for item in items {
        let kind = item
            .get("kind")
            .or_else(|| item.get("type"))
            .and_then(|value| value.as_str())
            .unwrap_or("");
        if kind != "face" {
            continue;
        }
        let body = item
            .get("body")
            .and_then(|value| value.as_str())
            .unwrap_or("")
            .trim()
            .to_string();
        if body.is_empty() {
            continue;
        }
        if let Some(name) = face_name(&item) {
            faces.push(json!({"body": body, "name": name}));
        }
    }
    Ok(faces)
}

fn explicit_faces(value: &Value) -> Result<Vec<Value>, PluginError> {
    let Some(items) = value.as_array() else {
        return Err(invalid("faces", "faces must be a list of BODY|FACE strings"));
    };
    let mut faces = Vec::new();
    for item in items {
        let Some(text) = item.as_str() else {
            return Err(invalid("faces", "each face must be a BODY|FACE string"));
        };
        let Some((body, name)) = text.split_once('|') else {
            return Err(invalid("faces", "each face must be written BODY|FACE"));
        };
        if body.trim().is_empty() || name.trim().is_empty() {
            return Err(invalid("faces", "body and face name must not be empty"));
        }
        faces.push(json!({"body": body.trim(), "name": name.trim()}));
    }
    Ok(faces)
}

fn collect_faces(params: &Value) -> Result<Vec<Value>, PluginError> {
    let faces = match params.get("faces") {
        Some(value) if !value.is_null() => explicit_faces(value)?,
        _ => selection_faces()?,
    };
    if faces.is_empty() {
        return Err(invalid(
            "faces",
            "select one or two faces in SolidCraft (or pass BODY|FACE entries)",
        ));
    }
    if faces.len() > 2 {
        return Err(invalid("faces", "select at most two faces"));
    }
    Ok(faces)
}

fn optional_number(params: &Value, key: &str) -> Option<f64> {
    params.get(key).and_then(|value| value.as_f64())
}

fn set_port(params: &Value) -> Result<Value, PluginError> {
    let name = params
        .get("name")
        .and_then(|value| value.as_str())
        .unwrap_or("")
        .trim();
    if name.is_empty() {
        return Err(invalid("name", "port name must not be empty"));
    }
    let port_type = params
        .get("type")
        .and_then(|value| value.as_str())
        .unwrap_or("lumped")
        .trim();
    if !["lumped", "msl", "rect_waveguide", "circ_waveguide"].contains(&port_type) {
        return Err(invalid(
            "type",
            "use lumped, msl, rect_waveguide or circ_waveguide",
        ));
    }
    let faces = collect_faces(params)?;
    let mut port = json!({
        "name": name,
        "type": port_type,
        "faces": faces,
        "resistance": optional_number(params, "resistance").unwrap_or(50.0),
        "excite": params.get("excite").and_then(|value| value.as_bool()).unwrap_or(false),
        "reverse": params.get("reverse").and_then(|value| value.as_bool()).unwrap_or(false),
    });
    let object = port.as_object_mut().expect("port object");
    for key in ["prop_direction", "exc_direction", "wg_mode", "metal", "notes"] {
        if let Some(text) = params.get(key).and_then(|value| value.as_str()) {
            if !text.trim().is_empty() {
                object.insert(key.into(), json!(text.trim()));
            }
        }
    }
    for key in ["wg_a", "wg_b", "wg_radius", "sparam_ref_z0"] {
        if let Some(number) = optional_number(params, key) {
            object.insert(key.into(), json!(number));
        }
    }
    if let Some(text) = params
        .get("sparam_ref_mode")
        .and_then(|value| value.as_str())
    {
        if !text.trim().is_empty() {
            object.insert("sparam_ref_mode".into(), json!(text.trim()));
        }
    }

    let metadata = metadata()?;
    let old_block = port_block(&metadata);
    let mut ports = port_list(&old_block);
    ports.retain(|item| {
        item.get("name")
            .and_then(|value| value.as_str())
            .map(|text| !text.eq_ignore_ascii_case(name))
            .unwrap_or(true)
    });
    ports.push(port.clone());
    let block = json!({
        "format": METADATA_FORMAT,
        "units": "mm",
        "ports": ports,
    });
    run_json(
        "document.metadata.set",
        json!({"key": METADATA_KEY, "value": block}),
    )?;
    Ok(json!({
        "port": port,
        "face_count": port.get("faces").and_then(|value| value.as_array()).map(|items| items.len()).unwrap_or(0),
        "metadata_key": METADATA_KEY,
    }))
}

fn list_ports() -> Result<Value, PluginError> {
    let metadata = metadata()?;
    Ok(port_block(&metadata))
}

fn remove_port(params: &Value) -> Result<Value, PluginError> {
    let name = params
        .get("name")
        .and_then(|value| value.as_str())
        .unwrap_or("")
        .trim();
    if name.is_empty() {
        return Err(invalid("name", "port name must not be empty"));
    }
    let metadata = metadata()?;
    let old_block = port_block(&metadata);
    let before = port_list(&old_block);
    let ports: Vec<Value> = before
        .iter()
        .filter(|item| {
            item.get("name")
                .and_then(|value| value.as_str())
                .map(|text| !text.eq_ignore_ascii_case(name))
                .unwrap_or(true)
        })
        .cloned()
        .collect();
    let removed = before.len().saturating_sub(ports.len());
    let block = json!({
        "format": METADATA_FORMAT,
        "units": "mm",
        "ports": ports,
    });
    run_json(
        "document.metadata.set",
        json!({"key": METADATA_KEY, "value": block}),
    )?;
    Ok(json!({"removed": removed, "ports": block["ports"]}))
}

impl Guest for Plugin {
    fn execute(entry: String, params: String) -> Result<String, PluginError> {
        let params: Value =
            serde_json::from_str(&params).map_err(|error| invalid("params", error))?;
        let reply = match entry.as_str() {
            "set-port" => set_port(&params)?,
            "list-ports" => list_ports()?,
            "remove-port" => remove_port(&params)?,
            _ => return Err(invalid("entry", format!("unknown entry {entry}"))),
        };
        Ok(reply.to_string())
    }
}

export!(Plugin);
