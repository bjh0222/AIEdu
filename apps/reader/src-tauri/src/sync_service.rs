use crate::error::{ReaderError, ReaderResult, SyncFailure};
use base64::{engine::general_purpose::STANDARD as BASE64, Engine as _};
use reqwest::{
    blocking::{Client, Response},
    redirect::Policy,
    StatusCode, Url,
};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::Read,
    path::PathBuf,
    time::{Duration, SystemTime, UNIX_EPOCH},
};
use tauri::{AppHandle, Manager};

const SESSION_SCHEMA: &str = "aiedu.reader.sync-session.v1";
const SESSION_MAX_BYTES: u64 = 64 * 1024;
const TOKEN_PREFIX: &str = "rdev_";
const TOKEN_MIN_LEN: usize = 40;
const TOKEN_MAX_LEN: usize = 256;
const MAX_URL_BYTES: usize = 2048;
const MAX_ETAG_BYTES: usize = 256;
const MAX_PAIR_RESPONSE_BYTES: u64 = 64 * 1024;
const MAX_SNAPSHOT_BYTES: u64 = 16 * 1024 * 1024;
const MAX_MATERIAL_TEXT_BYTES: u64 = 8 * 1024 * 1024;
const MAX_ASSET_BYTES: u64 = 16 * 1024 * 1024;
const MAX_MATERIAL_CONTENT_BYTES: u64 = 64 * 1024 * 1024;
const MAX_ERROR_BYTES: u64 = 64 * 1024;

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(rename_all = "camelCase")]
struct StoredSession {
    #[serde(alias = "schema")]
    schema: String,
    #[serde(alias = "server_url")]
    server_url: String,
    #[serde(alias = "device_id")]
    device_id: String,
    #[serde(alias = "device_name")]
    device_name: String,
    #[serde(alias = "owner_id")]
    owner_id: String,
    #[serde(alias = "owner_display_name")]
    owner_display_name: String,
    #[serde(alias = "token")]
    token: String,
    #[serde(default, alias = "last_sync_at")]
    last_sync_at: String,
    #[serde(default, alias = "last_etag")]
    last_etag: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SyncStatus {
    pub configured: bool,
    pub server_url: String,
    pub device_id: String,
    pub device_name: String,
    pub owner_id: String,
    pub owner_display_name: String,
    pub last_sync_at: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct SnapshotResult {
    pub not_modified: bool,
    pub etag: String,
    pub snapshot: Option<Value>,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct AssetPayload {
    pub blob_hash: String,
    pub mime: String,
    pub sha256: String,
    pub encoding: String,
    pub content: String,
}

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "snake_case")]
pub struct MaterialContentPayload {
    pub material_id: String,
    pub mime: String,
    pub sha256: String,
    pub integrity: String,
    pub encoding: String,
    pub content: String,
}

fn session_path(app: &AppHandle) -> ReaderResult<PathBuf> {
    let data_dir = app.path().app_data_dir().map_err(ReaderError::io)?;
    Ok(data_dir.join("reader").join("sync-session.json"))
}

fn read_session(app: &AppHandle) -> ReaderResult<Option<StoredSession>> {
    let path = session_path(app)?;
    let metadata = match fs::symlink_metadata(&path) {
        Ok(metadata) => metadata,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(error) => return Err(ReaderError::io(error)),
    };
    if metadata.file_type().is_symlink() || !metadata.file_type().is_file() {
        return Err(ReaderError::Data(
            "Reader sync session is not a regular file".to_string(),
        ));
    }
    if metadata.len() > SESSION_MAX_BYTES {
        return Err(limit_error(
            "sync session",
            SESSION_MAX_BYTES,
            metadata.len(),
        ));
    }
    let raw = fs::read(&path).map_err(ReaderError::io)?;
    let session: StoredSession = serde_json::from_slice(&raw)
        .map_err(|_| ReaderError::Data("Reader sync session is corrupt".to_string()))?;
    validate_stored_session(&session)?;
    Ok(Some(session))
}

fn validate_stored_session(session: &StoredSession) -> ReaderResult<()> {
    if session.schema != SESSION_SCHEMA {
        return Err(ReaderError::Data(
            "Reader sync session schema is invalid".to_string(),
        ));
    }
    let server_url = validate_server_url(&session.server_url)?;
    if server_url != session.server_url {
        return Err(ReaderError::Data(
            "Reader sync session server URL is invalid".to_string(),
        ));
    }
    validate_token(&session.token)?;
    validate_text_field(&session.device_id, "device_id", 128, false)?;
    validate_text_field(&session.device_name, "device_name", 120, false)?;
    validate_text_field(&session.owner_id, "owner_id", 128, false)?;
    validate_text_field(
        &session.owner_display_name,
        "owner_display_name",
        256,
        false,
    )?;
    validate_text_field(&session.last_sync_at, "last_sync_at", 64, true)?;
    validate_text_field(&session.last_etag, "last_etag", MAX_ETAG_BYTES, true)?;
    if !session.last_etag.is_empty() {
        parse_etag_hash(&session.last_etag)?;
    }
    Ok(())
}

fn validate_text_field(
    value: &str,
    name: &str,
    max_bytes: usize,
    allow_empty: bool,
) -> ReaderResult<()> {
    if (!allow_empty && value.trim().is_empty())
        || value.len() > max_bytes
        || value.chars().any(char::is_control)
    {
        return Err(ReaderError::Data(format!(
            "Reader sync session field is invalid: {name}"
        )));
    }
    Ok(())
}

fn validate_token(token: &str) -> ReaderResult<()> {
    if !token.starts_with(TOKEN_PREFIX)
        || token.len() < TOKEN_MIN_LEN
        || token.len() > TOKEN_MAX_LEN
        || !token
            .bytes()
            .all(|byte| byte.is_ascii_alphanumeric() || byte == b'_' || byte == b'-')
    {
        return Err(ReaderError::Data(
            "Reader sync device token is invalid".to_string(),
        ));
    }
    Ok(())
}

fn sync_platform() -> &'static str {
    if cfg!(target_os = "android") {
        "android"
    } else if cfg!(target_os = "ios") {
        "ios"
    } else {
        "desktop"
    }
}

