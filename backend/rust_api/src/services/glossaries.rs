use std::collections::HashMap;
use std::io::{Cursor, Read};

use crate::db::Db;
use crate::error::AppError;
use crate::models::api::ListGlossariesQuery;
use crate::models::domain::{build_glossary_id, now_iso, GlossaryRecord};
use crate::models::request::{
    CreateJobInput, GlossaryCsvParseInput, GlossaryEntryInput, GlossaryUpsertInput,
    GlossaryXlsxParseInput,
};
use base64::Engine as _;

const MAX_GLOSSARY_ENTRIES: usize = 1000;
const MAX_GLOSSARY_NAME_LEN: usize = 120;
const MAX_GLOSSARY_TERM_LEN: usize = 200;
const MAX_GLOSSARY_NOTE_LEN: usize = 500;
const MAX_GLOSSARY_XLSX_BYTES: usize = 1024 * 1024;
const MAX_GLOSSARY_XLSX_EXPANDED_BYTES: u64 = 8 * 1024 * 1024;
const MAX_GLOSSARY_XLSX_FILES: usize = 128;

pub fn create_glossary(db: &Db, input: &GlossaryUpsertInput) -> Result<GlossaryRecord, AppError> {
    let name = normalize_glossary_name(&input.name)?;
    let entries = normalize_glossary_entries(
        &input
            .entries
            .iter()
            .map(|entry| GlossaryEntryInput {
                source: entry.source.clone(),
                target: entry.target.clone().unwrap_or_default(),
                note: entry.note.clone().unwrap_or_default(),
                level: entry.level.clone().unwrap_or_default(),
                match_mode: entry.match_mode.clone().unwrap_or_default(),
                context: entry.context.clone().unwrap_or_default(),
            })
            .collect::<Vec<_>>(),
    )?;
    let description =
        normalize_glossary_description(input.description.as_deref().unwrap_or_default())?;
    let source_lang = normalize_glossary_lang(input.source_lang.as_deref().unwrap_or_default())?;
    let target_lang = normalize_glossary_lang(input.target_lang.as_deref().unwrap_or_default())?;
    let now = now_iso();
    let record = GlossaryRecord {
        glossary_id: build_glossary_id(),
        name,
        description,
        source_lang,
        target_lang,
        enabled: input.enabled.unwrap_or(true),
        entries,
        created_at: now.clone(),
        updated_at: now,
    };
    db.save_glossary(&record)?;
    Ok(record)
}

pub fn update_glossary(
    db: &Db,
    glossary_id: &str,
    input: &GlossaryUpsertInput,
) -> Result<GlossaryRecord, AppError> {
    let previous = load_glossary_or_404(db, glossary_id)?;
    let expected = input
        .expected_updated_at
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty());
    if expected.is_some_and(|expected| expected != previous.updated_at) {
        return Err(glossary_changed(glossary_id, &previous.updated_at));
    }
    let record = GlossaryRecord {
        name: normalize_glossary_name(&input.name)?,
        description: input
            .description
            .as_deref()
            .map(normalize_glossary_description)
            .transpose()?
            .unwrap_or(previous.description.clone()),
        source_lang: input
            .source_lang
            .as_deref()
            .map(normalize_glossary_lang)
            .transpose()?
            .unwrap_or(previous.source_lang.clone()),
        target_lang: input
            .target_lang
            .as_deref()
            .map(normalize_glossary_lang)
            .transpose()?
            .unwrap_or(previous.target_lang.clone()),
        enabled: input.enabled.unwrap_or(previous.enabled),
        entries: normalize_glossary_entries(
            &input
                .entries
                .iter()
                .map(|entry| {
                    let previous_entry = find_previous_glossary_entry(&previous.entries, entry);
                    GlossaryEntryInput {
                        source: entry.source.clone(),
                        target: entry
                            .target
                            .clone()
                            .or_else(|| previous_entry.map(|old| old.target.clone()))
                            .unwrap_or_default(),
                        note: entry
                            .note
                            .clone()
                            .or_else(|| previous_entry.map(|old| old.note.clone()))
                            .unwrap_or_default(),
                        level: entry
                            .level
                            .clone()
                            .or_else(|| previous_entry.map(|old| old.level.clone()))
                            .unwrap_or_default(),
                        match_mode: entry
                            .match_mode
                            .clone()
                            .or_else(|| previous_entry.map(|old| old.match_mode.clone()))
                            .unwrap_or_default(),
                        context: entry
                            .context
                            .clone()
                            .or_else(|| previous_entry.map(|old| old.context.clone()))
                            .unwrap_or_default(),
                    }
                })
                .collect::<Vec<_>>(),
        )?,
        created_at: previous.created_at.clone(),
        updated_at: next_glossary_timestamp(&previous.updated_at),
        glossary_id: previous.glossary_id.clone(),
    };
    if db.update_glossary(&record, expected)? {
        return Ok(record);
    }
    let current = load_glossary_or_404(db, glossary_id)?;
    Err(glossary_changed(glossary_id, &current.updated_at))
}

fn glossary_changed(glossary_id: &str, updated_at: &str) -> AppError {
    AppError::conflict(format!(
        "glossary {glossary_id} changed elsewhere (updated_at={updated_at}); reload before saving"
    ))
}

fn next_glossary_timestamp(previous: &str) -> String {
    use chrono::{DateTime, SecondsFormat, Utc};
    let now = Utc::now();
    let next = DateTime::parse_from_rfc3339(previous)
        .map(|old| {
            let old = old.with_timezone(&Utc);
            if old >= now {
                old + chrono::Duration::milliseconds(1)
            } else {
                now
            }
        })
        .unwrap_or(now);
    next.to_rfc3339_opts(SecondsFormat::Millis, true)
}

pub fn list_glossaries(db: &Db) -> Result<Vec<GlossaryRecord>, AppError> {
    let mut items = db.list_glossaries()?;
    items.sort_by(|a, b| {
        b.updated_at
            .cmp(&a.updated_at)
            .then_with(|| a.glossary_id.cmp(&b.glossary_id))
    });
    Ok(items)
}

pub fn filter_glossaries(
    items: Vec<GlossaryRecord>,
    query: &ListGlossariesQuery,
) -> Vec<GlossaryRecord> {
    items
        .into_iter()
        .filter(|item| {
            query
                .enabled
                .map(|enabled| item.enabled == enabled)
                .unwrap_or(true)
        })
        .filter(|item| {
            query
                .source_lang
                .as_ref()
                .map(|lang| item.source_lang.eq_ignore_ascii_case(lang.trim()))
                .unwrap_or(true)
        })
        .filter(|item| {
            query
                .target_lang
                .as_ref()
                .map(|lang| item.target_lang.eq_ignore_ascii_case(lang.trim()))
                .unwrap_or(true)
        })
        .filter(|item| {
            query
                .q
                .as_ref()
                .map(|needle| {
                    let needle = needle.trim().to_lowercase();
                    !needle.is_empty()
                        && (item.name.to_lowercase().contains(&needle)
                            || item.description.to_lowercase().contains(&needle)
                            || item.glossary_id.to_lowercase().contains(&needle))
                })
                .unwrap_or(true)
        })
        .collect()
}

pub fn load_glossary_or_404(db: &Db, glossary_id: &str) -> Result<GlossaryRecord, AppError> {
    db.get_glossary(glossary_id)
        .map_err(|_| AppError::not_found(format!("glossary not found: {glossary_id}")))
}

pub fn delete_glossary(db: &Db, glossary_id: &str) -> Result<(), AppError> {
    load_glossary_or_404(db, glossary_id)?;
    db.delete_glossary(glossary_id)?;
    Ok(())
}

pub fn parse_glossary_csv(
    input: &GlossaryCsvParseInput,
) -> Result<Vec<GlossaryEntryInput>, AppError> {
    parse_glossary_text(&input.csv_text)
}

