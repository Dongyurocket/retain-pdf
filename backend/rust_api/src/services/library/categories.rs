use super::{documents::with_document_media_urls, LibraryDeps};
use crate::error::AppError;
use crate::models::api::*;
pub fn categories_view(deps: &LibraryDeps<'_>) -> Result<CategoryListView, AppError> {
    Ok(CategoryListView {
        categories: deps.db.list_categories()?,
        counts: deps.db.workspace_counts()?,
    })
}
pub fn create_category_view(
    deps: &LibraryDeps<'_>,
    input: &CreateCategoryInput,
) -> Result<CategoryRecord, AppError> {
    deps.db.create_category(&input.name, input.color.as_deref())
}
pub fn patch_category_view(
    deps: &LibraryDeps<'_>,
    id: &str,
    input: &PatchCategoryInput,
) -> Result<CategoryRecord, AppError> {
    deps.db.update_category(id, input)
}
pub fn delete_category_view(
    deps: &LibraryDeps<'_>,
    id: &str,
) -> Result<CategoryDeleteView, AppError> {
    deps.db.delete_category(id)
}
pub fn batch_documents_view(
    deps: &LibraryDeps<'_>,
    input: &DocumentBatchInput,
) -> Result<DocumentBatchView, AppError> {
    deps.db.batch_documents(input)
}
pub fn document_favorite_view(
    deps: &LibraryDeps<'_>,
    id: &str,
    input: &DocumentFavoriteInput,
    base: &str,
) -> Result<DocumentRecord, AppError> {
    deps.db.set_document_favorite(id, input.is_favorite)?;
    Ok(with_document_media_urls(deps.db.get_document(id)?, base))
}
pub fn document_categories_view(
    deps: &LibraryDeps<'_>,
    id: &str,
    input: &DocumentCategoriesInput,
    base: &str,
) -> Result<DocumentRecord, AppError> {
    deps.db.set_document_categories(id, &input.category_ids)?;
    Ok(with_document_media_urls(deps.db.get_document(id)?, base))
}
pub fn document_category_view(
    deps: &LibraryDeps<'_>,
    id: &str,
    category: &str,
    add: bool,
    base: &str,
) -> Result<DocumentRecord, AppError> {
    if add {
        deps.db.add_document_category(id, category)?;
    } else {
        deps.db.remove_document_category(id, category)?;
    }
    Ok(with_document_media_urls(deps.db.get_document(id)?, base))
}