fn write_session(app: &AppHandle, session: &StoredSession) -> ReaderResult<()> {
    validate_stored_session(session)?;
    let path = session_path(app)?;
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(ReaderError::io)?;
    }
    let temporary = path.with_extension(format!("json.next.{}", uuid::Uuid::new_v4()));
    let bytes = serde_json::to_vec_pretty(session).map_err(ReaderError::data)?;
    if let Err(error) = fs::write(&temporary, bytes) {
        let _ = fs::remove_file(&temporary);
        return Err(ReaderError::io(error));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        if let Err(error) = fs::set_permissions(&temporary, fs::Permissions::from_mode(0o600)) {
            let _ = fs::remove_file(&temporary);
            return Err(ReaderError::io(error));
        }
    }
    replace_session_file(&temporary, &path)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        fs::set_permissions(&path, fs::Permissions::from_mode(0o600)).map_err(ReaderError::io)?;
    }
    Ok(())
}

fn replace_session_file(temporary: &std::path::Path, path: &std::path::Path) -> ReaderResult<()> {
    match fs::rename(temporary, path) {
        Ok(()) => Ok(()),
        Err(first_error) => {
            #[cfg(windows)]
            {
                if path.exists()
                    && (first_error.kind() == std::io::ErrorKind::AlreadyExists
                        || first_error.kind() == std::io::ErrorKind::PermissionDenied)
                {
                    fs::remove_file(path).map_err(ReaderError::io)?;
                    if let Err(second_error) = fs::rename(temporary, path) {
                        let _ = fs::remove_file(temporary);
                        return Err(ReaderError::io(second_error));
                    }
                    return Ok(());
                }
            }
            let _ = fs::remove_file(temporary);
            Err(ReaderError::io(first_error))
        }
    }
}