pub fn parse_glossary_xlsx(
    input: &GlossaryXlsxParseInput,
) -> Result<Vec<GlossaryEntryInput>, AppError> {
    let file_name = input.file_name.trim().to_ascii_lowercase();
    if !file_name.ends_with(".xlsx") {
        return Err(AppError::bad_request(
            "glossary import expects an .xlsx file",
        ));
    }
    let bytes = base64::engine::general_purpose::STANDARD
        .decode(&input.content_base64)
        .map_err(|_| AppError::bad_request("invalid XLSX base64 payload"))?;
    if bytes.is_empty() || bytes.len() > MAX_GLOSSARY_XLSX_BYTES {
        return Err(AppError::bad_request(
            "XLSX file must be between 1 byte and 1 MB",
        ));
    }
    let mut archive = zip::ZipArchive::new(Cursor::new(bytes))
        .map_err(|_| AppError::bad_request("invalid XLSX archive"))?;
    if archive.len() == 0 || archive.len() > MAX_GLOSSARY_XLSX_FILES {
        return Err(AppError::bad_request(
            "XLSX archive contains too many files",
        ));
    }
    let mut expanded = 0u64;
    for index in 0..archive.len() {
        let entry = archive
            .by_index(index)
            .map_err(|_| AppError::bad_request("invalid XLSX archive entry"))?;
        let name = entry.name();
        if unsafe_zip_name(name) {
            return Err(AppError::bad_request(
                "XLSX archive contains an unsafe path",
            ));
        }
        expanded = expanded.saturating_add(entry.size());
        if expanded > MAX_GLOSSARY_XLSX_EXPANDED_BYTES {
            return Err(AppError::bad_request(
                "XLSX expands beyond the 8 MB import limit",
            ));
        }
    }
    let shared_xml = read_xlsx_member(&mut archive, "xl/sharedStrings.xml")?;
    let sheet_xml = read_xlsx_member(&mut archive, "xl/worksheets/sheet1.xml")?
        .ok_or_else(|| AppError::bad_request("XLSX has no first worksheet"))?;
    let shared = shared_xml
        .as_deref()
        .map(parse_shared_strings)
        .transpose()?
        .unwrap_or_default();
    let rows = parse_worksheet(&sheet_xml, &shared)?;
    let mut writer = csv::WriterBuilder::new().from_writer(Vec::new());
    for row in rows {
        writer
            .write_record(row)
            .map_err(|err| AppError::bad_request(format!("invalid XLSX worksheet: {err}")))?;
    }
    let csv_bytes = writer
        .into_inner()
        .map_err(|err| AppError::bad_request(format!("invalid XLSX worksheet: {err}")))?;
    let csv_text = String::from_utf8(csv_bytes)
        .map_err(|_| AppError::bad_request("XLSX worksheet contains invalid text"))?;
    parse_glossary_text(&csv_text)
}

fn unsafe_zip_name(name: &str) -> bool {
    name.starts_with(['/', '\\'])
        || name.contains('\\')
        || name.split('/').any(|part| part == "..")
        || name.as_bytes().get(1) == Some(&b':')
}

fn read_xlsx_member<R: Read + std::io::Seek>(
    archive: &mut zip::ZipArchive<R>,
    name: &str,
) -> Result<Option<String>, AppError> {
    let Ok(file) = archive.by_name(name) else {
        return Ok(None);
    };
    if file.size() > MAX_GLOSSARY_XLSX_EXPANDED_BYTES {
        return Err(AppError::bad_request(
            "XLSX XML part exceeds the size limit",
        ));
    }
    let mut bytes = Vec::with_capacity(file.size() as usize);
    file.take(MAX_GLOSSARY_XLSX_EXPANDED_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| AppError::bad_request("cannot read XLSX XML part"))?;
    if bytes.len() as u64 > MAX_GLOSSARY_XLSX_EXPANDED_BYTES {
        return Err(AppError::bad_request(
            "XLSX XML part exceeds the size limit",
        ));
    }
    let xml =
        String::from_utf8(bytes).map_err(|_| AppError::bad_request("XLSX XML is not UTF-8"))?;
    if xml.contains("<!DOCTYPE") || xml.contains("<!ENTITY") {
        return Err(AppError::bad_request(
            "XLSX XML declarations are not allowed",
        ));
    }
    Ok(Some(xml))
}

fn parse_shared_strings(xml: &str) -> Result<Vec<String>, AppError> {
    let mut values = Vec::new();
    for si in xml_parts(xml, "si")? {
        let mut value = String::new();
        for text in xml_parts(si, "t")? {
            value.push_str(&decode_xml_text(text)?);
        }
        values.push(value);
        if values.len() > 100_000 {
            return Err(AppError::bad_request("XLSX has too many shared strings"));
        }
    }
    Ok(values)
}

fn parse_worksheet(xml: &str, shared: &[String]) -> Result<Vec<Vec<String>>, AppError> {
    let mut rows = Vec::new();
    for row_xml in xml_parts(xml, "row")? {
        let mut row = Vec::<String>::new();
        for (start, cell_xml) in xml_nodes(row_xml, "c")? {
            let reference = xml_attribute(start, "r").unwrap_or_default();
            let column = if reference.is_empty() {
                row.len()
            } else {
                column_index(reference)
            };
            if column >= 100 {
                return Err(AppError::bad_request("XLSX worksheet exceeds 100 columns"));
            }
            if row.len() <= column {
                row.resize(column + 1, String::new());
            }
            let kind = xml_attribute(start, "t").unwrap_or_default();
            let value = if kind == "inlineStr" {
                xml_parts(cell_xml, "t")?
                    .into_iter()
                    .map(decode_xml_text)
                    .collect::<Result<Vec<_>, _>>()?
                    .join("")
            } else {
                let raw = xml_parts(cell_xml, "v")?
                    .first()
                    .copied()
                    .unwrap_or_default();
                let decoded = decode_xml_text(raw)?;
                if kind == "s" {
                    if decoded.is_empty() {
                        String::new()
                    } else {
                        let index = decoded.parse::<usize>().map_err(|_| {
                            AppError::bad_request("invalid XLSX shared-string index")
                        })?;
                        shared.get(index).cloned().ok_or_else(|| {
                            AppError::bad_request("XLSX shared-string index is out of range")
                        })?
                    }
                } else {
                    decoded
                }
            };
            row[column] = value;
        }
        rows.push(row);
        if rows.len() > 10_000 {
            return Err(AppError::bad_request("XLSX worksheet exceeds 10000 rows"));
        }
    }
    Ok(rows)
}

fn xml_parts<'a>(xml: &'a str, tag: &str) -> Result<Vec<&'a str>, AppError> {
    Ok(xml_nodes(xml, tag)?
        .into_iter()
        .map(|(_, inner)| inner)
        .collect())
}

/// Extract bounded XML nodes while retaining their opening tags for OOXML attributes.
/// XLSX parts are size-capped before they reach this parser.
fn xml_nodes<'a>(xml: &'a str, tag: &str) -> Result<Vec<(&'a str, &'a str)>, AppError> {
    let mut parts = Vec::new();
    let mut search_from = 0usize;
    loop {
        let tail = &xml[search_from..];
        let Some(open_rel) = tail.find('<') else {
            break;
        };
        let open = search_from + open_rel;
        if xml[open..].starts_with("<!--") {
            search_from = xml[open + 4..]
                .find("-->")
                .map(|n| open + 4 + n + 3)
                .unwrap_or(xml.len());
            continue;
        }
        if xml[open..].starts_with("<!")
            || xml[open..].starts_with("<?")
            || xml[open..].starts_with("</")
        {
            search_from = xml[open..]
                .find('>')
                .map(|n| open + n + 1)
                .unwrap_or(xml.len());
            continue;
        }
        let tag_start = open + 1;
        let name_end = xml[tag_start..]
            .find(|ch: char| ch == '>' || ch.is_whitespace() || ch == '/')
            .map(|offset| tag_start + offset)
            .unwrap_or(xml.len());
        if local_xml_name(&xml[tag_start..name_end]) != tag {
            search_from = xml[name_end..]
                .find('>')
                .map(|n| name_end + n + 1)
                .unwrap_or(xml.len());
            continue;
        }
        let Some(open_end_rel) = xml[name_end..].find('>') else {
            break;
        };
        let open_end = name_end + open_end_rel;
        let start_tag = &xml[open..=open_end];
        let is_self_closing = xml[tag_start..open_end].trim_end().ends_with('/');
        if is_self_closing {
            parts.push((start_tag, ""));
            search_from = open_end + 1;
            continue;
        }
        let mut cursor = open_end + 1;
        let mut depth = 1usize;
        let content_start = cursor;
        let mut found = None;
        while cursor < xml.len() {
            let Some(rel) = xml[cursor..].find('<') else {
                break;
            };
            let next = cursor + rel;
            if xml[next..].starts_with("</") {
                let end = next + 2;
                let end_name = xml[end..].find('>').map(|n| end + n).unwrap_or(xml.len());
                if local_xml_name(xml[end..end_name].trim()) == tag {
                    depth -= 1;
                    if depth == 0 {
                        found = Some((content_start, next, end_name + 1));
                        break;
                    }
                }
                cursor = end_name.saturating_add(1);
            } else if xml[next..].starts_with("<!--") {
                cursor = xml[next + 4..]
                    .find("-->")
                    .map(|n| next + 4 + n + 3)
                    .unwrap_or(xml.len());
            } else if xml[next..].starts_with("<!") || xml[next..].starts_with("<?") {
                cursor = xml[next..]
                    .find('>')
                    .map(|n| next + n + 1)
                    .unwrap_or(xml.len());
            } else {
                let name_start = next + 1;
                let end_name = xml[name_start..]
                    .find(|ch: char| ch == '>' || ch.is_whitespace() || ch == '/')
                    .map(|n| name_start + n)
                    .unwrap_or(xml.len());
                let open_end = xml[end_name..]
                    .find('>')
                    .map(|n| end_name + n)
                    .unwrap_or(xml.len());
                let nested_self_closing = xml[name_start..open_end].trim_end().ends_with('/');
                if local_xml_name(&xml[name_start..end_name]) == tag && !nested_self_closing {
                    depth += 1;
                }
                cursor = open_end.saturating_add(1);
            }
        }
        if let Some((start, end, after)) = found {
            parts.push((start_tag, &xml[start..end]));
            search_from = after;
        } else {
            break;
        }
    }
    Ok(parts)
}

