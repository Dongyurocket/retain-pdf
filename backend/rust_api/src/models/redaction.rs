use std::collections::BTreeMap;

use serde_json::{Map, Value};

use super::input::ResolvedJobSpec;

const REDACTED_SECRET: &str = "[REDACTED]";

// Case-insensitive JSON/option keys treated as sensitive credentials across
// `ocr.options`, `translation.options` (including nested headers), stage specs,
// persisted job JSON, and diagnostic payloads.
const SENSITIVE_KEY_NAMES: &[&str] = &[
    "api_key",
    "mineru_token",
    "paddle_token",
    "credential",
    "token",
    "secret",
    "password",
    "authorization",
    "x-api-key",
    "access_token",
    "auth_token",
    "bearer_token",
];

pub fn is_sensitive_option_key(key: &str) -> bool {
    let normalized = key.trim().to_ascii_lowercase();
    SENSITIVE_KEY_NAMES.contains(&normalized.as_str())
}

fn push_secret(values: &mut Vec<String>, candidate: &str) {
    let trimmed = candidate.trim();
    if !trimmed.is_empty() && !values.iter().any(|existing| existing == trimmed) {
        values.push(trimmed.to_string());
    }
}

fn collect_secrets_from_value(value: &Value, values: &mut Vec<String>) {
    match value {
        Value::Object(map) => {
            for (key, item) in map {
                if is_sensitive_option_key(key) {
                    if let Some(text) = item.as_str() {
                        push_secret(values, text);
                        // Also capture the raw token when formatted as "Bearer <token>".
                        if let Some(bearer) = text
                            .trim()
                            .strip_prefix("Bearer ")
                            .or_else(|| text.trim().strip_prefix("bearer "))
                        {
                            push_secret(values, bearer);
                        }
                    } else {
                        collect_secrets_from_value(item, values);
                    }
                } else {
                    collect_secrets_from_value(item, values);
                }
            }
        }
        Value::Array(items) => {
            for item in items {
                collect_secrets_from_value(item, values);
            }
        }
        _ => {}
    }
}

fn collect_secrets_from_options(options: &BTreeMap<String, Value>, values: &mut Vec<String>) {
    for (key, item) in options {
        if is_sensitive_option_key(key) {
            if let Some(text) = item.as_str() {
                push_secret(values, text);
                if let Some(bearer) = text
                    .trim()
                    .strip_prefix("Bearer ")
                    .or_else(|| text.trim().strip_prefix("bearer "))
                {
                    push_secret(values, bearer);
                }
            } else {
                collect_secrets_from_value(item, values);
            }
        } else {
            collect_secrets_from_value(item, values);
        }
    }
}

pub fn sensitive_values(spec: &ResolvedJobSpec) -> Vec<String> {
    let mut values = Vec::new();
    push_secret(&mut values, &spec.translation.api_key);
    push_secret(&mut values, &spec.ocr.mineru_token);
    push_secret(&mut values, &spec.ocr.paddle_token);
    collect_secrets_from_options(&spec.ocr.options, &mut values);
    collect_secrets_from_options(&spec.translation.options, &mut values);
    values
}

pub fn redact_text(text: &str, secrets: &[String]) -> String {
    let mut redacted = text.to_string();
    for secret in secrets {
        if !secret.is_empty() {
            redacted = redacted.replace(secret, REDACTED_SECRET);
        }
    }
    redacted
}

pub fn redact_optional_text(value: Option<&str>, secrets: &[String]) -> Option<String> {
    value.map(|text| redact_text(text, secrets))
}

pub fn redact_json_value(value: &Value, secrets: &[String]) -> Value {
    match value {
        Value::Object(map) => Value::Object(redact_json_object(map, secrets)),
        Value::Array(items) => Value::Array(
            items
                .iter()
                .map(|item| redact_json_value(item, secrets))
                .collect(),
        ),
        Value::String(text) => Value::String(redact_text(text, secrets)),
        _ => value.clone(),
    }
}

fn redact_json_object(map: &Map<String, Value>, secrets: &[String]) -> Map<String, Value> {
    let mut redacted = Map::with_capacity(map.len());
    for (key, value) in map {
        let next = if is_sensitive_option_key(key) && value.is_string() {
            Value::String(String::new())
        } else {
            redact_json_value(value, secrets)
        };
        redacted.insert(key.clone(), next);
    }
    redacted
}