fn clear_session_file(app: &AppHandle) -> ReaderResult<()> {
    let path = session_path(app)?;
    match fs::remove_file(&path) {
        Ok(()) => {}
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => {}
        Err(error) => return Err(ReaderError::io(error)),
    }
    let Some(parent) = path.parent() else {
        return Ok(());
    };
    let entries = match fs::read_dir(parent) {
        Ok(entries) => entries,
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(error) => return Err(ReaderError::io(error)),
    };
    for entry in entries {
        let entry = entry.map_err(ReaderError::io)?;
        let name = entry.file_name();
        if name.to_string_lossy().starts_with("sync-session.json.next") {
            fs::remove_file(entry.path()).map_err(ReaderError::io)?;
        }
    }
    Ok(())
}

fn require_session(app: &AppHandle) -> ReaderResult<StoredSession> {
    read_session(app)?.ok_or_else(|| ReaderError::Data("Reader 尚未配对".to_string()))
}

fn is_loopback_host(host: &str) -> bool {
    let host = host
        .trim_matches(|character| character == '[' || character == ']')
        .trim_end_matches('.');
    host.eq_ignore_ascii_case("localhost")
        || host
            .parse::<std::net::IpAddr>()
            .map(|address| address.is_loopback())
            .unwrap_or(false)
}

fn is_debug_http_host(host: &str) -> bool {
    let host = host
        .trim_matches(|character| character == '[' || character == ']')
        .trim_end_matches('.');
    if is_loopback_host(host) || host.to_ascii_lowercase().ends_with(".local") {
        return true;
    }
    match host.parse::<std::net::IpAddr>() {
        Ok(std::net::IpAddr::V4(address)) => {
            let octets = address.octets();
            address.is_private()
                || address.is_link_local()
                || (octets[0] == 100 && (64..=127).contains(&octets[1]))
        }
        Ok(std::net::IpAddr::V6(address)) => {
            address.is_loopback() || address.is_unique_local() || address.is_unicast_link_local()
        }
        Err(_) => false,
    }
}

fn validate_server_url(raw: &str) -> ReaderResult<String> {
    let trimmed = raw.trim();
    if trimmed.is_empty() || trimmed.len() > MAX_URL_BYTES {
        return Err(ReaderError::Data("同步服务器地址无效".to_string()));
    }
    let url =
        Url::parse(trimmed).map_err(|_| ReaderError::Data("同步服务器地址无效".to_string()))?;
    if !url.username().is_empty()
        || url.password().is_some()
        || url.query().is_some()
        || url.fragment().is_some()
    {
        return Err(ReaderError::Data(
            "同步服务器地址不能包含凭据、查询参数或片段".to_string(),
        ));
    }
    let host = url
        .host_str()
        .filter(|value| !value.is_empty())
        .ok_or_else(|| ReaderError::Data("同步服务器地址缺少主机".to_string()))?;
    if url.scheme() == "http" {
        if !cfg!(debug_assertions) || !is_debug_http_host(host) {
            return Err(ReaderError::Data(
                "同步服务器必须使用 HTTPS；Debug 构建仅允许本机或局域网 HTTP".to_string(),
            ));
        }
    } else if url.scheme() != "https" {
        return Err(ReaderError::Data(
            "同步服务器必须使用 HTTPS".to_string(),
        ));
    }
    let mut normalized = url.to_string();
    while normalized.ends_with('/') {
        normalized.pop();
    }
    Ok(normalized)
}

fn client() -> ReaderResult<Client> {
    Client::builder()
        .connect_timeout(Duration::from_secs(15))
        .timeout(Duration::from_secs(90))
        .user_agent("AI-Edu-Reader/0.1")
        .redirect(Policy::none())
        .build()
        .map_err(|_| ReaderError::Data("无法建立同步网络客户端".to_string()))
}

fn limit_error(kind: &'static str, limit: u64, actual: u64) -> ReaderError {
    ReaderError::LimitExceeded {
        kind,
        limit,
        actual,
    }
}