fn local_xml_name(value: &str) -> &str {
    value.rsplit(':').next().unwrap_or(value)
}

fn xml_attribute<'a>(tag: &'a str, name: &str) -> Option<&'a str> {
    let mut rest = tag.strip_prefix('<')?;
    let element_end = rest.find(char::is_whitespace)?;
    rest = &rest[element_end..];
    loop {
        rest = rest.trim_start();
        if rest.is_empty() || rest.starts_with('>') || rest.starts_with('/') {
            return None;
        }
        let name_end = rest.find(|ch: char| ch == '=' || ch.is_whitespace() || ch == '>')?;
        let attribute_name = &rest[..name_end];
        rest = rest[name_end..].trim_start();
        let rest_after_equals = rest.strip_prefix('=')?.trim_start();
        let quote = rest_after_equals.chars().next()?;
        if quote != '\'' && quote != '"' {
            return None;
        }
        let value_start = quote.len_utf8();
        let value_end = rest_after_equals[value_start..].find(quote)? + value_start;
        let value = &rest_after_equals[value_start..value_end];
        if attribute_name == name {
            return Some(value);
        }
        rest = &rest_after_equals[value_end + quote.len_utf8()..];
    }
}

fn column_index(reference: &str) -> usize {
    reference
        .chars()
        .take_while(|ch| ch.is_ascii_alphabetic())
        .fold(0usize, |value, ch| {
            value
                .saturating_mul(26)
                .saturating_add(ch.to_ascii_uppercase() as usize - 'A' as usize + 1)
        })
        .saturating_sub(1)
}

fn decode_xml_text(value: &str) -> Result<String, AppError> {
    let mut output = String::with_capacity(value.len());
    let mut rest = value;
    while let Some(start) = rest.find('&') {
        output.push_str(&rest[..start]);
        let entity_start = start + 1;
        let Some(end_rel) = rest[entity_start..].find(';') else {
            return Err(AppError::bad_request("malformed XLSX XML entity"));
        };
        let entity = &rest[entity_start..entity_start + end_rel];
        let decoded = match entity {
            "amp" => Some("&".to_string()),
            "lt" => Some("<".to_string()),
            "gt" => Some(">".to_string()),
            "quot" => Some("\"".to_string()),
            "apos" => Some("'".to_string()),
            _ if entity.starts_with("#x") => u32::from_str_radix(&entity[2..], 16)
                .ok()
                .and_then(char::from_u32)
                .map(|c| c.to_string()),
            _ if entity.starts_with('#') => entity[1..]
                .parse::<u32>()
                .ok()
                .and_then(char::from_u32)
                .map(|c| c.to_string()),
            _ => None,
        }
        .ok_or_else(|| AppError::bad_request("unsupported or invalid XLSX XML entity"))?;
        output.push_str(&decoded);
        rest = &rest[entity_start + end_rel + 1..];
    }
    output.push_str(rest);
    Ok(output)
}

pub fn resolve_task_glossary_request(
    db: &Db,
    input: &CreateJobInput,
) -> Result<CreateJobInput, AppError> {
    let mut resolved = input.clone();
    let inline_entries = normalize_glossary_entries(&input.translation.glossary_entries)?;
    resolved.translation.glossary_inline_entry_count = inline_entries.len() as i64;
    resolved.translation.glossary_inline_entries = inline_entries.clone();
    let glossary_id = input.translation.glossary_id.trim();
    if glossary_id.is_empty() {
        resolved.translation.glossary_entries = inline_entries;
        resolved.translation.glossary_name.clear();
        resolved.translation.glossary_resource_entry_count = 0;
        resolved.translation.glossary_overridden_entry_count = 0;
        return Ok(resolved);
    }

    let glossary = load_glossary_or_404(db, glossary_id)?;
    let base_entries = normalize_glossary_entries(&glossary.entries)?;
    let overridden_entry_count = count_overridden_entries(&base_entries, &inline_entries);
    let merged_entries = merge_glossary_entries(&base_entries, &inline_entries);
    if merged_entries.len() > MAX_GLOSSARY_ENTRIES {
        return Err(AppError::bad_request(format!(
            "merged glossary entry count exceeds {MAX_GLOSSARY_ENTRIES}"
        )));
    }
    resolved.translation.glossary_id = glossary.glossary_id;
    resolved.translation.glossary_name = glossary.name;
    resolved.translation.glossary_resource_entry_count = base_entries.len() as i64;
    resolved.translation.glossary_overridden_entry_count = overridden_entry_count as i64;
    resolved.translation.glossary_entries = merged_entries;
    Ok(resolved)
}

pub fn normalize_glossary_entries(
    entries: &[GlossaryEntryInput],
) -> Result<Vec<GlossaryEntryInput>, AppError> {
    let mut normalized = Vec::new();
    for entry in entries {
        let source = sanitize_csv_cell(&entry.source);
        let mut target = sanitize_csv_cell(&entry.target);
        let note = sanitize_csv_cell(&entry.note);
        let level = normalize_glossary_level(&entry.level);
        let match_mode = normalize_glossary_match_mode(&entry.match_mode);
        let context = sanitize_csv_cell(&entry.context);
        if source.is_empty() && target.is_empty() && note.is_empty() && context.is_empty() {
            continue;
        }
        if level == "preserve" && !source.is_empty() && target.is_empty() {
            target = source.clone();
        }
        if source.is_empty() || target.is_empty() {
            return Err(AppError::bad_request(
                "glossary entry requires both source and target",
            ));
        }
        if source.chars().count() > MAX_GLOSSARY_TERM_LEN {
            return Err(AppError::bad_request(format!(
                "glossary source exceeds {MAX_GLOSSARY_TERM_LEN} characters"
            )));
        }
        if target.chars().count() > MAX_GLOSSARY_TERM_LEN {
            return Err(AppError::bad_request(format!(
                "glossary target exceeds {MAX_GLOSSARY_TERM_LEN} characters"
            )));
        }
        if note.chars().count() > MAX_GLOSSARY_NOTE_LEN {
            return Err(AppError::bad_request(format!(
                "glossary note exceeds {MAX_GLOSSARY_NOTE_LEN} characters"
            )));
        }
        normalized.push(GlossaryEntryInput {
            source,
            target,
            note,
            level,
            match_mode,
            context,
        });
    }
    let deduped = dedupe_glossary_entries(normalized);
    if deduped.len() > MAX_GLOSSARY_ENTRIES {
        return Err(AppError::bad_request(format!(
            "glossary entry count exceeds {MAX_GLOSSARY_ENTRIES}"
        )));
    }
    Ok(deduped)
}

