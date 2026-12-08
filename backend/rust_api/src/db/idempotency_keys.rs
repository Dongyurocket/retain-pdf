use anyhow::Result;
use chrono::{DateTime, Utc};
use rusqlite::{params, OptionalExtension, TransactionBehavior};

use super::Db;

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct IdempotencyScope<'a> {
    pub owner_user_id: &'a str,
    pub route: &'a str,
    pub key: &'a str,
    pub request_scope_sha256: &'a str,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct StoredIdempotentResponse {
    pub status: u16,
    pub content_type: Option<String>,
    pub body: Vec<u8>,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum IdempotencyClaim {
    Claimed,
    InFlight,
    Mismatch,
    Completed(StoredIdempotentResponse),
}

fn timestamp(at: DateTime<Utc>) -> String {
    at.format("%Y-%m-%dT%H:%M:%S%.3fZ").to_string()
}

impl Db {
    pub fn claim_idempotency_key(
        &self,
        scope: IdempotencyScope<'_>,
        request_payload_sha256: &str,
        now: DateTime<Utc>,
        ttl: chrono::Duration,
    ) -> Result<IdempotencyClaim> {
        let now_text = timestamp(now);
        let mut conn = self.connect()?;
        let tx = conn.transaction_with_behavior(TransactionBehavior::Immediate)?;
        tx.execute(
            "DELETE FROM idempotency_keys WHERE owner_user_id = ?1 AND route = ?2 AND idempotency_key = ?3 AND expires_at <= ?4",
            params![scope.owner_user_id, scope.route, scope.key, now_text],
        )?;
        let existing: Option<(String, String, Option<i64>, Option<String>, Option<Vec<u8>>)> = tx
            .query_row(
                "SELECT request_scope_sha256, request_payload_sha256, response_status, response_content_type, response_body
                 FROM idempotency_keys WHERE owner_user_id = ?1 AND route = ?2 AND idempotency_key = ?3",
                params![scope.owner_user_id, scope.route, scope.key],
                |row| Ok((row.get(0)?, row.get(1)?, row.get(2)?, row.get(3)?, row.get(4)?)),
            )
            .optional()?;
        let claim = match existing {
            None => {
                tx.execute(
                    "INSERT INTO idempotency_keys (
                        owner_user_id, route, idempotency_key, request_method,
                        request_scope_sha256, request_payload_sha256, status, created_at, expires_at
                     ) VALUES (?1, ?2, ?3, 'POST', ?4, ?5, 'processing', ?6, ?7)",
                    params![
                        scope.owner_user_id,
                        scope.route,
                        scope.key,
                        scope.request_scope_sha256,
                        request_payload_sha256,
                        now_text,
                        timestamp(now + ttl),
                    ],
                )?;
                IdempotencyClaim::Claimed
            }
            Some((scope_hash, payload_hash, status, content_type, body)) => {
                if scope_hash != scope.request_scope_sha256
                    || payload_hash != request_payload_sha256
                {
                    IdempotencyClaim::Mismatch
                } else if let Some(status) = status {
                    IdempotencyClaim::Completed(StoredIdempotentResponse {
                        status: u16::try_from(status).unwrap_or(200),
                        content_type,
                        body: body.unwrap_or_default(),
                    })
                } else {
                    IdempotencyClaim::InFlight
                }
            }
        };
        tx.commit()?;
        Ok(claim)
    }

    pub fn complete_idempotency_key(
        &self,
        scope: IdempotencyScope<'_>,
        response: &StoredIdempotentResponse,
        now: DateTime<Utc>,
    ) -> Result<bool> {
        let conn = self.connect()?;
        let changed = conn.execute(
            "UPDATE idempotency_keys
             SET status = 'completed', response_status = ?4, response_content_type = ?5,
                 response_body = ?6, completed_at = ?7
             WHERE owner_user_id = ?1 AND route = ?2 AND idempotency_key = ?3 AND status = 'processing'",
            params![
                scope.owner_user_id,
                scope.route,
                scope.key,
                i64::from(response.status),
                response.content_type,
                response.body,
                timestamp(now),
            ],
        )?;
        Ok(changed == 1)
    }

    pub fn release_idempotency_key(&self, scope: IdempotencyScope<'_>) -> Result<()> {
        let conn = self.connect()?;
        conn.execute(
            "DELETE FROM idempotency_keys
             WHERE owner_user_id = ?1 AND route = ?2 AND idempotency_key = ?3 AND status = 'processing'",
            params![scope.owner_user_id, scope.route, scope.key],
        )?;
        Ok(())
    }

    pub fn delete_expired_idempotency_keys(&self, now: DateTime<Utc>) -> Result<usize> {
        let conn = self.connect()?;
        Ok(conn.execute(
            "DELETE FROM idempotency_keys WHERE expires_at <= ?1",
            params![timestamp(now)],
        )?)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn setup() -> (Db, std::path::PathBuf) {
        let root = std::env::temp_dir().join(format!("retain-idempotency-{}", fastrand::u64(..)));
        std::fs::create_dir_all(root.join("db")).expect("create db dir");
        let db = Db::new(root.join("db/jobs.db"), root.clone());
        db.init().expect("init");
        (db, root)
    }

    fn scope<'a>(key: &'a str) -> IdempotencyScope<'a> {
        IdempotencyScope {
            owner_user_id: "local",
            route: "POST /api/v1/jobs",
            key,
            request_scope_sha256: "scope-hash",
        }
    }

    #[test]
    fn identical_key_and_payload_replays_stored_response_and_mismatch_conflicts() {
        let (db, root) = setup();
        let now = Utc::now();
        let scope = scope("same-key");
        assert_eq!(
            db.claim_idempotency_key(
                scope.clone(),
                "payload-hash",
                now,
                chrono::Duration::hours(24)
            )
            .unwrap(),
            IdempotencyClaim::Claimed
        );
        assert_eq!(
            db.claim_idempotency_key(
                scope.clone(),
                "payload-hash",
                now,
                chrono::Duration::hours(24)
            )
            .unwrap(),
            IdempotencyClaim::InFlight
        );
        let stored = StoredIdempotentResponse {
            status: 202,
            content_type: Some("application/json".to_string()),
            body: br#"{"job_id":"job-1"}"#.to_vec(),
        };
        assert!(db
            .complete_idempotency_key(scope.clone(), &stored, now)
            .unwrap());
        assert_eq!(
            db.claim_idempotency_key(
                scope.clone(),
                "payload-hash",
                now,
                chrono::Duration::hours(24)
            )
            .unwrap(),
            IdempotencyClaim::Completed(stored)
        );
        assert_eq!(
            db.claim_idempotency_key(scope, "different-payload", now, chrono::Duration::hours(24))
                .unwrap(),
            IdempotencyClaim::Mismatch
        );
        std::fs::remove_dir_all(root).ok();
    }

    #[test]
    fn expired_key_is_pruned_and_can_be_claimed_again() {
        let (db, root) = setup();
        let scope = scope("expired");
        let then = Utc::now() - chrono::Duration::hours(25);
        assert_eq!(
            db.claim_idempotency_key(
                scope.clone(),
                "old-payload",
                then,
                chrono::Duration::hours(24)
            )
            .unwrap(),
            IdempotencyClaim::Claimed
        );
        let response = StoredIdempotentResponse {
            status: 200,
            content_type: None,
            body: b"{}".to_vec(),
        };
        db.complete_idempotency_key(scope.clone(), &response, then)
            .unwrap();
        assert_eq!(db.delete_expired_idempotency_keys(Utc::now()).unwrap(), 1);
        assert_eq!(
            db.claim_idempotency_key(
                scope,
                "new-payload",
                Utc::now(),
                chrono::Duration::hours(24)
            )
            .unwrap(),
            IdempotencyClaim::Claimed
        );
        std::fs::remove_dir_all(root).ok();
    }
}
