//! The bundled manifest for core resources and optional rendering engines.

use once_cell::sync::Lazy;
use serde::Deserialize;
use std::collections::BTreeMap;

const MANIFEST_JSON: &str = include_str!("../../../config/runtime_assets.json");

#[derive(Debug, Clone, Deserialize)]
pub(crate) struct Manifest {
    pub registries: Vec<Registry>,
    assets: ManifestAssets,
}

#[derive(Debug, Clone, Deserialize)]
pub(crate) struct Registry {
    pub name: String,
    pub url: String,
    #[serde(default)]
    pub preferred_time_zones: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
struct ManifestAssets {
    fonts: PackageSpec,
    typst: PlatformAssetSpec,
    rpr_fit: PackageSpec,
    #[serde(default)]
    scan_ocr: Option<PlatformAssetSpec>,
}

#[derive(Debug, Clone, Copy, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub(crate) enum VerifyMode {
    #[default]
    Files,
    ArchiveTree,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub(crate) struct PackageSpec {
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub version: String,
    #[serde(default)]
    pub optional: bool,
    #[serde(default)]
    pub verify_mode: VerifyMode,
    #[serde(default)]
    pub urls: Vec<String>,
    /// Optional custom environment variable for a direct download mirror.
    #[serde(default)]
    pub url_env: Option<String>,
    #[serde(default)]
    pub archive_sha256: String,
    #[serde(default)]
    pub archive_size: u64,
    #[serde(default)]
    pub max_unpacked_bytes: u64,
    #[serde(default)]
    pub strip_prefix: String,
    #[serde(default)]
    pub required_entries: Vec<String>,
    #[serde(default)]
    pub package: String,
    #[serde(default)]
    pub package_version: String,
    #[serde(default)]
    pub files: Vec<FileSpec>,
}

#[derive(Debug, Clone, Default, Deserialize)]
struct PlatformAssetSpec {
    #[serde(default)]
    title: String,
    #[serde(default)]
    version: String,
    #[serde(default)]
    optional: bool,
    #[serde(default)]
    verify_mode: VerifyMode,
    /// Optional custom environment variable for a direct download mirror.
    #[serde(default)]
    url_env: Option<String>,
    #[serde(default)]
    platforms: BTreeMap<String, PackageSpec>,
}

#[derive(Debug, Clone, Deserialize)]
pub(crate) struct FileSpec {
    pub path: String,
    pub sha256: String,
    pub size: u64,
    #[serde(default)]
    pub executable: bool,
}

/// One asset for the current process platform.
#[derive(Debug, Clone)]
pub(crate) struct AssetSpec {
    /// Cache directory name, current.json key, and API identifier.
    pub id: &'static str,
    pub title: String,
    pub version: String,
    pub dir_name: String,
    pub package: PackageSpec,
    pub bin: Option<String>,
}

impl AssetSpec {
    pub fn total_bytes(&self) -> u64 {
        match self.package.verify_mode {
            VerifyMode::Files => self.package.files.iter().map(|file| file.size).sum(),
            VerifyMode::ArchiveTree => self.package.archive_size,
        }
    }

    pub fn validate_archive_tree(&self) -> anyhow::Result<()> {
        let package = &self.package;
        anyhow::ensure!(
            package.archive_sha256.len() == 64
                && package
                    .archive_sha256
                    .bytes()
                    .all(|byte| byte.is_ascii_hexdigit())
                && package.archive_size > 0
                && package.max_unpacked_bytes > 0
                && !package.required_entries.is_empty(),
            "archive_tree requires a SHA-256, archive size, unpacked limit and required entries"
        );
        anyhow::ensure!(
            package.strip_prefix.is_empty() || safe_relative_path(&package.strip_prefix, true),
            "unsafe archive strip_prefix"
        );
        for entry in &package.required_entries {
            anyhow::ensure!(
                safe_relative_path(entry, false),
                "unsafe required entry: {entry}"
            );
        }
        Ok(())
    }
}

pub(crate) static MANIFEST: Lazy<Manifest> = Lazy::new(|| {
    serde_json::from_str(MANIFEST_JSON).expect("backend/config/runtime_assets.json must be valid")
});

/// Platform keys intentionally include only Windows desktop and Linux server targets.
pub(crate) fn current_platform() -> &'static str {
    match (std::env::consts::OS, std::env::consts::ARCH) {
        ("linux", "x86_64") => "linux-x64",
        ("windows", "x86_64") => "win32-x64",
        _ => "unsupported",
    }
}

pub(crate) fn assets_for_this_machine() -> Vec<AssetSpec> {
    assets_for_platform(&MANIFEST, current_platform())
}

pub(crate) fn assets_for_platform(manifest: &Manifest, platform: &str) -> Vec<AssetSpec> {
    let fonts = &manifest.assets.fonts;
    let mut assets = vec![AssetSpec {
        id: "fonts",
        title: fonts.title.clone(),
        version: fonts.version.clone(),
        dir_name: fonts.version.clone(),
        package: fonts.clone(),
        bin: None,
    }];

    let typst = &manifest.assets.typst;
    if let Some(package) = typst.platforms.get(platform) {
        let bin = package
            .files
            .iter()
            .find(|file| file.executable)
            .map(|file| file.path.clone());
        assets.push(AssetSpec {
            id: "typst",
            title: typst.title.clone(),
            version: typst.version.clone(),
            dir_name: format!("{}-{platform}", typst.version),
            package: PackageSpec {
                optional: typst.optional,
                verify_mode: typst.verify_mode,
                url_env: package.url_env.clone().or_else(|| typst.url_env.clone()),
                ..package.clone()
            },
            bin,
        });
    }
    let rpr = &manifest.assets.rpr_fit;
    assets.push(AssetSpec {
        id: "rpr_fit",
        title: rpr.title.clone(),
        version: rpr.version.clone(),
        dir_name: rpr.version.clone(),
        package: rpr.clone(),
        bin: None,
    });
    if let Some(scan_ocr) = &manifest.assets.scan_ocr {
        if let Some(package) = scan_ocr.platforms.get(platform) {
            assets.push(AssetSpec {
                id: "scan_ocr",
                title: scan_ocr.title.clone(),
                version: scan_ocr.version.clone(),
                dir_name: format!("{}-{platform}", scan_ocr.version),
                package: PackageSpec {
                    optional: scan_ocr.optional,
                    verify_mode: scan_ocr.verify_mode,
                    url_env: package.url_env.clone().or_else(|| scan_ocr.url_env.clone()),
                    ..package.clone()
                },
                bin: None,
            });
        }
    }
    assets
}

pub(crate) fn without_dot_prefix(mut path: &str) -> &str {
    while let Some(rest) = path.strip_prefix("./") {
        path = rest;
    }
    path
}

/// Accept only portable, relative archive and manifest paths.
pub(crate) fn safe_relative_path(raw: &str, allow_trailing_slash: bool) -> bool {
    if raw.is_empty()
        || raw.starts_with('/')
        || raw.starts_with('\\')
        || raw.contains('\\')
        || raw.contains('\0')
    {
        return false;
    }

    let path = without_dot_prefix(raw);
    if path.is_empty() || path.starts_with('/') {
        return false;
    }
    let path = if allow_trailing_slash {
        path.trim_end_matches('/')
    } else {
        path
    };
    if path.is_empty() {
        return false;
    }

    path.split('/').all(|part| {
        if part.is_empty() || part == "." || part == ".." {
            return false;
        }
        !part.contains(':') && !part.ends_with(['.', ' '])
    })
}