pub fn merge_glossary_entries(
    base_entries: &[GlossaryEntryInput],
    overlay_entries: &[GlossaryEntryInput],
) -> Vec<GlossaryEntryInput> {
    let mut merged = Vec::with_capacity(base_entries.len() + overlay_entries.len());
    let mut index_by_key: HashMap<(String, String, String), usize> = HashMap::new();
    for entry in base_entries.iter().chain(overlay_entries.iter()) {
        let key = glossary_entry_key(entry);
        if let Some(index) = index_by_key.get(&key).copied() {
            merged[index] = entry.clone();
        } else {
            index_by_key.insert(key, merged.len());
            merged.push(entry.clone());
        }
    }
    merged
}

fn normalize_glossary_name(name: &str) -> Result<String, AppError> {
    let normalized = name.trim();
    if normalized.is_empty() {
        return Err(AppError::bad_request("glossary name is required"));
    }
    if normalized.chars().count() > MAX_GLOSSARY_NAME_LEN {
        return Err(AppError::bad_request(format!(
            "glossary name exceeds {MAX_GLOSSARY_NAME_LEN} characters"
        )));
    }
    Ok(normalized.to_string())
}

fn normalize_glossary_description(description: &str) -> Result<String, AppError> {
    let normalized = description.trim();
    if normalized.chars().count() > 500 {
        return Err(AppError::bad_request(
            "glossary description exceeds 500 characters",
        ));
    }
    Ok(normalized.to_string())
}

fn normalize_glossary_lang(value: &str) -> Result<String, AppError> {
    let normalized = value.trim();
    if normalized.chars().count() > 64 {
        return Err(AppError::bad_request(
            "glossary language exceeds 64 characters",
        ));
    }
    Ok(normalized.to_string())
}

fn parse_glossary_text(text: &str) -> Result<Vec<GlossaryEntryInput>, AppError> {
    let text = text.trim_start_matches('\u{feff}');
    let delimiter = detect_glossary_delimiter(text);
    if delimiter == b'\t' {
        // TSV/Tab-separated text parsing (e.g. copied from Excel or simple text file)
        let mut entries = Vec::new();
        let lines: Vec<&str> = text.lines().collect();
        if lines.is_empty() {
            return Ok(Vec::new());
        }

        let header_row: Vec<String> = lines[0].split('\t').map(|s| s.trim().to_string()).collect();
        let header_map = detect_csv_header_strings(&header_row);
        let data_lines: &[&str] = if header_map.is_some() {
            &lines[1..]
        } else {
            &lines
        };

        for line in data_lines {
            let cols: Vec<String> = line.split('\t').map(|s| s.trim().to_string()).collect();
            if cols.iter().all(|s| s.trim().is_empty()) {
                continue;
            }
            let entry = parse_txt_row(&cols, header_map.as_ref())?;
            if let Some(entry) = entry {
                entries.push(entry);
            }
        }
        normalize_glossary_entries(&entries)
    } else {
        // Standard CSV parsing (comma or semicolon detected above)
        parse_glossary_csv_text_with_delimiter(text, delimiter)
    }
}

fn detect_glossary_delimiter(text: &str) -> u8 {
    let first_line = text
        .lines()
        .find(|line| !line.trim().is_empty())
        .unwrap_or_default();
    if first_line.contains('\t') && !first_line.contains(',') {
        return b'\t';
    }
    let mut best = (b',', 0usize);
    for delimiter in [b',', b'\t', b';'] {
        let mut reader = csv::ReaderBuilder::new()
            .has_headers(false)
            .flexible(true)
            .delimiter(delimiter)
            .from_reader(text.as_bytes());
        let rows: Vec<_> = reader
            .records()
            .take(20)
            .filter_map(Result::ok)
            .filter(|row| row.iter().any(|cell| !cell.trim().is_empty()))
            .collect();
        if let Some(first) = rows.first() {
            let width = first.len();
            let consistent = rows.iter().filter(|row| row.len() == width).count();
            let tab_bonus = usize::from(delimiter == b'\t' && width > 1) * 500;
            let score = usize::from(detect_csv_header(first).is_some()) * 10_000
                + usize::from(width > 1) * 1_000
                + tab_bonus
                + consistent * 100 / rows.len()
                + width.min(50);
            if score > best.1 {
                best = (delimiter, score);
            }
        }
    }
    best.0
}

fn parse_txt_row(
    cols: &[String],
    header_map: Option<&GlossaryCsvHeader>,
) -> Result<Option<GlossaryEntryInput>, AppError> {
    let (source_idx, target_idx, note_idx, level_idx, match_mode_idx, context_idx) = header_map
        .map(|header| {
            (
                header.source_idx,
                header.target_idx,
                header.note_idx,
                header.level_idx,
                header.match_mode_idx,
                header.context_idx,
            )
        })
        .unwrap_or((0, 1, Some(2), None, None, None));

    let get_cell = |idx: usize| -> String {
        if idx < cols.len() {
            read_csv_cell(&cols[idx])
        } else {
            "".to_string()
        }
    };

    let get_opt_cell =
        |idx: Option<usize>| -> String { idx.map(|i| get_cell(i)).unwrap_or_default() };

    let source = get_cell(source_idx);
    let target = get_cell(target_idx);
    let note = get_opt_cell(note_idx);
    let level = if let Some(idx) = level_idx {
        normalize_glossary_level(&get_cell(idx))
    } else {
        "preferred".to_string()
    };
    let match_mode = if let Some(idx) = match_mode_idx {
        normalize_glossary_match_mode(&get_cell(idx))
    } else {
        "exact".to_string()
    };
    let context = get_opt_cell(context_idx);

    if source.is_empty() && target.is_empty() && note.is_empty() {
        return Ok(None);
    }
    Ok(Some(GlossaryEntryInput {
        source,
        target,
        note,
        level,
        match_mode,
        context,
    }))
}

#[cfg(test)]
fn parse_glossary_csv_text(csv_text: &str) -> Result<Vec<GlossaryEntryInput>, AppError> {
    parse_glossary_csv_text_with_delimiter(csv_text, b',')
}

fn parse_glossary_csv_text_with_delimiter(
    csv_text: &str,
    delimiter: u8,
) -> Result<Vec<GlossaryEntryInput>, AppError> {
    let mut reader = csv::ReaderBuilder::new()
        .has_headers(false)
        .flexible(true)
        .delimiter(delimiter)
        .from_reader(csv_text.as_bytes());
    let mut rows = Vec::new();
    for record in reader.records() {
        let record =
            record.map_err(|err| AppError::bad_request(format!("invalid glossary csv: {err}")))?;
        rows.push(record);
    }
    if rows.is_empty() {
        return Ok(Vec::new());
    }

    let header_map = detect_csv_header(&rows[0]);
    let data_rows: &[csv::StringRecord] = if header_map.is_some() {
        &rows[1..]
    } else {
        &rows
    };
    let mut entries = Vec::new();
    for row in data_rows {
        let entry = parse_csv_row(row, header_map.as_ref())?;
        if let Some(entry) = entry {
            entries.push(entry);
        }
    }
    normalize_glossary_entries(&entries)
}

fn parse_csv_row(
    row: &csv::StringRecord,
    header_map: Option<&GlossaryCsvHeader>,
) -> Result<Option<GlossaryEntryInput>, AppError> {
    let (source_idx, target_idx, note_idx, level_idx, match_mode_idx, context_idx) = header_map
        .map(|header| {
            (
                header.source_idx,
                header.target_idx,
                header.note_idx,
                header.level_idx,
                header.match_mode_idx,
                header.context_idx,
            )
        })
        .unwrap_or((0, 1, Some(2), None, None, None));
    let source = read_csv_cell(row.get(source_idx).unwrap_or_default());
    let target = read_csv_cell(row.get(target_idx).unwrap_or_default());
    let note = note_idx
        .and_then(|index| row.get(index))
        .map(read_csv_cell)
        .unwrap_or_default();
    let level = level_idx
        .and_then(|index| row.get(index))
        .map(|value| normalize_glossary_level(&read_csv_cell(value)))
        .unwrap_or_else(|| "preferred".to_string());
    let match_mode = match_mode_idx
        .and_then(|index| row.get(index))
        .map(|value| normalize_glossary_match_mode(&read_csv_cell(value)))
        .unwrap_or_else(|| "exact".to_string());
    let context = context_idx
        .and_then(|index| row.get(index))
        .map(read_csv_cell)
        .unwrap_or_default();
    if source.is_empty() && target.is_empty() && note.is_empty() {
        return Ok(None);
    }
    Ok(Some(GlossaryEntryInput {
        source,
        target,
        note,
        level,
        match_mode,
        context,
    }))
}

