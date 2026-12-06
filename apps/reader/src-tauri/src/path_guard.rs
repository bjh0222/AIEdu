use crate::{
    error::{ReaderError, ReaderResult},
    limits::{MAX_PATH_BYTES, MAX_PATH_COMPONENTS, MAX_SEGMENT_BYTES},
};
use std::collections::HashMap;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PathNodeKind {
    Directory,
    File,
}

#[derive(Debug, Clone)]
pub struct SeenPath {
    original: String,
    kind: PathNodeKind,
}

pub fn validate_relative_path(path: &str) -> ReaderResult<()> {
    if path.is_empty()
        || path.len() > MAX_PATH_BYTES
        || path.starts_with('/')
        || path.starts_with('\\')
        || path.contains('\\')
        || path.contains('\0')
        || looks_like_windows_drive(path)
    {
        return Err(ReaderError::InvalidPath {
            path: path.to_string(),
        });
    }

    let components: Vec<&str> = path.split('/').collect();
    if components.len() > MAX_PATH_COMPONENTS
        || components.iter().any(|component| component.is_empty())
    {
        return Err(ReaderError::InvalidPath {
            path: path.to_string(),
        });
    }

    for component in components {
        validate_segment(component)?;
    }
    Ok(())
}

pub fn validate_segment(segment: &str) -> ReaderResult<()> {
    if segment.is_empty()
        || segment.len() > MAX_SEGMENT_BYTES
        || segment == "."
        || segment == ".."
        || segment != segment.trim()
        || segment.ends_with('.')
        || segment.contains('\0')
        || segment.contains('/')
        || segment.contains('\\')
        || segment.chars().any(char::is_control)
        || segment
            .chars()
            .any(|character| matches!(character, '<' | '>' | ':' | '"' | '|' | '?' | '*'))
        || is_windows_reserved(segment)
    {
        return Err(ReaderError::InvalidPath {
            path: segment.to_string(),
        });
    }
    Ok(())
}

pub fn register_path(
    seen: &mut HashMap<String, SeenPath>,
    path: &str,
    kind: PathNodeKind,
) -> ReaderResult<()> {
    validate_relative_path(path)?;
    let components: Vec<&str> = path.split('/').collect();
    for index in 0..components.len() {
        let current = components[..=index].join("/");
        let current_kind = if index + 1 == components.len() {
            kind
        } else {
            PathNodeKind::Directory
        };
        let key = current.to_lowercase();
        if let Some(existing) = seen.get(&key) {
            if existing.original != current || existing.kind != current_kind {
                return Err(ReaderError::CaseCollision {
                    first: existing.original.clone(),
                    second: current,
                });
            }
        } else {
            seen.insert(
                key,
                SeenPath {
                    original: current,
                    kind: current_kind,
                },
            );
        }
    }
    Ok(())
}

pub fn is_markdown_path(path: &str) -> bool {
    path.rsplit_once('.')
        .map(|(_, extension)| extension.eq_ignore_ascii_case("md"))
        .unwrap_or(false)
}

pub fn image_mime(path: &str) -> Option<&'static str> {
    match path
        .rsplit_once('.')
        .map(|(_, extension)| extension.to_ascii_lowercase())
        .as_deref()
    {
        Some("png") => Some("image/png"),
        Some("jpg") | Some("jpeg") => Some("image/jpeg"),
        Some("gif") => Some("image/gif"),
        Some("webp") => Some("image/webp"),
        Some("avif") => Some("image/avif"),
        _ => None,
    }
}

pub fn validate_image_header(path: &str, header: &[u8]) -> ReaderResult<()> {
    let extension = path
        .rsplit_once('.')
        .map(|(_, extension)| extension.to_ascii_lowercase());
    let valid = match extension.as_deref() {
        Some("png") => header.starts_with(&[0x89, b'P', b'N', b'G', 0x0d, 0x0a, 0x1a, 0x0a]),
        Some("jpg") | Some("jpeg") => header.starts_with(&[0xff, 0xd8, 0xff]),
        Some("gif") => header.starts_with(b"GIF87a") || header.starts_with(b"GIF89a"),
        Some("webp") => {
            header.len() >= 12 && header.starts_with(b"RIFF") && &header[8..12] == b"WEBP"
        }
        Some("avif") => {
            header.len() >= 12
                && &header[4..8] == b"ftyp"
                && (&header[8..12] == b"avif" || &header[8..12] == b"avis")
        }
        _ => false,
    };

    if valid {
        Ok(())
    } else {
        Err(ReaderError::UnsupportedFile {
            path: path.to_string(),
        })
    }
}

pub fn is_known_junk_file(name: &str) -> bool {
    matches!(
        name.to_ascii_lowercase().as_str(),
        ".ds_store" | "thumbs.db" | "desktop.ini" | ".picasa.ini"
    )
}

pub fn is_skipped_directory(name: &str) -> bool {
    matches!(
        name.to_ascii_lowercase().as_str(),
        ".git" | ".svn" | ".hg" | ".idea" | "__macosx" | "node_modules"
    )
}

fn looks_like_windows_drive(path: &str) -> bool {
    let bytes = path.as_bytes();
    bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':'
}

fn is_windows_reserved(segment: &str) -> bool {
    let stem = segment.split('.').next().unwrap_or(segment).to_ascii_uppercase();
    matches!(stem.as_str(), "CON" | "PRN" | "AUX" | "NUL")
        || stem
            .strip_prefix("COM")
            .map(|value| matches!(value, "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9"))
            .unwrap_or(false)
        || stem
            .strip_prefix("LPT")
            .map(|value| matches!(value, "1" | "2" | "3" | "4" | "5" | "6" | "7" | "8" | "9"))
            .unwrap_or(false)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn rejects_traversal_and_platform_ambiguity() {
        let invalid = [
            "../chapter.md",
            "chapter/../../escape.md",
            "/absolute.md",
            "C:/Windows/file.md",
            "C:\\Windows\\file.md",
            "folder//file.md",
            "folder/./file.md",
            "folder\\file.md",
            "CON.md",
            "LPT1/readme.md",
            "trailing./readme.md",
            "trailing /readme.md",
            "nul\0byte.md",
        ];
        for path in invalid {
            assert!(validate_relative_path(path).is_err(), "{path}");
        }
    }

    #[test]
    fn accepts_relative_markdown_and_assets() {
        for path in ["book.md", "book/01.md", "book/assets/cover.png", ".assets/a.webp"] {
            assert!(validate_relative_path(path).is_ok(), "{path}");
        }
    }

    #[test]
    fn detects_case_insensitive_collisions() {
        let mut seen = HashMap::new();
        register_path(&mut seen, "Chapter/01.md", PathNodeKind::File).unwrap();
        let error = register_path(&mut seen, "chapter/02.md", PathNodeKind::File).unwrap_err();
        assert!(matches!(error, ReaderError::CaseCollision { .. }));
    }

    #[test]
    fn detects_file_directory_collisions() {
        let mut seen = HashMap::new();
        register_path(&mut seen, "assets", PathNodeKind::File).unwrap();
        let error = register_path(&mut seen, "ASSETS/cover.png", PathNodeKind::File).unwrap_err();
        assert!(matches!(error, ReaderError::CaseCollision { .. }));
    }
}
