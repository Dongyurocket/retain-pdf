//! The bundled manifest for opt-in, on-demand fonts and Typst downloads.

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
    typst: TypstSpec,
}

#[derive(Debug, Clone, Deserialize)]
pub(crate) struct PackageSpec {
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub version: String,
    pub package: String,
    pub package_version: String,
    pub files: Vec<FileSpec>,
}

#[derive(Debug, Clone, Deserialize)]
struct TypstSpec {
    title: String,
    version: String,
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
        self.package.files.iter().map(|file| file.size).sum()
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
            package: package.clone(),
            bin,
        });
    }
    assets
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

    let path = raw.trim_start_matches("./");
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
        let bytes = part.as_bytes();
        !(bytes.len() >= 2 && bytes[0].is_ascii_alphabetic() && bytes[1] == b':')
    })
}