fn normalize_glossary_level(value: &str) -> String {
    match sanitize_csv_cell(value).to_ascii_lowercase().as_str() {
        "preserve" | "keep" | "keep_origin" | "keep-original" | "do_not_translate"
        | "do-not-translate" | "not_translate" | "not-translate" | "no_translate"
        | "no-translate" | "不翻译" | "保留" | "原文保留" => "preserve".to_string(),
        "canonical" | "fixed" | "fixed_translation" | "fixed-translation" | "required"
        | "强制翻译" | "固定翻译" | "专业译法" | "标准译法" => {
            "canonical".to_string()
        }
        _ => "preferred".to_string(),
    }
}

fn normalize_glossary_match_mode(value: &str) -> String {
    match sanitize_csv_cell(value).to_ascii_lowercase().as_str() {
        "regex" => "regex".to_string(),
        "case_insensitive" | "case-insensitive" | "ci" | "ignore_case" | "ignore-case"
        | "大小写不敏感" | "忽略大小写" => "case_insensitive".to_string(),
        _ => "exact".to_string(),
    }
}

#[derive(Debug, Clone, Copy)]
struct GlossaryCsvHeader {
    source_idx: usize,
    target_idx: usize,
    note_idx: Option<usize>,
    level_idx: Option<usize>,
    match_mode_idx: Option<usize>,
    context_idx: Option<usize>,
}

fn detect_csv_header_strings(row: &[String]) -> Option<GlossaryCsvHeader> {
    let mut source_idx = None;
    let mut target_idx = None;
    let mut note_idx = None;
    let mut level_idx = None;
    let mut match_mode_idx = None;
    let mut context_idx = None;
    for (index, value) in row.iter().enumerate() {
        let normalized = sanitize_csv_cell(value).to_ascii_lowercase();
        match normalized.as_str() {
            "source" | "src" | "term" | "original" | "原词" | "原文" | "术语" => {
                source_idx = Some(index)
            }
            "target" | "dst" | "translation" | "translated" | "译文" | "翻译" | "目标译文" => {
                target_idx = Some(index)
            }
            "note" | "notes" | "comment" | "comments" | "备注" | "说明" => {
                note_idx = Some(index)
            }
            "level" | "glossary_level" | "mode" | "action" | "类型" | "模式" | "动作" => {
                level_idx = Some(index)
            }
            "match" | "match_mode" | "match-mode" | "匹配" | "匹配模式" => {
                match_mode_idx = Some(index)
            }
            "context" | "上下文" | "语境" => context_idx = Some(index),
            _ => {}
        }
    }
    match (source_idx, target_idx) {
        (Some(source_idx), Some(target_idx)) => Some(GlossaryCsvHeader {
            source_idx,
            target_idx,
            note_idx,
            level_idx,
            match_mode_idx,
            context_idx,
        }),
        _ => None,
    }
}

fn detect_csv_header(row: &csv::StringRecord) -> Option<GlossaryCsvHeader> {
    let cols: Vec<String> = row.iter().map(|s| s.to_string()).collect();
    detect_csv_header_strings(&cols)
}

fn find_previous_glossary_entry<'a>(
    previous: &'a [GlossaryEntryInput],
    entry: &crate::models::request::GlossaryEntryUpsertInput,
) -> Option<&'a GlossaryEntryInput> {
    if entry.match_mode.is_some() || entry.context.is_some() {
        let probe = GlossaryEntryInput {
            source: entry.source.clone(),
            target: String::new(),
            note: String::new(),
            level: String::new(),
            match_mode: entry.match_mode.clone().unwrap_or_default(),
            context: entry.context.clone().unwrap_or_default(),
        };
        let target_key = glossary_entry_key(&probe);
        if let Some(exact) = previous.iter().find(|old| glossary_entry_key(old) == target_key) {
            return Some(exact);
        }
        return None;
    }
    let mut matches = previous
        .iter()
        .filter(|old| old.source.trim().eq_ignore_ascii_case(entry.source.trim()));
    let first = matches.next()?;
    if matches.next().is_some() {
        // Ambiguous across multiple contexts/modes; do not guess which entry's metadata to copy.
        return None;
    }
    Some(first)
}

fn dedupe_glossary_entries(entries: Vec<GlossaryEntryInput>) -> Vec<GlossaryEntryInput> {
    let mut deduped = Vec::with_capacity(entries.len());
    let mut index_by_key: HashMap<(String, String, String), usize> = HashMap::new();
    for entry in entries {
        let key = glossary_entry_key(&entry);
        if let Some(index) = index_by_key.get(&key).copied() {
            deduped[index] = entry;
        } else {
            index_by_key.insert(key, deduped.len());
            deduped.push(entry);
        }
    }
    deduped
}

fn glossary_entry_key(entry: &GlossaryEntryInput) -> (String, String, String) {
    let mode = normalize_glossary_match_mode(&entry.match_mode);
    let trimmed_source = entry.source.trim();
    let normalized_source = if mode == "case_insensitive" {
        trimmed_source.to_ascii_lowercase()
    } else {
        trimmed_source.to_string()
    };
    let normalized_context = entry.context.trim().to_ascii_lowercase();
    (mode, normalized_source, normalized_context)
}

fn count_overridden_entries(
    base_entries: &[GlossaryEntryInput],
    overlay_entries: &[GlossaryEntryInput],
) -> usize {
    let base_keys: HashMap<(String, String, String), ()> = base_entries
        .iter()
        .map(|entry| (glossary_entry_key(entry), ()))
        .collect();
    overlay_entries
        .iter()
        .filter(|entry| base_keys.contains_key(&glossary_entry_key(entry)))
        .count()
}

fn sanitize_csv_cell(value: &str) -> String {
    value
        .trim()
        .trim_start_matches('\u{feff}')
        .trim()
        .to_string()
}

fn read_csv_cell(value: &str) -> String {
    let cell = sanitize_csv_cell(value);
    let mut chars = cell.chars();
    if chars.next() == Some('\'')
        && chars
            .next()
            .is_some_and(|ch| ['=', '+', '-', '@', '\t', '\r'].contains(&ch))
    {
        return cell[1..].to_string();
    }
    cell
}

#[cfg(test)]
mod tests {
    use std::collections::HashSet;
    use std::io::Write;
    use std::sync::Arc;

    use tokio::sync::{Mutex, RwLock, Semaphore};

    use crate::config::AppConfig;
    use crate::db::Db;
    use crate::models::api::glossary_to_csv_export;
    use crate::models::request::{CreateJobInput, GlossaryEntryInput, GlossaryEntryUpsertInput};
    use crate::AppState;

    use super::*;

    fn xlsx_payload(members: &[(&str, &str)]) -> GlossaryXlsxParseInput {
        use base64::Engine as _;
        use zip::write::FileOptions;

        let mut writer = zip::ZipWriter::new(Cursor::new(Vec::new()));
        for (name, content) in members {
            writer
                .start_file(*name, FileOptions::default())
                .expect("start XLSX member");
            writer
                .write_all(content.as_bytes())
                .expect("write XLSX member");
        }
        let bytes = writer.finish().expect("finish XLSX archive").into_inner();
        GlossaryXlsxParseInput {
            file_name: "terms.xlsx".to_string(),
            content_base64: base64::engine::general_purpose::STANDARD.encode(bytes),
        }
    }