fn read_limited_body(
    response: Response,
    limit: u64,
    kind: &'static str,
) -> ReaderResult<Vec<u8>> {
    if let Some(length) = response.content_length() {
        if length > limit {
            return Err(limit_error(kind, limit, length));
        }
    }
    let mut reader = response.take(limit.saturating_add(1));
    let mut body = Vec::new();
    reader
        .read_to_end(&mut body)
        .map_err(|_| ReaderError::Data(format!("{kind}读取失败")))?;
    let actual = body.len() as u64;
    if actual > limit {
        return Err(limit_error(kind, limit, actual));
    }
    Ok(body)
}

fn error_code_from_body(status: StatusCode, body: &[u8]) -> String {
    serde_json::from_slice::<Value>(body)
        .ok()
        .and_then(|value| {
            value
                .get("code")
                .and_then(Value::as_str)
                .map(str::to_string)
        })
        .filter(|value| !value.is_empty() && value.len() <= 128)
        .unwrap_or_else(|| format!("HTTP_{}", status.as_u16()))
}

fn sync_failure(code: impl Into<String>, stage: &str, retryable: bool, message: impl Into<String>) -> ReaderError {
    ReaderError::Sync(SyncFailure {
        code: code.into(),
        stage: stage.to_string(),
        retryable,
        message: message.into(),
    })
}

fn response_error(response: Response, stage: &str) -> ReaderError {
    let status = response.status();
    let body = read_limited_body(response, MAX_ERROR_BYTES, "error response").unwrap_or_default();
    let code = error_code_from_body(status, &body);
    let parsed = serde_json::from_slice::<Value>(&body).ok();
    let message = parsed
        .as_ref()
        .and_then(|value| value.get("message"))
        .and_then(Value::as_str)
        .filter(|value| !value.trim().is_empty() && value.len() <= 512)
        .map(str::to_string)
        .unwrap_or_else(|| format!("同步服务拒绝请求：{code}（{status}）"));
    let retryable = parsed
        .as_ref()
        .and_then(|value| value.get("retryable"))
        .and_then(Value::as_bool)
        .unwrap_or(status.is_server_error() || status == StatusCode::TOO_MANY_REQUESTS);
    sync_failure(code, stage, retryable, message)
}

fn network_failure(stage: &str, message: &str, error: reqwest::Error) -> ReaderError {
    let code = if error.is_timeout() { "READER_NETWORK_TIMEOUT" } else { "READER_NETWORK_UNREACHABLE" };
    sync_failure(code, stage, true, message)
}

fn string_field(value: &Value, key: &str) -> ReaderResult<String> {
    value
        .get(key)
        .and_then(Value::as_str)
        .map(str::to_string)
        .ok_or_else(|| ReaderError::Data(format!("同步服务响应缺少 {key}")))
}

fn now_seconds() -> String {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|value| value.as_secs())
        .unwrap_or(0)
        .to_string()
}

fn validate_material_id(material_id: &str) -> ReaderResult<()> {
    if material_id.is_empty()
        || material_id.len() > 64
        || material_id
            .chars()
            .any(|character| !character.is_ascii_alphanumeric() && character != '-')
    {
        return Err(ReaderError::Data("资料标识无效".to_string()));
    }
    Ok(())
}

fn validate_hash(value: &str) -> ReaderResult<String> {
    if value.len() != 64 || !value.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        return Err(ReaderError::Data("SHA-256 hash 无效".to_string()));
    }
    Ok(value.to_ascii_lowercase())
}

fn normalize_etag(raw: &str) -> ReaderResult<String> {
    let value = raw.trim();
    if value.is_empty() || value.len() > MAX_ETAG_BYTES {
        return Err(ReaderError::Data("同步响应 ETag 无效".to_string()));
    }
    let value = value.strip_prefix("W/").unwrap_or(value);
    let inner = if let Some(inner) = value
        .strip_prefix('"')
        .and_then(|inner| inner.strip_suffix('"'))
    {
        inner
    } else if value.len() == 64 && value.bytes().all(|byte| byte.is_ascii_hexdigit()) {
        // Accept the legacy bare hash stored by the first Reader sync build.
        value
    } else {
        return Err(ReaderError::Data("同步响应 ETag 无效".to_string()));
    };
    if inner.is_empty()
        || inner.len() > MAX_ETAG_BYTES
        || inner
            .bytes()
            .any(|byte| !byte.is_ascii_graphic() || byte == b'"')
    {
        return Err(ReaderError::Data("同步响应 ETag 无效".to_string()));
    }
    Ok(format!("\"{inner}\""))
}

