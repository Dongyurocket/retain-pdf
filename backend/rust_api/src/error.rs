use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use axum::Json;
use serde::Serialize;
use serde_json::{json, Value};
use thiserror::Error;

#[derive(Debug, Error)]
pub enum AppError {
    #[error("{0}")]
    Unauthorized(String),
    #[error("{0}")]
    BadRequest(String),
    #[error("{message}")]
    ReasonedBadRequest {
        message: String,
        reason: &'static str,
        details: Value,
    },
    #[error("{0}")]
    NotFound(String),
    #[error("{0}")]
    Conflict(String),
    #[error("{message}")]
    ReasonedConflict {
        message: String,
        reason: &'static str,
        details: Value,
    },
    #[error("{0}")]
    TooManyRequests(String),
    #[error("{0}")]
    BadGateway(String),
    #[error("{0}")]
    Internal(String),
}

#[derive(Serialize)]
struct ErrorBody {
    code: i32,
    message: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    error: Option<StructuredError>,
}

#[derive(Serialize)]
struct StructuredError {
    code: &'static str,
    details: Value,
}

impl AppError {
    pub fn unauthorized(msg: impl Into<String>) -> Self {
        Self::Unauthorized(msg.into())
    }

    pub fn bad_request(msg: impl Into<String>) -> Self {
        Self::BadRequest(msg.into())
    }

    pub fn bad_request_because(reason: &'static str, message: impl Into<String>) -> Self {
        Self::ReasonedBadRequest {
            message: message.into(),
            reason,
            details: json!({}),
        }
    }

    pub fn not_found(msg: impl Into<String>) -> Self {
        Self::NotFound(msg.into())
    }

    pub fn conflict(msg: impl Into<String>) -> Self {
        Self::Conflict(msg.into())
    }

    pub fn conflict_because(reason: &'static str, message: impl Into<String>) -> Self {
        Self::ReasonedConflict {
            message: message.into(),
            reason,
            details: json!({}),
        }
    }

    pub fn conflict_because_with(
        reason: &'static str,
        message: impl Into<String>,
        extra: Value,
    ) -> Self {
        Self::ReasonedConflict {
            message: message.into(),
            reason,
            details: extra,
        }
    }

    pub fn too_many_requests(msg: impl Into<String>) -> Self {
        Self::TooManyRequests(msg.into())
    }

    pub fn bad_gateway(msg: impl Into<String>) -> Self {
        Self::BadGateway(msg.into())
    }

    pub fn internal(msg: impl Into<String>) -> Self {
        Self::Internal(msg.into())
    }
}

impl IntoResponse for AppError {
    fn into_response(self) -> Response {
        let (status, code) = match &self {
            AppError::Unauthorized(_) => (StatusCode::UNAUTHORIZED, 40100),
            AppError::BadRequest(_) | AppError::ReasonedBadRequest { .. } => {
                (StatusCode::BAD_REQUEST, 40000)
            }
            AppError::NotFound(_) => (StatusCode::NOT_FOUND, 40400),
            AppError::Conflict(_) | AppError::ReasonedConflict { .. } => {
                (StatusCode::CONFLICT, 40900)
            }
            AppError::TooManyRequests(_) => (StatusCode::TOO_MANY_REQUESTS, 42900),
            AppError::BadGateway(_) => (StatusCode::BAD_GATEWAY, 50200),
            AppError::Internal(_) => (StatusCode::INTERNAL_SERVER_ERROR, 50000),
        };
        let body = ErrorBody {
            code,
            message: self.to_string(),
            error: match &self {
                AppError::ReasonedConflict {
                    reason, details, ..
                }
                | AppError::ReasonedBadRequest {
                    reason, details, ..
                } => {
                    let mut details = details.clone();
                    if let Some(object) = details.as_object_mut() {
                        object.insert("reason".to_string(), Value::String((*reason).to_string()));
                    } else {
                        details = json!({ "reason": reason });
                    }
                    Some(StructuredError {
                        code: reason,
                        details,
                    })
                }
                _ => None,
            },
        };
        (status, Json(body)).into_response()
    }
}

impl From<anyhow::Error> for AppError {
    fn from(value: anyhow::Error) -> Self {
        Self::Internal(value.to_string())
    }
}

impl From<std::io::Error> for AppError {
    fn from(value: std::io::Error) -> Self {
        Self::Internal(value.to_string())
    }
}

impl From<rusqlite::Error> for AppError {
    fn from(value: rusqlite::Error) -> Self {
        Self::Internal(value.to_string())
    }
}

impl From<zip::result::ZipError> for AppError {
    fn from(value: zip::result::ZipError) -> Self {
        Self::Internal(value.to_string())
    }
}