    fn test_state() -> AppState {
        let root = std::env::temp_dir().join(format!(
            "rust-api-glossaries-{}-{}",
            std::process::id(),
            fastrand::u64(..)
        ));
        let data_root = root.join("data");
        let output_root = data_root.join("jobs");
        let downloads_dir = data_root.join("downloads");
        let uploads_dir = data_root.join("uploads");
        let rust_api_root = root.join("rust_api");
        let scripts_dir = root.join("scripts");
        std::fs::create_dir_all(&output_root).expect("create output root");
        std::fs::create_dir_all(&downloads_dir).expect("create downloads dir");
        std::fs::create_dir_all(&uploads_dir).expect("create uploads dir");
        std::fs::create_dir_all(&rust_api_root).expect("create rust_api root");
        std::fs::create_dir_all(&scripts_dir).expect("create scripts dir");

        let config = Arc::new(AppConfig {
            project_root: root.clone(),
            rust_api_root,
            data_root: data_root.clone(),
            scripts_dir: scripts_dir.clone(),
            run_provider_case_script: scripts_dir.join("run_provider_case.py"),
            run_provider_ocr_script: scripts_dir.join("run_provider_ocr.py"),
            run_normalize_ocr_script: scripts_dir.join("run_normalize_ocr.py"),
            run_translate_from_ocr_script: scripts_dir.join("run_translate_from_ocr.py"),
            run_translate_only_script: scripts_dir.join("run_translate_only.py"),
            run_render_only_script: scripts_dir.join("run_render_only.py"),
            run_failure_ai_diagnosis_script: scripts_dir.join("diagnose_failure_with_ai.py"),
            uploads_dir,
            downloads_dir,
            jobs_db_path: data_root.join("db").join("jobs.db"),
            output_root,
            python_bin: "python".to_string(),
            python_entrypoint_mode: crate::config::PythonWorkerEntrypointMode::Script,
            bind_host: "127.0.0.1".to_string(),
            port: 41000,
            simple_port: 41001,
            upload_max_bytes: 0,
            upload_max_pages: 0,
            api_keys: HashSet::new(),
            max_running_jobs: 1,
            provider_limits: crate::config::ProviderLimitsConfig::default(),
            provider_runtime: crate::config::ProviderRuntimeConfig::default(),
            job_runner: crate::config::JobRunnerConfig::default(),
        });

        let db = Arc::new(Db::new(
            config.jobs_db_path.clone(),
            config.data_root.clone(),
        ));
        db.init().expect("init db");
        AppState {
            config,
            db,
            downloads_lock: Arc::new(Mutex::new(())),
            canceled_jobs: Arc::new(RwLock::new(HashSet::new())),
            job_slots: Arc::new(Semaphore::new(1)),
            runtime_id: crate::app::instance_lock::generate_runtime_id(),
        }
    }

    fn entry(source: &str, target: &str) -> GlossaryEntryInput {
        GlossaryEntryInput {
            source: source.to_string(),
            target: target.to_string(),
            note: String::new(),
            level: String::new(),
            match_mode: String::new(),
            context: String::new(),
        }
    }

    fn upsert_entry(source: &str, target: &str) -> GlossaryEntryUpsertInput {
        GlossaryEntryUpsertInput {
            source: source.to_string(),
            target: Some(target.to_string()),
            note: Some(String::new()),
            level: Some("preferred".to_string()),
            match_mode: Some("exact".to_string()),
            context: Some(String::new()),
        }
    }

    #[test]
    fn normalize_glossary_entries_dedupes_by_mode_source_and_context() {
        let entries = normalize_glossary_entries(&[
            GlossaryEntryInput {
                source: " DNA ".to_string(),
                target: " 脱氧核糖核酸 ".to_string(),
                note: String::new(),
                level: "preserve".to_string(),
                match_mode: "case-insensitive".to_string(),
                context: " biology ".to_string(),
            },
            GlossaryEntryInput {
                source: "dna".to_string(),
                target: "DNA".to_string(),
                note: "override".to_string(),
                level: "canonical".to_string(),
                match_mode: "case_insensitive".to_string(),
                context: "Biology".to_string(),
            },
            GlossaryEntryInput {
                source: "dna".to_string(),
                target: "DNA-regex".to_string(),
                note: "regex rule".to_string(),
                level: "canonical".to_string(),
                match_mode: "regex".to_string(),
                context: String::new(),
            },
        ])
        .expect("normalize entries");

        assert_eq!(entries.len(), 2);
        assert_eq!(entries[0].source, "dna");
        assert_eq!(entries[0].target, "DNA");
        assert_eq!(entries[0].match_mode, "case_insensitive");
        assert_eq!(entries[0].context, "Biology");
        assert_eq!(entries[1].match_mode, "regex");
        assert_eq!(entries[1].target, "DNA-regex");
    }

    #[test]
    fn glossary_preserves_same_term_with_distinct_contexts_and_case_sensitive_regex() {
        let state = test_state();
        let created = create_glossary(
            state.db.as_ref(),
            &GlossaryUpsertInput {
                glossary_id: String::new(),
                name: "disambiguation".to_string(),
                description: Some(String::new()),
                source_lang: Some("en".to_string()),
                target_lang: Some("zh-CN".to_string()),
                enabled: Some(true),
                entries: vec![
                    GlossaryEntryUpsertInput {
                        source: "cell".to_string(),
                        target: Some("电池".to_string()),
                        note: None,
                        level: Some("canonical".to_string()),
                        match_mode: Some("exact".to_string()),
                        context: Some("battery".to_string()),
                    },
                    GlossaryEntryUpsertInput {
                        source: "cell".to_string(),
                        target: Some("细胞".to_string()),
                        note: None,
                        level: Some("canonical".to_string()),
                        match_mode: Some("exact".to_string()),
                        context: Some("biology".to_string()),
                    },
                    GlossaryEntryUpsertInput {
                        source: "[A-Z]+".to_string(),
                        target: Some("大写".to_string()),
                        note: None,
                        level: Some("preferred".to_string()),
                        match_mode: Some("regex".to_string()),
                        context: Some(String::new()),
                    },
                    GlossaryEntryUpsertInput {
                        source: "[a-z]+".to_string(),
                        target: Some("小写".to_string()),
                        note: None,
                        level: Some("preferred".to_string()),
                        match_mode: Some("regex".to_string()),
                        context: Some(String::new()),
                    },
                ],
                expected_updated_at: None,
            },
        )
        .expect("create glossary");

        let loaded =
            load_glossary_or_404(state.db.as_ref(), &created.glossary_id).expect("load glossary");
        assert_eq!(loaded.entries.len(), 4);
        assert!(loaded
            .entries
            .iter()
            .any(|e| e.source == "cell" && e.context == "battery" && e.target == "电池"));
        assert!(loaded
            .entries
            .iter()
            .any(|e| e.source == "cell" && e.context == "biology" && e.target == "细胞"));
        assert!(loaded
            .entries
            .iter()
            .any(|e| e.source == "[A-Z]+" && e.match_mode == "regex"));
        assert!(loaded
            .entries
            .iter()
            .any(|e| e.source == "[a-z]+" && e.match_mode == "regex"));
    }

    #[test]
    fn parse_glossary_csv_supports_header_and_note() {
        let entries = parse_glossary_csv_text("source,target,note,level,match_mode,context\nabstract,摘要,section title,canonical,case-insensitive,paper\n")
            .expect("parse csv");
        assert_eq!(
            entries,
            vec![GlossaryEntryInput {
                source: "abstract".to_string(),
                target: "摘要".to_string(),
                note: "section title".to_string(),
                level: "canonical".to_string(),
                match_mode: "case_insensitive".to_string(),
                context: "paper".to_string(),
            }]
        );
    }

    #[test]
    fn parse_glossary_text_keeps_headerless_tsv_when_notes_contain_many_commas() {
        let entries = parse_glossary_text(
            "attention\t注意力\tused for encoder, decoder, and cross-attention, in the model",
        )
        .expect("parse TSV");
        assert_eq!(entries.len(), 1);
        assert_eq!(entries[0].source, "attention");
        assert_eq!(
            entries[0].note,
            "used for encoder, decoder, and cross-attention, in the model"
        );
    }

    #[test]
    fn xlsx_parser_reads_shared_inline_and_numeric_cells() {
        let payload = xlsx_payload(&[
            (
                "xl/sharedStrings.xml",
                r#"<sst><si><t>source</t></si><si><t>target</t></si><si><t>term</t></si></sst>"#,
            ),
            (
                "xl/worksheets/sheet1.xml",
                r#"<worksheet><sheetData><row r="1"><c r="A1" t="s"><v>0</v></c><c r="B1" t="s"><v>1</v></c></row><row r="2"><c r="A2" t="inlineStr"><is><t>term</t></is></c><c r="B2"><v>42</v></c></row></sheetData></worksheet>"#,
            ),
        ]);

        let entries = parse_glossary_xlsx(&payload).expect("parse XLSX");

        assert_eq!(entries.len(), 1);
        assert_eq!(entries[0].source, "term");
        assert_eq!(entries[0].target, "42");
    }