pub fn strip_sensitive_keys_in_value(value: &Value, secrets: &[String]) -> Value {
    match value {
        Value::Object(map) => {
            let mut cleaned = Map::with_capacity(map.len());
            for (key, item) in map {
                if is_sensitive_option_key(key) {
                    continue;
                }
                cleaned.insert(key.clone(), strip_sensitive_keys_in_value(item, secrets));
            }
            Value::Object(cleaned)
        }
        Value::Array(items) => Value::Array(
            items
                .iter()
                .map(|item| strip_sensitive_keys_in_value(item, secrets))
                .collect(),
        ),
        Value::String(text) => Value::String(redact_text(text, secrets)),
        _ => value.clone(),
    }
}

pub fn strip_sensitive_option_keys(
    options: &BTreeMap<String, Value>,
    secrets: &[String],
) -> BTreeMap<String, Value> {
    options
        .iter()
        .filter(|(key, _)| !is_sensitive_option_key(key))
        .map(|(key, value)| (key.clone(), strip_sensitive_keys_in_value(value, secrets)))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::models::CreateJobInput;

    #[test]
    fn sensitive_values_collects_ocr_option_sourced_credentials() {
        let mut input = CreateJobInput::default();
        input.ocr.options.insert(
            "credential".to_string(),
            Value::String("opt-cred-1".to_string()),
        );
        input.ocr.options.insert(
            "token".to_string(),
            Value::String("opt-token-2".to_string()),
        );
        input.ocr.options.insert(
            "api_key".to_string(),
            Value::String("  opt-api-key-3  ".to_string()),
        );
        // Non-string / empty values must not produce bogus secrets.
        input
            .ocr
            .options
            .insert("credential_extra".to_string(), Value::Bool(true));
        input
            .ocr
            .options
            .insert("token_empty".to_string(), Value::String(String::new()));

        let spec = ResolvedJobSpec::from_input(input);
        let secrets = sensitive_values(&spec);

        assert!(secrets.contains(&"opt-cred-1".to_string()));
        assert!(secrets.contains(&"opt-token-2".to_string()));
        // Values are trimmed before being treated as secrets.
        assert!(secrets.contains(&"opt-api-key-3".to_string()));

        let text = redact_text(
            "cred=opt-cred-1 token=opt-token-2 key=opt-api-key-3",
            &secrets,
        );
        assert!(!text.contains("opt-cred-1"));
        assert!(!text.contains("opt-token-2"));
        assert!(!text.contains("opt-api-key-3"));
        assert!(text.contains(REDACTED_SECRET));
    }

    #[test]
    fn sensitive_values_ignores_keys_outside_the_known_credential_set() {
        let mut input = CreateJobInput::default();
        input.ocr.options.insert(
            "unrelated".to_string(),
            Value::String("not-a-secret".to_string()),
        );

        let spec = ResolvedJobSpec::from_input(input);
        let secrets = sensitive_values(&spec);

        assert!(!secrets.contains(&"not-a-secret".to_string()));
    }

    #[test]
    fn sensitive_values_and_strip_cover_translation_options_and_nested_headers() {
        let mut input = CreateJobInput::default();
        input.translation.options.insert(
            "api_key".to_string(),
            Value::String("sk-trans-opt-1".to_string()),
        );
        input.translation.options.insert(
            "extra_headers".to_string(),
            serde_json::json!({
                "Authorization": "Bearer sk-header-secret-2",
                "X-Custom": "safe-value"
            }),
        );
        input.translation.options.insert(
            "safe_note".to_string(),
            Value::String("echo sk-trans-opt-1".to_string()),
        );

        let spec = ResolvedJobSpec::from_input(input);
        let secrets = sensitive_values(&spec);
        assert!(secrets.contains(&"sk-trans-opt-1".to_string()));
        assert!(secrets.contains(&"Bearer sk-header-secret-2".to_string()));
        assert!(secrets.contains(&"sk-header-secret-2".to_string()));

        let stripped = strip_sensitive_option_keys(&spec.translation.options, &secrets);
        assert!(!stripped.contains_key("api_key"));
        assert_eq!(stripped["extra_headers"].get("Authorization"), None);
        assert_eq!(stripped["extra_headers"]["X-Custom"], "safe-value");
        assert_eq!(stripped["safe_note"], "echo [REDACTED]");
    }
}