fn request_etag_or_empty(raw: &str) -> String {
    if raw.trim().is_empty() {
        String::new()
    } else {
        normalize_etag(raw).unwrap_or_default()
    }
}

fn parse_etag_hash(raw: &str) -> ReaderResult<String> {
    let normalized = normalize_etag(raw)?;
    let value = normalized
        .strip_prefix('"')
        .and_then(|inner| inner.strip_suffix('"'))
        .ok_or_else(|| ReaderError::Data("同步响应 ETag 无效".to_string()))?;
    validate_hash(value)
}
fn sha256_hex(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

fn encode_verified_base64(bytes: &[u8], expected: Option<&str>) -> ReaderResult<(String, String)> {
    let digest = sha256_hex(bytes);
    if let Some(expected) = expected {
        let expected = validate_hash(expected)?;
        if digest != expected {
            return Err(ReaderError::Data("同步响应 hash 校验失败".to_string()));
        }
    }
    Ok((BASE64.encode(bytes), digest))
}

fn normalized_integrity(value: Option<&str>) -> String {
    match value.map(|item| item.trim().to_ascii_lowercase()) {
        Some(value) if value == "verified" => "verified".to_string(),
        Some(value) if value == "unverified" => "unverified".to_string(),
        _ => "unknown".to_string(),
    }
}

fn verify_material_text(value: &Value) -> ReaderResult<()> {
    let text = value
        .get("text")
        .and_then(Value::as_str)
        .ok_or_else(|| ReaderError::Data("资料文本响应缺少 text".to_string()))?;
    let actual = sha256_hex(text.as_bytes());
    for key in ["sha256", "computed_sha256"] {
        if let Some(declared) = value.get(key).and_then(Value::as_str) {
            if declared.is_empty() {
                continue;
            }
            let declared = validate_hash(declared)?;
            if declared != actual {
                return Err(ReaderError::Data(format!(
                    "资料文本 {key} hash 校验失败"
                )));
            }
        }
    }
    Ok(())
}

pub fn status(app: &AppHandle) -> ReaderResult<SyncStatus> {
    Ok(match read_session(app)? {
        Some(session) => SyncStatus {
            configured: true,
            server_url: session.server_url,
            device_id: session.device_id,
            device_name: session.device_name,
            owner_id: session.owner_id,
            owner_display_name: session.owner_display_name,
            last_sync_at: session.last_sync_at,
        },
        None => SyncStatus {
            configured: false,
            server_url: String::new(),
            device_id: String::new(),
            device_name: String::new(),
            owner_id: String::new(),
            owner_display_name: String::new(),
            last_sync_at: String::new(),
        },
    })
}

pub fn login(
    app: &AppHandle,
    server_url: &str,
    code: &str,
    device_name: &str,
) -> ReaderResult<SyncStatus> {
    let base = validate_server_url(server_url)?;
    let code = code.trim();
    if code.is_empty() || code.len() > 64 {
        return Err(ReaderError::Data("请输入有效配对码".to_string()));
    }
    let name = if device_name.trim().is_empty() {
        "Reader"
    } else {
        device_name.trim()
    };
    validate_text_field(name, "device_name", 120, false)?;
    let response = client()?
        .post(format!("{base}/api/v2/reader/devices/pair"))
        .json(&json!({
            "code": code,
            "device_name": name,
            "platform": sync_platform()
        }))
        .send()
        .map_err(|error| network_failure("pairing", "无法连接同步服务器", error))?;
    if !response.status().is_success() {
        return Err(response_error(response, "pairing"));
    }
    let body = read_limited_body(response, MAX_PAIR_RESPONSE_BYTES, "pair response")?;
    let value: Value = serde_json::from_slice(&body)
        .map_err(|_| ReaderError::Data("配对响应不是有效 JSON".to_string()))?;
    let owner = value
        .get("owner")
        .cloned()
        .unwrap_or_else(|| json!({}));
    let token = string_field(&value, "token")?;
    validate_token(&token)?;
    let session = StoredSession {
        schema: SESSION_SCHEMA.to_string(),
        server_url: base,
        device_id: string_field(&value, "device_id")?,
        device_name: string_field(&value, "device_name")?,
        owner_id: string_field(&owner, "id")?,
        owner_display_name: string_field(&owner, "display_name")?,
        token,
        last_sync_at: String::new(),
        last_etag: String::new(),
    };
    write_session(app, &session)?;
    status(app)
}

pub fn snapshot(app: &AppHandle, etag: Option<String>) -> ReaderResult<SnapshotResult> {
    let mut session = require_session(app)?;
    let raw_request_etag = etag
        .as_deref()
        .map(str::trim)
        .filter(|value| !value.is_empty())
        .map(str::to_string)
        .unwrap_or_else(|| session.last_etag.clone());
    // A stale ETag from an older app build or owner must never block a full sync.
    let request_etag = request_etag_or_empty(&raw_request_etag);
    let mut request = client()?
        .get(format!("{}/api/v2/reader/sync", session.server_url))
        .bearer_auth(&session.token);
    if !request_etag.is_empty() {
        request = request.header(reqwest::header::IF_NONE_MATCH, &request_etag);
    }
    let response = request
        .send()
        .map_err(|error| network_failure("snapshot", "同步网络不可用，继续使用本地缓存", error))?;
    if response.status() == StatusCode::NOT_MODIFIED {
        session.last_sync_at = now_seconds();
        write_session(app, &session)?;
        return Ok(SnapshotResult {
            not_modified: true,
            etag: request_etag,
            snapshot: None,
        });
    }
    if !response.status().is_success() {
        return Err(response_error(response, "snapshot"));
    }
    let response_etag = response
        .headers()
        .get(reqwest::header::ETAG)
        .and_then(|value| value.to_str().ok())
        .ok_or_else(|| sync_failure(
            "READER_SNAPSHOT_ETAG_MISSING",
            "snapshot",
            false,
            "同步响应缺少 ETag",
        ))?;
    let response_etag = normalize_etag(response_etag).map_err(|_| {
        sync_failure(
            "READER_SNAPSHOT_ETAG_INVALID",
            "snapshot",
            false,
            "同步响应 ETag 无效",
        )
    })?;
    let body = read_limited_body(response, MAX_SNAPSHOT_BYTES, "snapshot response")?;
    let value: Value = serde_json::from_slice(&body)
        .map_err(|_| sync_failure("READER_SNAPSHOT_INVALID_JSON", "snapshot", false, "同步快照不是有效 JSON"))?;
    session.last_etag = response_etag.clone();
    session.last_sync_at = now_seconds();
    write_session(app, &session)?;
    Ok(SnapshotResult {
        not_modified: false,
        etag: response_etag,
        snapshot: Some(value),
    })
}

pub fn material_text(app: &AppHandle, material_id: &str) -> ReaderResult<Value> {
    validate_material_id(material_id)?;
    let session = require_session(app)?;
    let response = client()?
        .get(format!(
            "{}/api/v2/reader/materials/{material_id}/text",
            session.server_url
        ))
        .bearer_auth(&session.token)
        .send()
        .map_err(|error| network_failure("material_text", "资料文本下载失败", error))?;
    if !response.status().is_success() {
        return Err(response_error(response, "material_text"));
    }
    let body = read_limited_body(response, MAX_MATERIAL_TEXT_BYTES, "material text response")?;
    let value: Value = serde_json::from_slice(&body)
        .map_err(|_| ReaderError::Data("资料文本响应无效".to_string()))?;
    verify_material_text(&value)?;
    Ok(value)
}

pub fn asset(app: &AppHandle, blob_hash: &str) -> ReaderResult<AssetPayload> {
    let blob_hash = validate_hash(blob_hash)?;
    let session = require_session(app)?;
    let response = client()?
        .get(format!(
            "{}/api/v2/reader/assets/{blob_hash}",
            session.server_url
        ))
        .bearer_auth(&session.token)
        .send()
        .map_err(|error| network_failure("asset", "图片下载失败", error))?;
    if !response.status().is_success() {
        return Err(response_error(response, "asset"));
    }
    let mime = response
        .headers()
        .get(reqwest::header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .unwrap_or("application/octet-stream")
        .to_string();
    let bytes = read_limited_body(response, MAX_ASSET_BYTES, "asset response")?;
    let (content, sha256) = encode_verified_base64(&bytes, Some(&blob_hash))?;
    Ok(AssetPayload {
        blob_hash,
        mime,
        sha256,
        encoding: "base64".to_string(),
        content,
    })
}

pub fn material_content(app: &AppHandle, material_id: &str) -> ReaderResult<MaterialContentPayload> {
    validate_material_id(material_id)?;
    let session = require_session(app)?;
    let response = client()?
        .get(format!(
            "{}/api/v2/reader/materials/{material_id}/content",
            session.server_url
        ))
        .bearer_auth(&session.token)
        .send()
        .map_err(|error| network_failure("material_content", "资料内容下载失败", error))?;
    if !response.status().is_success() {
        return Err(response_error(response, "material_content"));
    }
    let mime = response
        .headers()
        .get(reqwest::header::CONTENT_TYPE)
        .and_then(|value| value.to_str().ok())
        .unwrap_or("application/octet-stream")
        .to_string();
    let etag = response
        .headers()
        .get(reqwest::header::ETAG)
        .and_then(|value| value.to_str().ok())
        .ok_or_else(|| ReaderError::Data("资料内容响应缺少 ETag".to_string()))?;
    let expected_hash = parse_etag_hash(etag)?;
    let integrity = normalized_integrity(
        response
            .headers()
            .get("x-ai-edu-integrity")
            .and_then(|value| value.to_str().ok()),
    );
    let bytes = read_limited_body(response, MAX_MATERIAL_CONTENT_BYTES, "material content response")?;
    let (content, sha256) = encode_verified_base64(&bytes, Some(&expected_hash))?;
    Ok(MaterialContentPayload {
        material_id: material_id.to_string(),
        mime,
        sha256,
        integrity,
        encoding: "base64".to_string(),
        content,
    })
}

pub fn logout(app: &AppHandle) -> ReaderResult<SyncStatus> {
    let Some(session) = read_session(app)? else {
        return status(app);
    };
    let response = client()?
        .post(format!(
            "{}/api/v2/reader/devices/self/revoke",
            session.server_url
        ))
        .bearer_auth(&session.token)
        .send()
        .map_err(|error| network_failure("device_revoke", "无法在线撤销设备；仍保留本机配对以便重试", error))?;
    if !response.status().is_success() {
        return Err(response_error(response, "device_revoke"));
    }
    clear_session_file(app)?;
    status(app)
}

pub fn forget(app: &AppHandle) -> ReaderResult<SyncStatus> {
    clear_session_file(app)?;
    status(app)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn loopback_detection_handles_ipv4_ipv6_and_hostnames() {
        for host in ["127.0.0.1", "127.0.0.2", "::1", "[::1]", "localhost"] {
            assert!(is_loopback_host(host), "expected loopback: {host}");
        }
        for host in ["127.0.0.1.example", "::2", "[::2]", "example.com"] {
            assert!(!is_loopback_host(host), "expected non-loopback: {host}");
        }
    }

    #[test]
    fn validates_https_and_debug_loopback_urls() {
        assert_eq!(
            validate_server_url("https://reader.example.test/").unwrap(),
            "https://reader.example.test"
        );
        assert!(validate_server_url("https://[::1]:8443").is_ok());
        assert!(validate_server_url("http://reader.example.test").is_err());
        assert!(validate_server_url("https://user:pass@reader.example.test").is_err());
        assert!(validate_server_url("https://reader.example.test/?token=x").is_err());
        assert!(validate_server_url("https://reader.example.test/#fragment").is_err());
        if cfg!(debug_assertions) {
            assert!(validate_server_url("http://127.0.0.1:8010").is_ok());
            assert!(validate_server_url("http://127.0.0.2:8010").is_ok());
            assert!(validate_server_url("http://[::1]:8010").is_ok());
            assert!(validate_server_url("http://192.168.1.20:3001").is_ok());
            assert!(validate_server_url("http://10.0.2.2:3001").is_ok());
            assert!(validate_server_url("http://100.64.0.1:3001").is_ok());
            assert!(validate_server_url("http://reader-pc.local:3001").is_ok());
        } else {
            assert!(validate_server_url("http://127.0.0.1:8010").is_err());
            assert!(validate_server_url("http://[::1]:8010").is_err());
            assert!(validate_server_url("http://192.168.1.20:3001").is_err());
        }
    }

    #[test]
    fn extracts_bounded_error_codes_from_response_bodies() {
        assert_eq!(
            error_code_from_body(
                StatusCode::UNAUTHORIZED,
                br#"{"code":"READER_DEVICE_UNAUTHORIZED"}"#
            ),
            "READER_DEVICE_UNAUTHORIZED"
        );
        assert_eq!(
            error_code_from_body(StatusCode::BAD_GATEWAY, b"not-json"),
            "HTTP_502"
        );
        assert_eq!(
            error_code_from_body(StatusCode::UNAUTHORIZED, br#"{"code":""}"#),
            "HTTP_401"
        );
    }

    #[test]
    fn rejects_invalid_persisted_session_shape_and_token() {
        let valid = StoredSession {
            schema: SESSION_SCHEMA.to_string(),
            server_url: "https://reader.example.test".to_string(),
            device_id: "device-1".to_string(),
            device_name: "Reader phone".to_string(),
            owner_id: "owner-1".to_string(),
            owner_display_name: "Reader owner".to_string(),
            token: format!("rdev_{}", "a".repeat(40)),
            last_sync_at: String::new(),
            last_etag: String::new(),
        };
        assert!(validate_stored_session(&valid).is_ok());
        let mut invalid_schema = valid.clone();
        invalid_schema.schema = "wrong".to_string();
        assert!(validate_stored_session(&invalid_schema).is_err());
        let mut invalid_token = valid.clone();
        invalid_token.token = "rdev_short".to_string();
        assert!(validate_stored_session(&invalid_token).is_err());
        let mut invalid_url = valid;
        invalid_url.server_url = "http://reader.example.test".to_string();
        assert!(validate_stored_session(&invalid_url).is_err());
    }

    #[test]
    fn normalizes_snapshot_etags_and_ignores_invalid_cached_values() {
        let digest = sha256_hex(b"Reader");
        let quoted = format!("\"{digest}\"");
        assert_eq!(normalize_etag(&quoted).unwrap(), quoted);
        assert_eq!(normalize_etag(&digest).unwrap(), quoted);
        assert_eq!(normalize_etag(&format!("W/\"{digest}\"")).unwrap(), quoted);
        assert_eq!(request_etag_or_empty("legacy-cache-value"), "");
        assert_eq!(request_etag_or_empty(&quoted), quoted);
        assert!(normalize_etag("not-an-etag").is_err());
    }
    #[test]
    fn validates_base64_and_hash_payloads() {
        let digest = sha256_hex(b"Reader");
        assert_eq!(digest.len(), 64);
        let (encoded, returned) =
            encode_verified_base64(b"Reader", Some(&digest)).unwrap();
        assert_eq!(encoded, "UmVhZGVy");
        assert_eq!(returned, digest);
        let expected = format!("\"{}\"", digest);
        assert_eq!(parse_etag_hash(&expected).unwrap(), digest);
        assert!(encode_verified_base64(b"Reader", Some(&"0".repeat(64))).is_err());
        assert!(parse_etag_hash("not-an-etag").is_err());
        let token = format!("rdev_{}", "a".repeat(40));
        assert!(validate_token(&token).is_ok());
        assert!(validate_token("rdev_short").is_err());
        assert!(validate_token(&format!("rdev_{}", "a".repeat(TOKEN_MAX_LEN))).is_err());
    }
}