    #[test]
    fn xlsx_parser_rejects_zip_slip_members() {
        let payload = xlsx_payload(&[
            ("../outside.txt", "unsafe"),
            ("xl/worksheets/sheet1.xml", "<worksheet/>"),
        ]);
        let error = parse_glossary_xlsx(&payload).expect_err("unsafe ZIP member");
        assert!(error.to_string().contains("unsafe path"));
    }

    #[test]
    fn glossary_entry_limit_accepts_300_and_1000_and_rejects_1001() {
        for count in [300, 1000] {
            let entries = (0..count)
                .map(|index| entry(&format!("term-{index}"), &format!("译-{index}")))
                .collect::<Vec<_>>();
            assert_eq!(
                normalize_glossary_entries(&entries)
                    .expect("accepted")
                    .len(),
                count
            );
        }
        let entries = (0..1001)
            .map(|index| entry(&format!("term-{index}"), &format!("译-{index}")))
            .collect::<Vec<_>>();
        assert!(normalize_glossary_entries(&entries)
            .expect_err("1001 entries rejected")
            .to_string()
            .contains("1000"));
    }

    #[test]
    fn glossary_csv_export_keeps_bom_and_guards_formula_cells() {
        let record = GlossaryRecord {
            glossary_id: "glossary-injection".to_string(),
            name: "formula".to_string(),
            description: String::new(),
            source_lang: "en".to_string(),
            target_lang: "zh-CN".to_string(),
            enabled: true,
            entries: vec![
                entry("=CMD()", "ok"),
                entry("+1", "ok"),
                entry("-1", "ok"),
                entry("@SUM(A1)", "ok"),
            ],
            created_at: now_iso(),
            updated_at: now_iso(),
        };
        let csv_text = glossary_to_csv_export(&record).csv_text;
        assert!(csv_text.starts_with("\u{feff}source,target"));
        for guarded in ["'=CMD()", "'+1", "'-1", "'@SUM(A1)"] {
            assert!(csv_text.contains(guarded), "missing {guarded}: {csv_text}");
        }
    }

    #[test]
    fn preserve_glossary_entry_can_omit_target() {
        let entries = normalize_glossary_entries(&[GlossaryEntryInput {
            source: " Hartree-Fock ".to_string(),
            target: String::new(),
            note: String::new(),
            level: "不翻译".to_string(),
            match_mode: "忽略大小写".to_string(),
            context: String::new(),
        }])
        .expect("normalize preserve entry");

        assert_eq!(entries[0].source, "Hartree-Fock");
        assert_eq!(entries[0].target, "Hartree-Fock");
        assert_eq!(entries[0].level, "preserve");
        assert_eq!(entries[0].match_mode, "case_insensitive");
    }

    #[test]
    fn parse_glossary_csv_supports_chinese_table_headers() {
        let entries = parse_glossary_csv_text("原词,译文,类型,匹配模式,备注\nKohn-Sham,,保留,忽略大小写,method name\nDFT,density functional theory,专业译法,exact,expanded form\n")
            .expect("parse csv");

        assert_eq!(entries.len(), 2);
        assert_eq!(entries[0].source, "Kohn-Sham");
        assert_eq!(entries[0].target, "Kohn-Sham");
        assert_eq!(entries[0].level, "preserve");
        assert_eq!(entries[0].match_mode, "case_insensitive");
        assert_eq!(entries[1].level, "canonical");
    }

    #[test]
    fn parse_glossary_text_supports_txt_tab_separated() {
        let input = "原词\t译文\t类型\t匹配模式\t备注\nKohn-Sham\t\t保留\t忽略大小写\tmethod name\nDFT\tdensity functional theory\t专业译法\texact\texpanded form";
        let entries = parse_glossary_text(input).expect("parse tsv");

        assert_eq!(entries.len(), 2);
        assert_eq!(entries[0].source, "Kohn-Sham");
        assert_eq!(entries[0].target, "Kohn-Sham");
        assert_eq!(entries[0].level, "preserve");
        assert_eq!(entries[1].target, "density functional theory");
    }

    #[test]
    fn parse_glossary_text_supports_txt_no_header() {
        let input = "ab initio\t从头算\nHartree-Fock\tHartree-Fock";
        let entries = parse_glossary_text(input).expect("parse tsv without header");

        assert_eq!(entries.len(), 2);
        assert_eq!(entries[0].source, "ab initio");
        assert_eq!(entries[0].target, "从头算");
    }

    #[test]
    fn glossary_csv_export_escapes_cells() {
        let record = GlossaryRecord {
            glossary_id: "glossary-1".to_string(),
            name: "physics".to_string(),
            description: String::new(),
            source_lang: "en".to_string(),
            target_lang: "zh-CN".to_string(),
            enabled: true,
            entries: vec![GlossaryEntryInput {
                source: "density, of states".to_string(),
                target: "态\"密度".to_string(),
                note: "materials".to_string(),
                level: "canonical".to_string(),
                match_mode: "exact".to_string(),
                context: String::new(),
            }],
            created_at: now_iso(),
            updated_at: now_iso(),
        };

        let export = glossary_to_csv_export(&record);

        assert!(export
            .csv_text
            .starts_with("\u{feff}source,target,note,level,match_mode,context\n"));
        assert!(export.csv_text.contains("\"density, of states\""));
        assert!(export.csv_text.contains("\"态\"\"密度\""));
    }

    #[test]
    fn merge_glossary_entries_prefers_overlay() {
        let merged = merge_glossary_entries(
            &[entry("DNA", "脱氧核糖核酸"), entry("abstract", "摘要")],
            &[entry("DNA", "DNA"), entry("band gap", "带隙")],
        );
        assert_eq!(merged.len(), 3);
        assert_eq!(merged[0].source, "DNA");
        assert_eq!(merged[0].target, "DNA");
        assert_eq!(merged[2].source, "band gap");
    }

    #[test]
    fn resolve_task_glossary_request_merges_resource_and_inline_entries() {
        let state = test_state();
        let glossary = create_glossary(
            state.db.as_ref(),
            &GlossaryUpsertInput {
                glossary_id: String::new(),
                name: "chemistry".to_string(),
                description: Some("chemistry terms".to_string()),
                source_lang: Some("en".to_string()),
                target_lang: Some("zh-CN".to_string()),
                enabled: Some(true),
                entries: vec![
                    upsert_entry("DNA", "脱氧核糖核酸"),
                    upsert_entry("abstract", "摘要"),
                ],
                expected_updated_at: None,
            },
        )
        .expect("create glossary");
        let mut input = CreateJobInput::default();
        input.translation.glossary_id = glossary.glossary_id.clone();
        input.translation.glossary_entries = vec![entry("DNA", "DNA"), entry("band gap", "带隙")];

        let resolved =
            resolve_task_glossary_request(state.db.as_ref(), &input).expect("resolve glossary");

        assert_eq!(resolved.translation.glossary_id, glossary.glossary_id);
        assert_eq!(resolved.translation.glossary_name, "chemistry");
        assert_eq!(resolved.translation.glossary_entries.len(), 3);
        assert_eq!(resolved.translation.glossary_entries[0].target, "DNA");
    }

    #[test]
    fn glossary_rerun_reuses_inline_terms_and_resolves_current_resource_terms() {
        let state = test_state();
        let glossary = create_glossary(
            state.db.as_ref(),
            &GlossaryUpsertInput {
                glossary_id: String::new(),
                name: "materials".to_string(),
                description: Some(String::new()),
                source_lang: Some("en".to_string()),
                target_lang: Some("zh-CN".to_string()),
                enabled: Some(true),
                entries: vec![upsert_entry("old resource term", "旧译法")],
                expected_updated_at: None,
            },
        )
        .expect("create glossary");
        let mut initial_request = CreateJobInput::default();
        initial_request.translation.glossary_id = glossary.glossary_id.clone();
        initial_request.translation.glossary_entries = vec![entry("inline term", "内联译法")];
        let initial = resolve_task_glossary_request(state.db.as_ref(), &initial_request)
            .expect("resolve initial glossary");
        assert_eq!(initial.translation.glossary_inline_entries.len(), 1);

        update_glossary(
            state.db.as_ref(),
            &glossary.glossary_id,
            &GlossaryUpsertInput {
                glossary_id: glossary.glossary_id.clone(),
                name: "materials".to_string(),
                description: None,
                source_lang: None,
                target_lang: None,
                enabled: None,
                entries: vec![upsert_entry("current resource term", "新译法")],
                expected_updated_at: None,
            },
        )
        .expect("update current glossary");

        // Rerun request construction restores only the user's inline terms before
        // the normal resolver merges the current resource glossary.
        let mut rerun_request = initial;
        rerun_request.translation.glossary_entries =
            rerun_request.translation.glossary_inline_entries.clone();
        let rerun = resolve_task_glossary_request(state.db.as_ref(), &rerun_request)
            .expect("resolve current glossary for rerun");
        let terms = rerun.translation.glossary_entries;
        assert_eq!(terms.len(), 2);
        assert_eq!(terms[0].source, "current resource term");
        assert_eq!(terms[0].target, "新译法");
        assert_eq!(terms[1].source, "inline term");
        assert!(!terms.iter().any(|term| term.source == "old resource term"));
    }

