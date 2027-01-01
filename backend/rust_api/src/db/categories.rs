use super::Db;
use crate::error::AppError;
use crate::models::api::{
    CategoryDeleteView, CategoryRecord, DocumentBatchInput, DocumentBatchView, PatchCategoryInput,
};
use crate::models::domain::now_iso;
use rusqlite::{params, Connection, OptionalExtension, TransactionBehavior};

fn validate_name(name: &str) -> Result<&str, AppError> {
    let name = name.trim();
    if name.is_empty() || name.chars().count() > 40 {
        return Err(AppError::bad_request(
            "category name must contain 1 to 40 characters",
        ));
    }
    Ok(name)
}
fn validate_color(color: &str) -> Result<(), AppError> {
    if ![
        "slate", "blue", "teal", "green", "amber", "orange", "rose", "violet",
    ]
    .contains(&color)
    {
        return Err(AppError::bad_request("invalid category color"));
    }
    Ok(())
}
fn category_error(error: rusqlite::Error) -> AppError {
    if matches!(&error, rusqlite::Error::SqliteFailure(e, _) if e.extended_code == rusqlite::ffi::SQLITE_CONSTRAINT_UNIQUE)
    {
        AppError::conflict("category name already exists")
    } else {
        error.into()
    }
}
fn category_row(row: &rusqlite::Row<'_>) -> rusqlite::Result<CategoryRecord> {
    Ok(CategoryRecord {
        category_id: row.get(0)?,
        name: row.get(1)?,
        color: row.get(2)?,
        sort_order: row.get(3)?,
        created_at: row.get(4)?,
        updated_at: row.get(5)?,
        document_count: row.get(6)?,
    })
}
fn require_record(conn: &Connection, table: &str, column: &str, id: &str) -> Result<(), AppError> {
    let exists: bool = conn.query_row(
        &format!("SELECT EXISTS(SELECT 1 FROM {table} WHERE {column} = ?1)"),
        [id],
        |r| r.get(0),
    )?;
    if !exists {
        return Err(AppError::not_found(format!(
            "{table} record not found: {id}"
        )));
    }
    Ok(())
}
impl Db {
    pub fn list_categories(&self) -> Result<Vec<CategoryRecord>, AppError> {
        let conn = self.connect()?;
        let mut stmt = conn.prepare("SELECT c.category_id, c.name, c.color, c.sort_order, c.created_at, c.updated_at, COUNT(dc.document_id) FROM categories c LEFT JOIN document_categories dc ON dc.category_id = c.category_id GROUP BY c.category_id ORDER BY c.sort_order, c.created_at, c.category_id")?;
        let records = stmt
            .query_map([], category_row)?
            .collect::<rusqlite::Result<Vec<_>>>()?;
        Ok(records)
    }
    fn category_with_connection(conn: &Connection, id: &str) -> Result<CategoryRecord, AppError> {
        conn.query_row("SELECT c.category_id, c.name, c.color, c.sort_order, c.created_at, c.updated_at, (SELECT COUNT(*) FROM document_categories dc WHERE dc.category_id = c.category_id) FROM categories c WHERE c.category_id = ?1", [id], category_row).optional()?.ok_or_else(|| AppError::not_found("category not found"))
    }
    pub fn create_category(
        &self,
        name: &str,
        color: Option<&str>,
    ) -> Result<CategoryRecord, AppError> {
        let name = validate_name(name)?;
        let color = color.unwrap_or("slate");
        validate_color(color)?;
        let conn = self.connect()?;
        let id = format!("cat-{:016x}{:016x}", fastrand::u64(..), fastrand::u64(..));
        let now = now_iso();
        conn.execute("INSERT INTO categories(category_id, name, color, created_at, updated_at) VALUES (?1, ?2, ?3, ?4, ?4)", params![id, name, color, now]).map_err(category_error)?;
        Self::category_with_connection(&conn, &id)
    }
    pub fn update_category(
        &self,
        id: &str,
        input: &PatchCategoryInput,
    ) -> Result<CategoryRecord, AppError> {
        if let Some(name) = &input.name {
            validate_name(name)?;
        }
        if let Some(color) = &input.color {
            validate_color(color)?;
        }
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        require_record(&tx, "categories", "category_id", id)?;
        tx.execute("UPDATE categories SET name = COALESCE(?2, name), color = COALESCE(?3, color), sort_order = COALESCE(?4, sort_order), updated_at = ?5 WHERE category_id = ?1", params![id, input.name.as_deref().map(str::trim), input.color, input.sort_order, now_iso()]).map_err(category_error)?;
        let record = Self::category_with_connection(&tx, id)?;
        tx.commit()?;
        Ok(record)
    }
    pub fn delete_category(&self, id: &str) -> Result<CategoryDeleteView, AppError> {
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        require_record(&tx, "categories", "category_id", id)?;
        let affected = tx.execute(
            "DELETE FROM document_categories WHERE category_id = ?1",
            [id],
        )?;
        tx.execute("DELETE FROM categories WHERE category_id = ?1", [id])?;
        tx.commit()?;
        Ok(CategoryDeleteView {
            deleted: true,
            category_id: id.to_string(),
            affected_documents: affected as i64,
        })
    }
    pub fn batch_documents(
        &self,
        input: &DocumentBatchInput,
    ) -> Result<DocumentBatchView, AppError> {
        if ![
            "favorite",
            "unfavorite",
            "add_categories",
            "remove_categories",
            "set_categories",
        ]
        .contains(&input.action.as_str())
        {
            return Err(AppError::bad_request("invalid document batch action"));
        }
        if input.document_ids.is_empty() {
            return Err(AppError::bad_request("document_ids must not be empty"));
        }
        let mut seen = std::collections::HashSet::new();
        let ids: Vec<_> = input
            .document_ids
            .iter()
            .filter(|id| seen.insert(id.as_str()))
            .cloned()
            .collect();
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        for id in &ids {
            require_record(&tx, "documents", "document_id", id)?;
        }
        if ["add_categories", "set_categories"].contains(&input.action.as_str()) {
            for id in &input.category_ids {
                require_record(&tx, "categories", "category_id", id)?;
            }
        }
        let now = now_iso();
        for id in &ids {
            match input.action.as_str() {
                "favorite" | "unfavorite" => {
                    let favorite = input.action == "favorite";
                    tx.execute("UPDATE documents SET is_favorite = ?2, favorited_at = CASE WHEN ?2 THEN COALESCE(favorited_at, ?3) ELSE NULL END, updated_at = ?3 WHERE document_id = ?1", params![id, favorite, now])?;
                }
                action => {
                    if action == "set_categories" {
                        tx.execute(
                            "DELETE FROM document_categories WHERE document_id = ?1",
                            [id],
                        )?;
                    }
                    for category in &input.category_ids {
                        if action == "remove_categories" {
                            tx.execute("DELETE FROM document_categories WHERE document_id = ?1 AND category_id = ?2", params![id, category])?;
                        } else {
                            tx.execute("INSERT OR IGNORE INTO document_categories(document_id, category_id, assigned_at) VALUES (?1, ?2, ?3)", params![id, category, now])?;
                        }
                    }
                    tx.execute(
                        "UPDATE documents SET updated_at = ?2 WHERE document_id = ?1",
                        params![id, now],
                    )?;
                }
            }
        }
        tx.commit()?;
        Ok(DocumentBatchView {
            updated_count: ids.len(),
            document_ids: ids,
        })
    }
    pub fn set_document_favorite(&self, id: &str, favorite: bool) -> Result<(), AppError> {
        self.batch_documents(&DocumentBatchInput {
            document_ids: vec![id.to_string()],
            action: if favorite { "favorite" } else { "unfavorite" }.to_string(),
            category_ids: vec![],
        })?;
        Ok(())
    }
    pub fn set_document_categories(&self, id: &str, categories: &[String]) -> Result<(), AppError> {
        self.mutate_document_categories(id, categories, "set_categories")
    }
    pub fn add_document_category(&self, id: &str, category: &str) -> Result<(), AppError> {
        self.mutate_document_categories(id, &[category.to_string()], "add_categories")
    }
    pub fn remove_document_category(&self, id: &str, category: &str) -> Result<(), AppError> {
        self.mutate_document_categories(id, &[category.to_string()], "remove_categories")
    }
    fn mutate_document_categories(
        &self,
        id: &str,
        categories: &[String],
        action: &str,
    ) -> Result<(), AppError> {
        self.batch_documents(&DocumentBatchInput {
            document_ids: vec![id.to_string()],
            action: action.to_string(),
            category_ids: categories.to_vec(),
        })?;
        Ok(())
    }
}