    #[test]
    fn glossary_crud_round_trip() {
        let state = test_state();
        let created = create_glossary(
            state.db.as_ref(),
            &GlossaryUpsertInput {
                glossary_id: String::new(),
                name: "semiconductor".to_string(),
                description: Some("physics glossary".to_string()),
                source_lang: Some("en".to_string()),
                target_lang: Some("zh-CN".to_string()),
                enabled: Some(true),
                entries: vec![upsert_entry("band gap", "带隙")],
                expected_updated_at: None,
            },
        )
        .expect("create glossary");
        let loaded =
            load_glossary_or_404(state.db.as_ref(), &created.glossary_id).expect("load glossary");
        assert_eq!(loaded.name, "semiconductor");
        assert_eq!(
            list_glossaries(state.db.as_ref())
                .expect("list glossaries")
                .len(),
            1
        );

        let updated = update_glossary(
            state.db.as_ref(),
            &created.glossary_id,
            &GlossaryUpsertInput {
                glossary_id: String::new(),
                name: "physics".to_string(),
                description: Some("updated".to_string()),
                source_lang: Some("en".to_string()),
                target_lang: Some("zh-CN".to_string()),
                enabled: Some(false),
                entries: vec![
                    upsert_entry("band gap", "带隙"),
                    upsert_entry("exciton", "激子"),
                ],
                expected_updated_at: None,
            },
        )
        .expect("update glossary");
        assert_eq!(updated.name, "physics");
        assert!(!updated.enabled);
        assert_eq!(updated.entries.len(), 2);

        delete_glossary(state.db.as_ref(), &created.glossary_id).expect("delete glossary");
        let err = load_glossary_or_404(state.db.as_ref(), &created.glossary_id)
            .expect_err("deleted glossary");
        assert!(err.to_string().contains("not found"));
    }

    #[test]
    fn update_glossary_preserves_omitted_entry_fields_and_checks_timestamp() {
        let state = test_state();
        let mut original_entry = upsert_entry("bond", "键");
        original_entry.note = Some("chemistry note".to_string());
        original_entry.level = Some("canonical".to_string());
        original_entry.match_mode = Some("case_insensitive".to_string());
        original_entry.context = Some("chemistry".to_string());
        let created = create_glossary(
            state.db.as_ref(),
            &GlossaryUpsertInput {
                glossary_id: String::new(),
                name: "science".to_string(),
                description: Some(String::new()),
                source_lang: Some("en".to_string()),
                target_lang: Some("zh-CN".to_string()),
                enabled: Some(true),
                entries: vec![original_entry],
                expected_updated_at: None,
            },
        )
        .expect("create");
        let updated = update_glossary(
            state.db.as_ref(),
            &created.glossary_id,
            &GlossaryUpsertInput {
                glossary_id: String::new(),
                name: "science".to_string(),
                description: None,
                source_lang: None,
                target_lang: None,
                enabled: None,
                entries: vec![GlossaryEntryUpsertInput {
                    source: "bond".to_string(),
                    target: Some("键合".to_string()),
                    note: None,
                    level: None,
                    match_mode: None,
                    context: None,
                }],
                expected_updated_at: Some(created.updated_at.clone()),
            },
        )
        .expect("update");
        assert_eq!(updated.entries[0].target, "键合");
        assert_eq!(updated.entries[0].note, "chemistry note");
        assert_eq!(updated.entries[0].level, "canonical");
        assert_eq!(updated.entries[0].match_mode, "case_insensitive");
        assert_eq!(updated.entries[0].context, "chemistry");
        assert_eq!(updated.description, created.description);

        let stale = update_glossary(
            state.db.as_ref(),
            &created.glossary_id,
            &GlossaryUpsertInput {
                glossary_id: String::new(),
                name: "stale".to_string(),
                description: None,
                source_lang: None,
                target_lang: None,
                enabled: None,
                entries: vec![],
                expected_updated_at: Some(created.updated_at),
            },
        )
        .expect_err("stale timestamp returns conflict");
        assert!(matches!(stale, AppError::Conflict(_)));
    }

    #[test]
    fn import_glossary_payload_can_update_existing_record() {
        let state = test_state();
        let created = create_glossary(
            state.db.as_ref(),
            &GlossaryUpsertInput {
                glossary_id: String::new(),
                name: "initial".to_string(),
                description: Some(String::new()),
                source_lang: Some("en".to_string()),
                target_lang: Some("zh-CN".to_string()),
                enabled: Some(true),
                entries: vec![upsert_entry("band gap", "带隙")],
                expected_updated_at: None,
            },
        )
        .expect("create glossary");

        let updated = update_glossary(
            state.db.as_ref(),
            &created.glossary_id,
            &GlossaryUpsertInput {
                glossary_id: created.glossary_id.clone(),
                name: "imported".to_string(),
                description: Some("imported glossary".to_string()),
                source_lang: Some("en".to_string()),
                target_lang: Some("zh-CN".to_string()),
                enabled: Some(false),
                entries: vec![upsert_entry("exciton", "激子")],
                expected_updated_at: None,
            },
        )
        .expect("import update");

        assert_eq!(updated.glossary_id, created.glossary_id);
        assert_eq!(updated.name, "imported");
        assert!(!updated.enabled);
        assert_eq!(updated.entries[0].source, "exciton");
    }

    #[test]
    fn filter_glossaries_filters_by_enabled_and_language_and_query() {
        let items = vec![
            GlossaryRecord {
                glossary_id: "glossary-1".to_string(),
                name: "physics".to_string(),
                description: "physics glossary".to_string(),
                source_lang: "en".to_string(),
                target_lang: "zh-CN".to_string(),
                enabled: true,
                entries: vec![],
                created_at: now_iso(),
                updated_at: now_iso(),
            },
            GlossaryRecord {
                glossary_id: "glossary-2".to_string(),
                name: "chemistry".to_string(),
                description: "chemistry glossary".to_string(),
                source_lang: "en".to_string(),
                target_lang: "zh-TW".to_string(),
                enabled: false,
                entries: vec![],
                created_at: now_iso(),
                updated_at: now_iso(),
            },
        ];

        let filtered = filter_glossaries(
            items,
            &ListGlossariesQuery {
                enabled: Some(true),
                source_lang: Some("EN".to_string()),
                target_lang: Some("zh-cn".to_string()),
                q: Some("physics".to_string()),
            },
        );

        assert_eq!(filtered.len(), 1);
        assert_eq!(filtered[0].glossary_id, "glossary-1");
    }

    #[test]
    fn resolve_task_glossary_request_rejects_merged_entries_over_limit() {
        let state = test_state();
        let resource_entries = (0..MAX_GLOSSARY_ENTRIES)
            .map(|index| upsert_entry(&format!("term-{index}"), &format!("词-{index}")))
            .collect();
        let glossary = create_glossary(
            state.db.as_ref(),
            &GlossaryUpsertInput {
                glossary_id: String::new(),
                name: "large".to_string(),
                description: Some(String::new()),
                source_lang: Some("en".to_string()),
                target_lang: Some("zh-CN".to_string()),
                enabled: Some(true),
                entries: resource_entries,
                expected_updated_at: None,
            },
        )
        .expect("create glossary");

        let mut input = CreateJobInput::default();
        input.translation.glossary_id = glossary.glossary_id;
        input.translation.glossary_entries = vec![entry("extra-term", "额外词")];

        let err =
            resolve_task_glossary_request(state.db.as_ref(), &input).expect_err("should reject");
        assert!(err
            .to_string()
            .contains("merged glossary entry count exceeds"));
    }
}
