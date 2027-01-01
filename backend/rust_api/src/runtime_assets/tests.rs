use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

use sha2::{Digest, Sha256};
use tokio::io::{AsyncReadExt, AsyncWriteExt};

use super::manifest::{AssetSpec, FileSpec, PackageSpec, Registry, VerifyMode, MANIFEST};
use super::{ensure_specs_with_client, status_of, store};

fn temp_root(name: &str) -> PathBuf {
    let root = std::env::temp_dir().join(format!(
        "runtime-assets-{name}-{}-{:016x}",
        std::process::id(),
        fastrand::u64(..)
    ));
    std::fs::create_dir_all(&root).expect("create temp root");
    root
}

fn sha256(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect()
}

fn npm_tarball(entries: &[(&str, u8, &[u8])]) -> Vec<u8> {
    let mut tar = Vec::new();
    for (name, kind, body) in entries {
        let mut header = [0_u8; 512];
        assert!(name.len() < 100);
        header[..name.len()].copy_from_slice(name.as_bytes());
        header[100..108].copy_from_slice(b"0000644\0");
        header[124..136].copy_from_slice(format!("{:011o}\0", body.len()).as_bytes());
        header[156] = *kind;
        header[257..263].copy_from_slice(b"ustar\0");
        header[263..265].copy_from_slice(b"00");
        header[148..156].copy_from_slice(b"        ");
        let checksum = header.iter().map(|byte| *byte as u32).sum::<u32>();
        header[148..156].copy_from_slice(format!("{checksum:06o}\0 ").as_bytes());
        tar.extend_from_slice(&header);
        tar.extend_from_slice(body);
        tar.resize(tar.len().div_ceil(512) * 512, 0);
    }
    tar.extend_from_slice(&[0_u8; 1024]);
    let mut gzip = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::fast());
    gzip.write_all(&tar).expect("write tar into gzip");
    gzip.finish().expect("finish gzip")
}

/// Append one raw tar entry so tests can control the exact 100-byte USTAR name
/// field (npm_tarball rejects names that do not fit).
fn append_tar_entry(tar: &mut Vec<u8>, name: &[u8], kind: u8, body: &[u8]) {
    assert!(name.len() <= 100);
    let mut header = [0_u8; 512];
    header[..name.len()].copy_from_slice(name);
    header[100..108].copy_from_slice(b"0000644\0");
    header[124..136].copy_from_slice(format!("{:011o}\0", body.len()).as_bytes());
    header[156] = kind;
    header[257..263].copy_from_slice(b"ustar\0");
    header[263..265].copy_from_slice(b"00");
    header[148..156].copy_from_slice(b"        ");
    let checksum = header.iter().map(|byte| *byte as u32).sum::<u32>();
    header[148..156].copy_from_slice(format!("{checksum:06o}\0 ").as_bytes());
    tar.extend_from_slice(&header);
    tar.extend_from_slice(body);
    tar.resize(tar.len().div_ceil(512) * 512, 0);
}

fn finish_tarball(mut tar: Vec<u8>) -> Vec<u8> {
    tar.extend_from_slice(&[0_u8; 1024]);
    let mut gzip = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::fast());
    gzip.write_all(&tar).expect("write tar into gzip");
    gzip.finish().expect("finish gzip")
}

fn pax_record(key: &str, value: &str) -> String {
    let payload = format!(" {key}={value}\n");
    let mut length = payload.len() + 1;
    loop {
        let record = format!("{length}{payload}");
        if record.len() == length {
            return record;
        }
        length = record.len();
    }
}

fn pax_payload(records: &[(&str, &str)]) -> Vec<u8> {
    records
        .iter()
        .map(|(key, value)| pax_record(key, value))
        .collect::<String>()
        .into_bytes()
}

fn archive_tree_spec(tarball: &[u8], required: &[&str]) -> AssetSpec {
    AssetSpec {
        id: "scan_ocr",
        title: "scan_ocr".into(),
        version: "1.0.0".into(),
        dir_name: "1.0.0".into(),
        package: PackageSpec {
            optional: true,
            verify_mode: VerifyMode::ArchiveTree,
            archive_sha256: sha256(tarball),
            archive_size: tarball.len() as u64,
            max_unpacked_bytes: 1024 * 1024,
            required_entries: required.iter().map(|entry| entry.to_string()).collect(),
            ..PackageSpec::default()
        },
        bin: None,
    }
}

fn spec(id: &'static str, file_path: &str, body: &[u8]) -> AssetSpec {
    AssetSpec {
        id,
        title: id.to_string(),
        version: "1.0.0".into(),
        dir_name: "1.0.0".into(),
        package: PackageSpec {
            title: String::new(),
            version: String::new(),
            package: format!("@retainpdf/test-{id}"),
            package_version: "1.0.0".into(),
            files: vec![FileSpec {
                path: file_path.to_string(),
                sha256: sha256(body),
                size: body.len() as u64,
                executable: false,
            }],
            ..PackageSpec::default()
        },
        bin: None,
    }
}

fn registry(url: &str) -> Registry {
    Registry {
        name: url.to_string(),
        url: url.to_string(),
        preferred_time_zones: Vec::new(),
    }
}

fn states(data_root: &Path, specs: &[AssetSpec]) -> Vec<String> {
    status_of(data_root, None, specs)
        .into_iter()
        .map(|view| view.state)
        .collect()
}

struct TempRoot(PathBuf);

impl TempRoot {
    fn new(name: &str) -> Self {
        Self(temp_root(name))
    }

    fn path(&self) -> &Path {
        &self.0
    }
}

impl Drop for TempRoot {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

async fn serve_one(
    path: String,
    body: Vec<u8>,
) -> (String, Arc<AtomicUsize>, tokio::task::JoinHandle<()>) {
    serve_one_with_transfer(path, body, false).await
}

async fn serve_one_with_transfer(
    path: String,
    body: Vec<u8>,
    chunked: bool,
) -> (String, Arc<AtomicUsize>, tokio::task::JoinHandle<()>) {
    let listener = tokio::net::TcpListener::bind("127.0.0.1:0")
        .await
        .expect("bind loopback listener");
    let address = format!(
        "http://{}",
        listener.local_addr().expect("listener address")
    );
    let hits = Arc::new(AtomicUsize::new(0));
    let counter = hits.clone();
    let task = tokio::spawn(async move {
        let Ok((mut socket, _)) = listener.accept().await else {
            return;
        };
        let mut request = Vec::new();
        let mut buffer = [0_u8; 1024];
        loop {
            let read = socket.read(&mut buffer).await.unwrap_or(0);
            if read == 0 {
                break;
            }
            request.extend_from_slice(&buffer[..read]);
            if request.windows(4).any(|window| window == b"\r\n\r\n") {
                break;
            }
        }
        let first_line = String::from_utf8_lossy(&request)
            .lines()
            .next()
            .unwrap_or_default()
            .to_string();
        counter.fetch_add(1, Ordering::SeqCst);
        let response = if first_line.contains(&format!(" {path} ")) {
            if chunked {
                let mut response = format!(
                    "HTTP/1.1 200 OK\r\ntransfer-encoding: chunked\r\nconnection: close\r\n\r\n{:x}\r\n",
                    body.len(),
                ).into_bytes();
                response.extend_from_slice(&body);
                response.extend_from_slice(b"\r\n0\r\n\r\n");
                response
            } else {
                let mut head = format!(
                    "HTTP/1.1 200 OK\r\ncontent-length: {}\r\nconnection: close\r\n\r\n",
                    body.len()
                )
                .into_bytes();
                head.extend_from_slice(&body);
                head
            }
        } else {
            b"HTTP/1.1 404 Not Found\r\ncontent-length: 0\r\nconnection: close\r\n\r\n".to_vec()
        };
        let _ = socket.write_all(&response).await;
    });
    (address, hits, task)
}

#[test]
fn manifest_parses_fonts_typst_rpr_fit_and_platform_scan_ocr_assets() {
    let fonts = super::manifest::assets_for_platform(&MANIFEST, "win32-x64");
    let linux = super::manifest::assets_for_platform(&MANIFEST, "linux-x64");
    let unsupported = super::manifest::assets_for_platform(&MANIFEST, "darwin-arm64");

    assert_eq!(
        fonts.iter().map(|asset| asset.id).collect::<Vec<_>>(),
        ["fonts", "typst", "rpr_fit", "scan_ocr"]
    );
    assert_eq!(linux[1].bin.as_deref(), Some("typst"));
    assert_eq!(fonts[1].bin.as_deref(), Some("typst.exe"));
    assert_eq!(unsupported.len(), 2);
    assert!(!fonts[0].package.optional);
    assert!(!fonts[1].package.optional);
    assert_eq!(fonts[0].package.verify_mode, VerifyMode::Files);
    assert_eq!(fonts[1].package.verify_mode, VerifyMode::Files);
    let rpr = &fonts[2];
    assert!(rpr.package.optional);
    assert_eq!(rpr.package.verify_mode, VerifyMode::ArchiveTree);
    assert_eq!(rpr.total_bytes(), 7176553);
    assert_eq!(rpr.version, "0.1.0-aba7be899676");
    assert_eq!(rpr.package.max_unpacked_bytes, 47185920);
    assert_eq!(rpr.package.required_entries.len(), 9);
    rpr.validate_archive_tree().unwrap();
    let scan_ocr = &fonts[3];
    let linux_scan_ocr = &linux[3];
    assert_eq!(scan_ocr.version, "3.10.0-cp311");
    assert_eq!(scan_ocr.dir_name, "3.10.0-cp311-win32-x64");
    assert_eq!(linux_scan_ocr.dir_name, "3.10.0-cp311-linux-x64");
    assert!(scan_ocr.package.optional);
    assert_eq!(scan_ocr.package.verify_mode, VerifyMode::ArchiveTree);
    assert_eq!(
        scan_ocr.package.url_env.as_deref(),
        Some("RETAIN_PDF_SCAN_OCR_ARCHIVE_URL")
    );
    assert_eq!(scan_ocr.package.max_unpacked_bytes, 335544320);
    assert_eq!(scan_ocr.package.required_entries.len(), 5);
    assert_eq!(scan_ocr.package.urls.len(), 1);
    assert_eq!(
        scan_ocr.package.archive_sha256,
        "4e07ecff3d7d122503255d90bfd8ca8914d39e9a4bff07e8b622de128f4b5c9e"
    );
    assert_eq!(scan_ocr.package.archive_size, 112698396);
    assert!(scan_ocr.validate_archive_tree().is_ok());
    assert!(linux_scan_ocr.package.urls.is_empty());
    assert_eq!(linux_scan_ocr.package.archive_sha256, "");
    assert_eq!(linux_scan_ocr.package.archive_size, 0);
    assert!(linux_scan_ocr.validate_archive_tree().is_err());
    assert_eq!(fonts[0].version, "2.003R");
    assert_eq!(
        fonts[0].package.files[0].sha256,
        "78aa7a328fd974df2d688c8a9fd74a33d8334dfa84ab24d9d11efb2ffc464117"
    );
    assert_eq!(
        fonts[0].package.files[1].sha256,
        "706b8c0de2deff6cbc0c87e2cdedfd33a78b7ffd76cebb4549012f197ba611fe"
    );
    assert_eq!(
        super::download::tarball_url(
            "https://registry.npmmirror.com/",
            "@retainpdf/font-source-han-serif-sc",
            "2.3.0"
        ),
        "https://registry.npmmirror.com/@retainpdf/font-source-han-serif-sc/-/font-source-han-serif-sc-2.3.0.tgz"
    );
}

fn manifest_spec(id: &str, platform: &str) -> AssetSpec {
    super::manifest::assets_for_platform(&MANIFEST, platform)
        .into_iter()
        .find(|spec| spec.id == id)
        .expect("asset present in the bundled manifest")
}

fn scan_ocr_tarball(include_onnxruntime: bool) -> Vec<u8> {
    let mut entries: Vec<(&str, u8, &[u8])> = vec![
        (
            "BUNDLE_META.json",
            b'0',
            br#"{"schema":"scan_ocr.bundle.v1","platform":"win32-x64","python_abi":"cp311"}"#,
        ),
        ("site-packages/rapidocr/__init__.py", b'0', b""),
        (
            "site-packages/rapidocr/models/PP-OCRv6_det_small.onnx",
            b'0',
            b"det-model",
        ),
        (
            "site-packages/rapidocr/models/PP-OCRv6_rec_small.onnx",
            b'0',
            b"rec-model",
        ),
    ];
    if include_onnxruntime {
        entries.push(("site-packages/onnxruntime/__init__.py", b'0', b""));
    }
    npm_tarball(&entries)
}

#[test]
fn scan_ocr_is_platform_specific_and_requires_configured_release_metadata() {
    let win_all = super::manifest::assets_for_platform(&MANIFEST, "win32-x64");
    let win_scan_ocr = win_all
        .iter()
        .find(|spec| spec.id == "scan_ocr")
        .expect("scan_ocr on win32-x64")
        .clone();
    let all = super::manifest::assets_for_platform(&MANIFEST, "linux-x64");
    let scan_ocr = all
        .iter()
        .find(|spec| spec.id == "scan_ocr")
        .expect("scan_ocr on linux-x64")
        .clone();
    let optional = super::DownloadPolicy::from_values(None, Some("on_demand"), false);

    assert!(super::download_allowed(&win_scan_ocr, optional));
    assert!(!super::download_allowed(&scan_ocr, optional));
    assert!(super::download_allowed(
        all.iter().find(|spec| spec.id == "rpr_fit").unwrap(),
        optional
    ));
    let selected = super::select_download_specs(all.clone(), None, optional).unwrap();
    assert_eq!(
        selected.iter().map(|spec| spec.id).collect::<Vec<_>>(),
        ["rpr_fit"]
    );
    let error = super::select_download_specs(all, Some(&["scan_ocr".into()]), optional)
        .unwrap_err()
        .to_string();
    assert!(error.contains("scan_ocr"));
    assert!(error.contains("verification metadata"));

    let bytes = scan_ocr_tarball(true);
    let mut configured = scan_ocr;
    configured.package.urls = vec!["https://example.invalid/scan-ocr.tgz".into()];
    configured.package.archive_sha256 = sha256(&bytes);
    configured.package.archive_size = bytes.len() as u64;
    assert!(configured.validate_archive_tree().is_ok());
    assert!(super::download_allowed(&configured, optional));
    let selected =
        super::select_download_specs(vec![configured], Some(&["scan_ocr".into()]), optional)
            .unwrap();
    assert_eq!(
        selected.iter().map(|spec| spec.id).collect::<Vec<_>>(),
        ["scan_ocr"]
    );
}

#[test]
fn configured_scan_ocr_accepts_an_environment_archive_source() {
    const ENV_NAME: &str = "RETAIN_PDF_TEST_SCAN_OCR_ARCHIVE_URL";
    let bytes = scan_ocr_tarball(true);
    let mut asset = manifest_spec("scan_ocr", "win32-x64");
    asset.package.urls.clear();
    asset.package.archive_sha256 = sha256(&bytes);
    asset.package.archive_size = bytes.len() as u64;
    asset.package.url_env = Some(ENV_NAME.to_string());
    let optional = super::DownloadPolicy::from_values(None, Some("on_demand"), false);

    std::env::remove_var(ENV_NAME);
    assert!(!super::download_allowed(&asset, optional));
    std::env::set_var(ENV_NAME, "http://127.0.0.1:9/scan-ocr.tgz");
    assert!(super::download_allowed(&asset, optional));
    std::env::remove_var(ENV_NAME);
}

#[tokio::test]
async fn configured_scan_ocr_archive_downloads_verifies_and_records_current() {
    let temp = TempRoot::new("scan-ocr-download");
    let bytes = scan_ocr_tarball(true);
    let (base, hits, server) = serve_one("/scan-ocr.tgz".into(), bytes.clone()).await;
    let mut asset = manifest_spec("scan_ocr", "win32-x64");
    asset.package.urls = vec![format!("{base}/scan-ocr.tgz")];
    asset.package.archive_sha256 = sha256(&bytes);
    asset.package.archive_size = bytes.len() as u64;
    let client = reqwest::Client::builder()
        .no_proxy()
        .build()
        .expect("build proxy-free loopback client");

    let installed = super::download::install(temp.path(), &asset, &client, &[])
        .await
        .expect("install scan_ocr archive");
    server.await.unwrap();

    assert_eq!(hits.load(Ordering::SeqCst), 1);
    assert_eq!(
        installed,
        store::root(temp.path()).join("scan_ocr/3.10.0-cp311-win32-x64")
    );
    assert!(installed.join("BUNDLE_META.json").is_file());
    assert_eq!(
        std::fs::read_to_string(installed.join(".verified-sha256")).unwrap(),
        asset.package.archive_sha256
    );
    assert_eq!(
        store::installed_dir(temp.path(), &asset),
        Some(installed.clone())
    );
    let current = store::read_current(temp.path());
    assert_eq!(current["scan_ocr"].version, "3.10.0-cp311");
    assert_eq!(current["scan_ocr"].dir, "scan_ocr/3.10.0-cp311-win32-x64");
    let status = status_of(temp.path(), None, std::slice::from_ref(&asset));
    assert_eq!(status[0].state, "ready");
    assert_eq!(status[0].bytes_done, bytes.len() as u64);
    assert!(!store::root(temp.path()).join(".download.lock").exists());
}

#[tokio::test]
async fn scan_ocr_archive_rejects_wrong_hash_and_missing_required_entry() {
    for case in ["hash", "missing-entry"] {
        let temp = TempRoot::new(case);
        let bytes = scan_ocr_tarball(case != "missing-entry");
        let (base, hits, server) = serve_one("/scan-ocr.tgz".into(), bytes.clone()).await;
        let mut asset = manifest_spec("scan_ocr", "win32-x64");
        asset.package.urls = vec![format!("{base}/scan-ocr.tgz")];
        asset.package.archive_sha256 = if case == "hash" {
            "00".repeat(32)
        } else {
            sha256(&bytes)
        };
        asset.package.archive_size = bytes.len() as u64;
        let client = reqwest::Client::builder().no_proxy().build().unwrap();

        let error = super::download::install(temp.path(), &asset, &client, &[])
            .await
            .expect_err(case);
        let message = format!("{error:#}");
        assert!(
            message.contains("sha256") || message.contains("required entry"),
            "{message}"
        );
        server.await.unwrap();
        assert_eq!(hits.load(Ordering::SeqCst), 1);
        assert!(store::read_current(temp.path()).is_empty());
        assert!(store::installed_dir(temp.path(), &asset).is_none());
    }
}

#[test]
fn downloads_require_the_exact_opt_in_value() {
    assert!(!super::switch_is_enabled(None));
    assert!(!super::switch_is_enabled(Some("")));
    assert!(!super::switch_is_enabled(Some("true")));
    assert!(!super::switch_is_enabled(Some("DOWNLOAD")));
    assert!(super::switch_is_enabled(Some("download")));
    assert!(super::switch_is_enabled(Some(" download ")));
}

#[test]
fn unsafe_paths_and_links_are_rejected_before_extraction() {
    let temp = TempRoot::new("unsafe-tar");
    let asset = spec("fonts", "font.otf", b"expected");
    let unsafe_path = npm_tarball(&[("package/../../escape", b'0', b"bad")]);
    let error = super::download::unpack_and_verify(
        &write_tarball(temp.path(), "traversal.tgz", &unsafe_path),
        &temp.path().join("traversal-stage"),
        &asset,
    )
    .expect_err("path traversal must fail");
    assert!(error.to_string().contains("unsafe tar path"));
    assert!(!temp.path().join("escape").exists());

    for (index, name) in [
        "/package/absolute",
        "C:/package/drive",
        "package/C:/drive",
        "package/../../traversal",
    ]
    .iter()
    .enumerate()
    {
        let archive_bytes = npm_tarball(&[(name, b'0', b"bad")]);
        let error = super::download::unpack_and_verify(
            &write_tarball(temp.path(), &format!("unsafe-{index}.tgz"), &archive_bytes),
            &temp.path().join(format!("unsafe-stage-{index}")),
            &asset,
        )
        .expect_err("absolute, drive-letter, and traversal paths must fail");
        assert!(error.to_string().contains("unsafe tar path"));
    }

    for kind in [b'1', b'2'] {
        let link = npm_tarball(&[("package/link", kind, b"")]);
        let error = super::download::unpack_and_verify(
            &write_tarball(temp.path(), &format!("link-{kind}.tgz"), &link),
            &temp.path().join(format!("link-stage-{kind}")),
            &asset,
        )
        .expect_err("hard and symbolic links must fail");
        assert!(error.to_string().contains("links are not allowed"));
    }
}

#[test]
fn pax_long_path_replaces_ustar_name_truncated_at_a_dot() {
    let temp = TempRoot::new("pax-dot");
    let body = b"print('ok')\n";
    let long_path = "site-packages/onnxruntime/tools/ort_format_model/ort_flatbuffers_py/fbs/DeprecatedKernelCreateInfos.py";
    assert_eq!(long_path.len(), 102);
    let truncated = &long_path.as_bytes()[..100];
    assert!(truncated.ends_with(b"."));

    let mut tar = Vec::new();
    append_tar_entry(
        &mut tar,
        b"PaxHeaders/entry",
        b'x',
        &pax_payload(&[("path", long_path)]),
    );
    append_tar_entry(&mut tar, truncated, b'0', body);
    let bytes = finish_tarball(tar);
    let staging = temp.path().join("pax-dot");
    super::download::unpack_and_verify(
        &write_tarball(temp.path(), "pax-dot.tgz", &bytes),
        &staging,
        &archive_tree_spec(&bytes, &[long_path]),
    )
    .expect("PAX path must replace a USTAR name truncated at a dot");
    assert_eq!(std::fs::read(staging.join(long_path)).unwrap(), body);

    // A later PAX header without `path` must not clear the pending override.
    let mut tar = Vec::new();
    append_tar_entry(
        &mut tar,
        b"PaxHeaders/path",
        b'x',
        &pax_payload(&[("path", long_path)]),
    );
    append_tar_entry(
        &mut tar,
        b"PaxHeaders/mtime",
        b'x',
        &pax_payload(&[("mtime", "1700000000")]),
    );
    append_tar_entry(&mut tar, truncated, b'0', body);
    let bytes = finish_tarball(tar);
    let staging = temp.path().join("pax-dot-chained");
    super::download::unpack_and_verify(
        &write_tarball(temp.path(), "pax-dot-chained.tgz", &bytes),
        &staging,
        &archive_tree_spec(&bytes, &[long_path]),
    )
    .expect("a PAX header without path must keep the pending override");
    assert_eq!(std::fs::read(staging.join(long_path)).unwrap(), body);
}

#[test]
fn pax_and_gnu_long_paths_replace_other_truncated_ustar_names() {
    let temp = TempRoot::new("long-path-boundaries");
    let body = b"payload";

    // USTAR name truncated at `/`; regular files may not end with a slash.
    let slash_prefix = format!("site-packages/{}/", "a".repeat(85));
    assert_eq!(slash_prefix.len(), 100);
    let slash_path = format!("{slash_prefix}module.py");
    let mut tar = Vec::new();
    append_tar_entry(
        &mut tar,
        b"PaxHeaders/entry",
        b'x',
        &pax_payload(&[("path", slash_path.as_str())]),
    );
    append_tar_entry(&mut tar, slash_prefix.as_bytes(), b'0', body);
    let bytes = finish_tarball(tar);
    let staging = temp.path().join("pax-slash");
    super::download::unpack_and_verify(
        &write_tarball(temp.path(), "pax-slash.tgz", &bytes),
        &staging,
        &archive_tree_spec(&bytes, &[slash_path.as_str()]),
    )
    .expect("PAX path must replace a USTAR name truncated at a slash");
    assert_eq!(std::fs::read(staging.join(&slash_path)).unwrap(), body);

    // USTAR name truncated at a space.
    let space_prefix = format!("site-packages/{} ", "a".repeat(85));
    assert_eq!(space_prefix.len(), 100);
    let space_path = format!("{space_prefix}module.py");
    let mut tar = Vec::new();
    append_tar_entry(
        &mut tar,
        b"PaxHeaders/entry",
        b'x',
        &pax_payload(&[("path", space_path.as_str())]),
    );
    append_tar_entry(&mut tar, space_prefix.as_bytes(), b'0', body);
    let bytes = finish_tarball(tar);
    let staging = temp.path().join("pax-space");
    super::download::unpack_and_verify(
        &write_tarball(temp.path(), "pax-space.tgz", &bytes),
        &staging,
        &archive_tree_spec(&bytes, &[space_path.as_str()]),
    )
    .expect("PAX path must replace a USTAR name truncated at a space");
    assert_eq!(std::fs::read(staging.join(&space_path)).unwrap(), body);

    // GNU long name covers a USTAR name truncated at a dot.
    let long_path = "site-packages/onnxruntime/tools/ort_format_model/ort_flatbuffers_py/fbs/DeprecatedKernelCreateInfos.py";
    assert_eq!(long_path.len(), 102);
    let truncated = &long_path.as_bytes()[..100];
    assert!(truncated.ends_with(b"."));
    let mut long_name = long_path.as_bytes().to_vec();
    long_name.push(0);
    let mut tar = Vec::new();
    append_tar_entry(&mut tar, b"GNUHeaders/entry", b'L', &long_name);
    append_tar_entry(&mut tar, truncated, b'0', body);
    let bytes = finish_tarball(tar);
    let staging = temp.path().join("gnu-dot");
    super::download::unpack_and_verify(
        &write_tarball(temp.path(), "gnu-dot.tgz", &bytes),
        &staging,
        &archive_tree_spec(&bytes, &[long_path]),
    )
    .expect("GNU long name must replace a USTAR name truncated at a dot");
    assert_eq!(std::fs::read(staging.join(long_path)).unwrap(), body);
}

#[test]
fn pax_and_gnu_long_paths_still_reject_unsafe_effective_paths() {
    let temp = TempRoot::new("long-path-unsafe");
    let mut cases = Vec::new();

    for path in ["../escape", "/absolute", "site-packages/bad."] {
        let mut tar = Vec::new();
        append_tar_entry(
            &mut tar,
            b"PaxHeaders/entry",
            b'x',
            &pax_payload(&[("path", path)]),
        );
        append_tar_entry(&mut tar, b"safe.txt", b'0', b"bad");
        cases.push((format!("PAX path {path}"), finish_tarball(tar)));
    }

    for (key, value) in [("mtime", "1700000000"), ("size", "0")] {
        for header_name in ["../escape", "site-packages/bad."] {
            let mut tar = Vec::new();
            append_tar_entry(
                &mut tar,
                b"PaxHeaders/entry",
                b'x',
                &pax_payload(&[(key, value)]),
            );
            append_tar_entry(&mut tar, header_name.as_bytes(), b'0', b"bad");
            cases.push((
                format!("PAX {key} with USTAR name {header_name}"),
                finish_tarball(tar),
            ));
        }
    }

    let mut long_name = b"../escape".to_vec();
    long_name.push(0);
    let mut tar = Vec::new();
    append_tar_entry(&mut tar, b"GNUHeaders/entry", b'L', &long_name);
    append_tar_entry(&mut tar, b"safe.txt", b'0', b"bad");
    cases.push(("GNU long path ../escape".to_string(), finish_tarball(tar)));

    for (index, (label, bytes)) in cases.iter().enumerate() {
        let error = super::download::unpack_and_verify(
            &write_tarball(temp.path(), &format!("unsafe-long-{index}.tgz"), bytes),
            &temp.path().join(format!("unsafe-long-stage-{index}")),
            &archive_tree_spec(bytes, &["safe.txt"]),
        )
        .unwrap_err()
        .to_string();
        assert!(error.contains("unsafe tar path"), "{label}: {error}");
        assert!(!temp.path().join("escape").exists(), "{label}");
    }
}

#[test]
fn pax_and_gnu_metadata_headers_reject_links_global_overrides_and_windows_paths() {
    let temp = TempRoot::new("metadata-security");

    // PAX linkpath is rejected.
    let mut tar = Vec::new();
    append_tar_entry(
        &mut tar,
        b"PaxHeaders/link",
        b'x',
        &pax_payload(&[("linkpath", "../outside")]),
    );
    append_tar_entry(&mut tar, b"safe.txt", b'0', b"bad");
    let bytes = finish_tarball(tar);
    let err = super::download::unpack_and_verify(
        &write_tarball(temp.path(), "pax-linkpath.tgz", &bytes),
        &temp.path().join("pax-linkpath-stage"),
        &archive_tree_spec(&bytes, &["safe.txt"]),
    )
    .unwrap_err()
    .to_string();
    assert!(err.contains("tar link paths are not allowed"), "{err}");

    // PAX global header (`b'g'`) rejects path/size overrides.
    for (key, value) in [("path", "site-packages/a.py"), ("size", "4")] {
        let mut tar = Vec::new();
        append_tar_entry(
            &mut tar,
            b"PaxHeaders/global",
            b'g',
            &pax_payload(&[(key, value)]),
        );
        append_tar_entry(&mut tar, b"safe.txt", b'0', b"good");
        let bytes = finish_tarball(tar);
        let err = super::download::unpack_and_verify(
            &write_tarball(temp.path(), &format!("pax-global-{key}.tgz"), &bytes),
            &temp.path().join(format!("pax-global-{key}-stage")),
            &archive_tree_spec(&bytes, &["safe.txt"]),
        )
        .unwrap_err()
        .to_string();
        assert!(
            err.contains("global tar path and size overrides are not supported"),
            "{key}: {err}"
        );
    }

    // Benign PAX global header (`b'g'` with mtime only) is permitted.
    let mut tar = Vec::new();
    append_tar_entry(
        &mut tar,
        b"PaxHeaders/global",
        b'g',
        &pax_payload(&[("mtime", "1700000000")]),
    );
    append_tar_entry(&mut tar, b"safe.txt", b'0', b"good");
    let bytes = finish_tarball(tar);
    let staging = temp.path().join("pax-global-benign-stage");
    super::download::unpack_and_verify(
        &write_tarball(temp.path(), "pax-global-benign.tgz", &bytes),
        &staging,
        &archive_tree_spec(&bytes, &["safe.txt"]),
    )
    .expect("benign global PAX header should be accepted");
    assert_eq!(std::fs::read(staging.join("safe.txt")).unwrap(), b"good");

    // GNU hard-link metadata (`b'K'`) is rejected.
    let mut tar = Vec::new();
    append_tar_entry(&mut tar, b"GNUHeaders/link", b'K', b"target.txt\0");
    append_tar_entry(&mut tar, b"safe.txt", b'0', b"bad");
    let bytes = finish_tarball(tar);
    let err = super::download::unpack_and_verify(
        &write_tarball(temp.path(), "gnu-k.tgz", &bytes),
        &temp.path().join("gnu-k-stage"),
        &archive_tree_spec(&bytes, &["safe.txt"]),
    )
    .unwrap_err()
    .to_string();
    assert!(
        err.contains("tar hard-link metadata is not allowed"),
        "{err}"
    );

    // GNU `b'L'` and PAX `b'x'` reject Windows drive letters, backslashes, and trailing spaces.
    for (idx, bad_path) in [
        "C:site-packages/a.py",
        "site-packages\\evil.py",
        "site-packages/trailing ",
    ]
    .iter()
    .enumerate()
    {
        let mut long_name = bad_path.as_bytes().to_vec();
        long_name.push(0);
        let mut tar = Vec::new();
        append_tar_entry(&mut tar, b"GNUHeaders/entry", b'L', &long_name);
        append_tar_entry(&mut tar, b"safe.txt", b'0', b"bad");
        let bytes = finish_tarball(tar);
        let err = super::download::unpack_and_verify(
            &write_tarball(temp.path(), &format!("gnu-win-{idx}.tgz"), &bytes),
            &temp.path().join(format!("gnu-win-{idx}-stage")),
            &archive_tree_spec(&bytes, &["safe.txt"]),
        )
        .unwrap_err()
        .to_string();
        assert!(err.contains("unsafe tar path"), "GNU {bad_path}: {err}");

        let mut tar = Vec::new();
        append_tar_entry(
            &mut tar,
            b"PaxHeaders/entry",
            b'x',
            &pax_payload(&[("path", bad_path)]),
        );
        append_tar_entry(&mut tar, b"safe.txt", b'0', b"bad");
        let bytes = finish_tarball(tar);
        let err = super::download::unpack_and_verify(
            &write_tarball(temp.path(), &format!("pax-win-{idx}.tgz"), &bytes),
            &temp.path().join(format!("pax-win-{idx}-stage")),
            &archive_tree_spec(&bytes, &["safe.txt"]),
        )
        .unwrap_err()
        .to_string();
        assert!(err.contains("unsafe tar path"), "PAX {bad_path}: {err}");
    }
}

#[test]
fn exact_size_and_sha256_mismatches_are_rejected() {
    let temp = TempRoot::new("mismatch");
    let content = b"valid bytes";
    let tarball = npm_tarball(&[("package/font.otf", b'0', content)]);
    let archive = write_tarball(temp.path(), "valid.tgz", &tarball);

    let mut wrong_size = spec("fonts", "font.otf", content);
    wrong_size.package.files[0].size += 1;
    assert!(super::download::unpack_and_verify(
        &archive,
        &temp.path().join("wrong-size"),
        &wrong_size
    )
    .expect_err("wrong size must fail")
    .to_string()
    .contains("does not match"));

    let mut wrong_digest = spec("fonts", "font.otf", content);
    wrong_digest.package.files[0].sha256 = "00".repeat(32);
    assert!(super::download::unpack_and_verify(
        &archive,
        &temp.path().join("wrong-digest"),
        &wrong_digest
    )
    .expect_err("wrong digest must fail")
    .to_string()
    .contains("does not match"));
}

#[test]
fn lock_progress_and_current_records_persist_and_cache_hashes_are_rechecked() {
    let temp = TempRoot::new("persistence");
    let asset = spec("tool", "tool.bin", b"good");
    let lock = store::try_lock_asset(temp.path(), "tool")
        .expect("lock attempt")
        .expect("lock acquired");
    assert!(store::lock_held_for_asset(temp.path(), "tool"));
    assert!(!store::lock_held_for_asset(temp.path(), "other_asset"));
    assert!(store::try_lock_asset(temp.path(), "tool")
        .expect("second lock attempt")
        .is_none());
    // Distinct asset_id can acquire its own lock concurrently.
    let other_lock = store::try_lock_asset(temp.path(), "other_asset")
        .expect("distinct asset lock attempt")
        .expect("distinct asset lock acquired");
    assert!(store::lock_held_for_asset(temp.path(), "other_asset"));
    assert!(lock.refresh_heartbeat());
    drop(other_lock);

    let progress = super::AssetProgress {
        state: "downloading".into(),
        bytes_done: 12,
        bytes_total: 34,
        source: "local-test".into(),
        error: String::new(),
        updated_at: "2026-12-09T00:00:00Z".into(),
    };
    store::write_progress(temp.path(), "tool", Some(progress.clone())).expect("write progress");
    assert_eq!(
        store::read_progress(temp.path()).get("tool"),
        Some(&progress)
    );

    let installed = store::root(temp.path()).join("tool/1.0.0");
    std::fs::create_dir_all(&installed).expect("create cache directory");
    std::fs::write(installed.join("tool.bin"), b"good").expect("write asset");
    store::record_current(
        temp.path(),
        "tool",
        store::CurrentEntry {
            version: asset.version.clone(),
            dir: "tool/1.0.0".into(),
            bin: None,
        },
    )
    .expect("write current record");
    let current: serde_json::Value = serde_json::from_slice(
        &std::fs::read(store::root(temp.path()).join("current.json")).expect("read current"),
    )
    .expect("parse current");
    assert_eq!(current["assets"]["tool"]["dir"], "tool/1.0.0");
    assert!(store::installed_dir(temp.path(), &asset).is_some());

    std::fs::write(installed.join("tool.bin"), b"evil").expect("tamper with same-size asset");
    assert!(store::installed_dir(temp.path(), &asset).is_none());
    drop(lock);
    assert!(!store::root(temp.path()).join(".download.lock").exists());
}

#[test]
fn lock_heartbeat_checks_write_and_sync_errors_and_preserves_token_without_truncation() {
    struct FailingWriter;
    impl std::io::Write for FailingWriter {
        fn write(&mut self, _buf: &[u8]) -> std::io::Result<usize> {
            Err(std::io::Error::new(
                std::io::ErrorKind::Other,
                "simulated disk full",
            ))
        }
        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }

    // 1. write_all error returns false.
    let mut bad_writer = FailingWriter;
    assert!(!store::write_heartbeat_payload(
        &mut bad_writer,
        "0123456789abcdef",
        |_| Ok(())
    ));

    // 2. sync_all error returns false.
    let mut buf = Vec::new();
    assert!(!store::write_heartbeat_payload(
        &mut buf,
        "0123456789abcdef",
        |_| Err(std::io::Error::new(
            std::io::ErrorKind::Other,
            "simulated fsync error"
        ))
    ));
    assert_eq!(buf, b"0123456789abcdef");

    // 3. Unwritable lock file returns false while keeping token intact (not truncated).
    let temp = TempRoot::new("heartbeat-readonly");
    let lock = store::try_lock_asset(temp.path(), "tool")
        .expect("lock attempt")
        .expect("lock acquired");
    let lock_path = store::asset_lock_path(temp.path(), "tool").unwrap();
    let original_token = std::fs::read_to_string(&lock_path).unwrap();
    assert_eq!(original_token.len(), 16);

    let mut perms = std::fs::metadata(&lock_path).unwrap().permissions();
    perms.set_readonly(true);
    std::fs::set_permissions(&lock_path, perms).unwrap();

    assert!(
        !lock.refresh_heartbeat(),
        "refresh_heartbeat must return false when lock file cannot be written"
    );
    assert_eq!(
        std::fs::read_to_string(&lock_path).unwrap(),
        original_token,
        "failed refresh must never truncate or empty the lock file"
    );

    let mut perms = std::fs::metadata(&lock_path).unwrap().permissions();
    perms.set_readonly(false);
    std::fs::set_permissions(&lock_path, perms).unwrap();
    assert!(lock.refresh_heartbeat());
    assert_eq!(std::fs::read_to_string(&lock_path).unwrap(), original_token);
    drop(lock);
}

#[tokio::test]
async fn bundled_backend_fonts_skip_download_without_creating_progress() {
    let temp = TempRoot::new("bundled");
    let project = temp.path().join("app");
    let bundled_fonts = project.join("backend/fonts");
    std::fs::create_dir_all(&bundled_fonts).expect("create bundled fonts directory");
    std::fs::write(
        bundled_fonts.join("SourceHanSerifSC-Regular.otf"),
        b"bundled font",
    )
    .expect("write bundled font");
    let asset = spec("fonts", "SourceHanSerifSC-Regular.otf", b"downloaded font");
    let specs = [asset];

    let status = status_of(temp.path(), Some(&project), &specs);
    assert_eq!(status[0].state, "bundled");
    let client = reqwest::Client::builder()
        .no_proxy()
        .build()
        .expect("build isolated HTTP client");
    assert!(ensure_specs_with_client(
        temp.path(),
        Some(&project),
        &specs,
        &[registry("http://127.0.0.1:9")],
        &client
    )
    .await
    .expect("bundled resource is already satisfied"));
    assert!(!store::root(temp.path()).join("progress.json").exists());
    assert!(!store::root(temp.path()).join(".download.lock").exists());
}

#[tokio::test]
async fn local_mock_download_verifies_installs_and_records_without_proxy_use() {
    let temp = TempRoot::new("mock-download");
    let bytes = b"local-only asset";
    let asset = spec("tool", "tool.bin", bytes);
    let tarball = npm_tarball(&[
        ("package/tool.bin", b'0', bytes),
        ("package/package.json", b'0', b"{}"),
    ]);
    let path = "/@retainpdf/test-tool/-/test-tool-1.0.0.tgz";
    let (base_url, hits, server) = serve_one(path.into(), tarball).await;
    let client = reqwest::Client::builder()
        .no_proxy()
        .build()
        .expect("build proxy-free loopback client");

    assert_eq!(
        states(temp.path(), std::slice::from_ref(&asset)),
        ["missing"]
    );
    assert!(ensure_specs_with_client(
        temp.path(),
        None,
        std::slice::from_ref(&asset),
        &[registry(&base_url)],
        &client
    )
    .await
    .expect("local download attempt"));
    tokio::time::timeout(Duration::from_secs(5), server)
        .await
        .expect("mock server completes")
        .expect("mock server task");

    assert_eq!(hits.load(Ordering::SeqCst), 1);
    assert_eq!(states(temp.path(), std::slice::from_ref(&asset)), ["ready"]);
    let installed = store::root(temp.path()).join("tool/1.0.0");
    assert_eq!(std::fs::read(installed.join("tool.bin")).unwrap(), bytes);
    assert!(!installed.join("package.json").exists());
    assert!(!store::root(temp.path()).join(".download.lock").exists());
    assert!(!store::read_progress(temp.path()).contains_key("tool"));
}

#[tokio::test]
async fn render_wait_is_a_noop_in_test_builds() {
    let temp = TempRoot::new("wait");
    let started = std::time::Instant::now();
    super::wait_for_runtime_assets(temp.path(), None, Duration::from_secs(30)).await;
    assert!(!super::downloads_enabled());
    assert!(started.elapsed() < Duration::from_millis(100));
    assert!(!store::root(temp.path()).exists());
}

fn write_tarball(root: &Path, name: &str, bytes: &[u8]) -> PathBuf {
    let path = root.join(name);
    std::fs::write(&path, bytes).expect("write tarball");
    path
}

fn tree_spec(tarball: &[u8]) -> AssetSpec {
    let mut asset = spec("rpr_fit", "unused", b"");
    asset.package = PackageSpec {
        optional: true,
        verify_mode: VerifyMode::ArchiveTree,
        archive_sha256: sha256(tarball),
        archive_size: tarball.len() as u64,
        max_unpacked_bytes: 4096,
        required_entries: vec![
            "engine/bin/rpr-fit.js".into(),
            "node_modules/fontkit/package.json".into(),
            "node_modules/mathjax-full/package.json".into(),
        ],
        ..PackageSpec::default()
    };
    asset
}

fn tree_tarball(prefix: &str) -> Vec<u8> {
    npm_tarball(&[
        (&format!("{prefix}engine/bin/rpr-fit.js"), b'0', b"engine"),
        (
            &format!("{prefix}node_modules/fontkit/package.json"),
            b'0',
            b"{}",
        ),
        (
            &format!("{prefix}node_modules/mathjax-full/package.json"),
            b'0',
            b"{}",
        ),
        (&format!("{prefix}engine/src/extra.js"), b'0', b"extra"),
    ])
}

#[test]
fn archive_tree_verifies_marker_required_files_and_strip_prefix() {
    let temp = TempRoot::new("tree-install");
    for prefix in ["", "package/"] {
        let tarball = tree_tarball(prefix);
        let mut asset = tree_spec(&tarball);
        asset.package.strip_prefix = prefix.into();
        let archive = write_tarball(temp.path(), "tree.tgz", &tarball);
        let stage = temp.path().join(format!("stage-{}", prefix.len()));
        super::download::unpack_and_verify(&archive, &stage, &asset).unwrap();
        assert_eq!(
            std::fs::read_to_string(stage.join(".verified-sha256")).unwrap(),
            asset.package.archive_sha256,
        );
        assert_eq!(
            std::fs::read(stage.join("engine/src/extra.js")).unwrap(),
            b"extra"
        );
        let target = store::root(temp.path()).join("rpr_fit/1.0.0");
        std::fs::create_dir_all(target.parent().unwrap()).unwrap();
        std::fs::rename(&stage, &target).unwrap();
        store::record_current(
            temp.path(),
            asset.id,
            store::CurrentEntry {
                version: asset.version.clone(),
                dir: "rpr_fit/1.0.0".into(),
                bin: None,
            },
        )
        .unwrap();
        assert_eq!(
            store::installed_dir(temp.path(), &asset),
            Some(target.clone())
        );
        std::fs::write(target.join(".verified-sha256"), "wrong").unwrap();
        assert!(store::installed_dir(temp.path(), &asset).is_none());
        std::fs::write(
            target.join(".verified-sha256"),
            &asset.package.archive_sha256,
        )
        .unwrap();
        std::fs::remove_file(target.join("node_modules/fontkit/package.json")).unwrap();
        assert!(store::installed_dir(temp.path(), &asset).is_none());
        std::fs::remove_dir_all(target).unwrap();
    }
}

#[test]
fn archive_tree_empty_directory_never_counts_as_installed() {
    let temp = TempRoot::new("tree-empty");
    let asset = tree_spec(&tree_tarball(""));
    let target = store::root(temp.path()).join("rpr_fit/1.0.0");
    std::fs::create_dir_all(&target).unwrap();
    store::record_current(
        temp.path(),
        asset.id,
        store::CurrentEntry {
            version: asset.version.clone(),
            dir: "rpr_fit/1.0.0".into(),
            bin: None,
        },
    )
    .unwrap();
    assert!(store::installed_dir(temp.path(), &asset).is_none());
    std::fs::write(
        target.join(".verified-sha256"),
        &asset.package.archive_sha256,
    )
    .unwrap();
    assert!(store::installed_dir(temp.path(), &asset).is_none());
}

#[test]
fn archive_tree_rejects_bad_digest_size_limit_and_missing_required_entry() {
    let temp = TempRoot::new("tree-invalid");
    let bytes = tree_tarball("");
    let archive = write_tarball(temp.path(), "tree.tgz", &bytes);
    for case in [
        "hash",
        "size",
        "limit",
        "missing",
        "empty-required",
        "unsafe-required",
        "prefix",
    ] {
        let mut asset = tree_spec(&bytes);
        match case {
            "hash" => asset.package.archive_sha256 = "00".repeat(32),
            "size" => asset.package.archive_size += 1,
            "limit" => asset.package.max_unpacked_bytes = 1,
            "missing" => asset.package.required_entries.push("absent".into()),
            "empty-required" => asset.package.required_entries.clear(),
            "unsafe-required" => asset.package.required_entries.push("../outside".into()),
            "prefix" => asset.package.strip_prefix = "../escape/".into(),
            _ => unreachable!(),
        }
        let staging = temp.path().join(case);
        assert!(
            super::download::unpack_and_verify(&archive, &staging, &asset).is_err(),
            "{case}"
        );
        assert!(!staging.join(".verified-sha256").exists(), "{case}");
    }
}

#[test]
fn archive_tree_rejects_traversal_links_and_duplicate_files() {
    let temp = TempRoot::new("tree-unsafe");
    for (index, (name, kind)) in [
        ("../escape", b'0'),
        ("../../escape", b'0'),
        ("./../escape", b'0'),
        ("engine/../../escape", b'0'),
        ("/absolute", b'0'),
        ("C:/absolute", b'0'),
        ("engine/file:stream", b'0'),
        ("engine/link", b'1'),
        ("engine/link", b'2'),
    ]
    .iter()
    .enumerate()
    {
        let bytes = npm_tarball(&[(name, *kind, b"bad")]);
        let asset = tree_spec(&bytes);
        let archive = write_tarball(temp.path(), "unsafe.tgz", &bytes);
        let error = super::download::unpack_and_verify(
            &archive,
            &temp.path().join(format!("stage-{index}")),
            &asset,
        )
        .unwrap_err()
        .to_string();
        assert!(
            error.contains("unsafe tar path") || error.contains("links are not allowed"),
            "{error}"
        );
        assert!(!temp.path().join("escape").exists());
    }
    let bytes = npm_tarball(&[("file", b'0', b"a"), ("file", b'0', b"b")]);
    assert!(super::download::unpack_and_verify(
        &write_tarball(temp.path(), "duplicate.tgz", &bytes),
        &temp.path().join("duplicate"),
        &tree_spec(&bytes),
    )
    .is_err());
}

#[test]
fn archive_tree_rejects_entries_outside_strip_prefix() {
    let temp = TempRoot::new("tree-prefix");
    let bytes = tree_tarball("other/");
    let mut asset = tree_spec(&bytes);
    asset.package.strip_prefix = "package/".into();
    assert!(super::download::unpack_and_verify(
        &write_tarball(temp.path(), "prefix.tgz", &bytes),
        &temp.path().join("stage"),
        &asset,
    )
    .unwrap_err()
    .to_string()
    .contains("outside strip_prefix"));
}

#[cfg(any(unix, windows))]
#[test]
fn installed_tree_rejects_required_file_and_marker_resolving_outside_cache() {
    let temp = TempRoot::new("tree-containment");
    let bytes = tree_tarball("");
    let mut asset = tree_spec(&bytes);
    let target = store::root(temp.path()).join("rpr_fit/1.0.0");
    std::fs::create_dir_all(&target).unwrap();
    let external = temp.path().join("external");
    std::fs::write(&external, &asset.package.archive_sha256).unwrap();
    store::record_current(
        temp.path(),
        asset.id,
        store::CurrentEntry {
            version: asset.version.clone(),
            dir: "rpr_fit/1.0.0".into(),
            bin: None,
        },
    )
    .unwrap();
    let linked = target.join("linked");
    #[cfg(unix)]
    std::os::unix::fs::symlink(&external, &linked).unwrap();
    #[cfg(windows)]
    std::os::windows::fs::symlink_file(&external, &linked).unwrap();
    asset.package.required_entries = vec!["linked".into()];
    std::fs::write(
        target.join(".verified-sha256"),
        &asset.package.archive_sha256,
    )
    .unwrap();
    assert!(store::installed_dir(temp.path(), &asset).is_none());
    std::fs::remove_file(target.join(".verified-sha256")).unwrap();
    std::fs::rename(&linked, target.join(".verified-sha256")).unwrap();
    asset.package.required_entries = vec!["local".into()];
    std::fs::write(target.join("local"), b"local").unwrap();
    assert!(store::installed_dir(temp.path(), &asset).is_none());
}

#[test]
fn bundled_rpr_checks_both_project_layouts_and_all_dependencies() {
    let temp = TempRoot::new("rpr-bundle");
    let asset = tree_spec(&tree_tarball(""));
    for relative in ["backend/rendering-engine", "rendering-engine"] {
        let project = temp.path().join(relative.replace('/', "-"));
        let bundle = project.join(relative);
        for required in &asset.package.required_entries {
            let file = bundle.join(required);
            std::fs::create_dir_all(file.parent().unwrap()).unwrap();
            std::fs::write(file, b"test").unwrap();
        }
        assert!(store::bundled_elsewhere(&asset, Some(&project)));
        for missing in &asset.package.required_entries {
            std::fs::remove_file(bundle.join(missing)).unwrap();
            assert!(
                !store::bundled_elsewhere(&asset, Some(&project)),
                "{missing}"
            );
            std::fs::write(bundle.join(missing), b"test").unwrap();
        }
    }
}

#[test]
fn bundled_rpr_accepts_explicit_engine_directory_only_when_complete() {
    let temp = TempRoot::new("rpr-env-bundle");
    let engine = temp.path().join("custom-engine");
    for relative in tree_spec(&tree_tarball("")).package.required_entries {
        let file = engine.join(relative);
        std::fs::create_dir_all(file.parent().unwrap()).unwrap();
        std::fs::write(file, b"test").unwrap();
    }
    assert!(store::bundled_rpr_in(engine.to_str(), None));
    std::fs::remove_file(engine.join("node_modules/mathjax-full/package.json")).unwrap();
    assert!(!store::bundled_rpr_in(engine.to_str(), None));
    assert!(!store::bundled_rpr_in(Some("  "), None));
}

#[test]
fn direct_url_mirrors_override_manifest_and_npm_sources() {
    use super::download::sources_with_override;
    let mut asset = tree_spec(&tree_tarball(""));
    asset.package.urls = vec!["https://example.invalid/release.tgz".into()];
    let registries = [registry("https://example.invalid/npm")];
    let mirrors = sources_with_override(
        &asset,
        &registries,
        Some(" http://127.0.0.1:1234/a.tgz, http://127.0.0.1:1234/b.tgz "),
    );
    assert_eq!(mirrors.len(), 2);
    assert_eq!(mirrors[0].1, "http://127.0.0.1:1234/a.tgz");
    assert_eq!(mirrors[1].1, "http://127.0.0.1:1234/b.tgz");
    assert_eq!(
        sources_with_override(&asset, &registries, Some(" , "))[0].1,
        asset.package.urls[0]
    );
    assert_eq!(
        super::download::download_sources(&asset, &registries)[0].1,
        asset.package.urls[0]
    );
    let core = spec("fonts", "font", b"font");
    assert!(sources_with_override(&core, &registries, None)[0]
        .1
        .ends_with("/@retainpdf/test-fonts/-/test-fonts-1.0.0.tgz"));
}

#[test]
fn optional_policy_and_selection_are_independent_and_test_builds_stay_offline() {
    use super::{select_download_specs, DownloadPolicy};
    let all = super::manifest::assets_for_this_machine();
    let optional = DownloadPolicy::from_values(None, Some(" on_demand "), false);
    let selected = select_download_specs(all.clone(), None, optional).unwrap();
    let expected_optional: Vec<&str> = if super::manifest::current_platform() == "win32-x64" {
        vec!["rpr_fit", "scan_ocr"]
    } else {
        vec!["rpr_fit"]
    };
    assert_eq!(
        selected.iter().map(|s| s.id).collect::<Vec<_>>(),
        expected_optional
    );
    assert!(select_download_specs(all.clone(), Some(&["fonts".into()]), optional).is_err());
    assert!(
        select_download_specs(all.clone(), Some(&["unknown".into()]), optional)
            .unwrap_err()
            .to_string()
            .starts_with("unknown runtime asset:")
    );
    assert!(select_download_specs(all.clone(), Some(&[]), optional)
        .unwrap()
        .is_empty());
    let core = DownloadPolicy::from_values(Some("download"), None, false);
    assert!(select_download_specs(all.clone(), None, core)
        .unwrap()
        .iter()
        .all(|s| !s.package.optional));
    assert!(super::core_specs()
        .iter()
        .all(|spec| !spec.package.optional));
    let offline = DownloadPolicy::from_values(Some("download"), Some("on_demand"), true);
    assert!(select_download_specs(all.clone(), None, offline)
        .unwrap()
        .is_empty());
    assert!(select_download_specs(all, Some(&["rpr_fit".into()]), offline).is_err());
    for raw in [None, Some("download"), Some("true"), Some("ON_DEMAND")] {
        assert!(!DownloadPolicy::from_values(None, raw, false).optional);
    }
    assert!(!DownloadPolicy::current().optional);
}

#[tokio::test]
async fn filtered_optional_mock_download_installs_tree_and_records_current() {
    let temp = TempRoot::new("tree-mock");
    let bytes = tree_tarball("");
    let mut asset = tree_spec(&bytes);
    let (base, hits, server) = serve_one("/engine.tgz".into(), bytes).await;
    asset.package.urls = vec![format!("{base}/engine.tgz")];
    let selected = super::select_download_specs(
        vec![spec("fonts", "font", b"font"), asset.clone()],
        Some(&["rpr_fit".into()]),
        super::DownloadPolicy::from_values(Some("download"), Some("on_demand"), false),
    )
    .unwrap();
    let client = reqwest::Client::builder().no_proxy().build().unwrap();
    assert!(
        ensure_specs_with_client(temp.path(), None, &selected, &[], &client)
            .await
            .unwrap()
    );
    server.await.unwrap();
    assert_eq!(hits.load(Ordering::SeqCst), 1);
    assert_eq!(states(temp.path(), &selected), ["ready"]);
    assert!(store::installed_dir(temp.path(), &asset).is_some());
    assert!(!store::read_current(temp.path()).contains_key("fonts"));
    assert_eq!(
        store::read_current(temp.path())["rpr_fit"].dir,
        "rpr_fit/1.0.0"
    );
}

#[tokio::test]
async fn tree_streaming_download_rejects_wrong_archive_hash_and_size_and_cleans_up() {
    for case in ["hash", "size", "stream-long", "stream-short"] {
        let temp = TempRoot::new(case);
        let bytes = tree_tarball("");
        let mut asset = tree_spec(&bytes);
        if case == "hash" {
            asset.package.archive_sha256 = "00".repeat(32);
        }
        if matches!(case, "size" | "stream-short") {
            asset.package.archive_size += 1;
        }
        if case == "stream-long" {
            asset.package.archive_size -= 1;
        }
        let (base, _, server) =
            serve_one_with_transfer("/engine.tgz".into(), bytes, case.starts_with("stream-")).await;
        asset.package.urls = vec![format!("{base}/engine.tgz")];
        let client = reqwest::Client::builder().no_proxy().build().unwrap();
        let error = super::download::install(temp.path(), &asset, &client, &[])
            .await
            .unwrap_err();
        let message = format!("{error:#}");
        assert!(
            message.contains("does not match")
                || message.contains("exceeds the allowed download size"),
            "{message}"
        );
        server.await.unwrap();
        assert!(store::read_current(temp.path()).is_empty());
        for entry in std::fs::read_dir(store::root(temp.path())).unwrap() {
            assert_eq!(entry.unwrap().file_name(), "progress.json");
        }
    }
}

#[tokio::test]
async fn repeated_trigger_returns_conflict_under_same_asset_lock_and_allows_other_assets() {
    let temp = TempRoot::new("duplicate-trigger");
    let asset = tree_spec(&tree_tarball(""));
    let other = spec("fonts", "font.otf", b"font-bytes");
    let lock = store::try_lock_asset(temp.path(), asset.id).unwrap().unwrap();
    super::download::report(
        temp.path(),
        asset.id,
        "downloading",
        10,
        asset.total_bytes(),
        "mock",
        "",
    );
    for _ in 0..2 {
        let err = super::trigger_specs_download(temp.path().to_path_buf(), None, vec![asset.clone()])
            .expect_err("same-asset concurrent trigger must return AlreadyDownloading conflict");
        assert!(matches!(err, super::DownloadRequestError::AlreadyDownloading(_)));
        let status = status_of(temp.path(), None, std::slice::from_ref(&asset));
        assert_eq!(status[0].state, "downloading");
        assert_eq!(status[0].bytes_done, 10);
    }
    // Another asset's lock is independent and does not conflict with `asset`.
    let other_lock = store::try_lock_asset(temp.path(), other.id)
        .expect("lock other")
        .expect("distinct asset lock must succeed");
    assert!(store::lock_held_for_asset(temp.path(), other.id));
    drop(other_lock);
    drop(lock);
}

#[test]
fn cleanup_orphaned_staging_removes_unlocked_temp_files_and_preserves_active_ones() {
    let temp = TempRoot::new("orphan-staging");
    let root = store::root(temp.path());
    std::fs::create_dir_all(&root).unwrap();

    let orphan_tgz = root.join(".scan_ocr-deadbeef00000001.tgz");
    let orphan_dir = root.join(".scan_ocr-deadbeef00000002.staging");
    std::fs::write(&orphan_tgz, b"partial-tgz").unwrap();
    std::fs::create_dir_all(&orphan_dir).unwrap();
    std::fs::write(orphan_dir.join("file.bin"), b"partial").unwrap();

    // Active locked asset's temp files must NOT be deleted.
    let active_lock = store::try_lock_asset(temp.path(), "rpr_fit")
        .unwrap()
        .unwrap();
    let active_tgz = root.join(".rpr_fit-1111222233334444.tgz");
    let active_dir = root.join(".rpr_fit-1111222233334445.staging");
    std::fs::write(&active_tgz, b"in-flight").unwrap();
    std::fs::create_dir_all(&active_dir).unwrap();

    let removed = super::cleanup_orphaned_runtime_asset_artifacts(temp.path());
    assert_eq!(removed, 2);
    assert!(!orphan_tgz.exists());
    assert!(!orphan_dir.exists());
    assert!(active_tgz.exists());
    assert!(active_dir.exists());

    drop(active_lock);
    let removed_after = super::cleanup_orphaned_runtime_asset_artifacts(temp.path());
    assert_eq!(removed_after, 2);
    assert!(!active_tgz.exists());
    assert!(!active_dir.exists());
}

#[tokio::test]
async fn public_optional_trigger_and_prefetch_remain_offline() {
    let temp = TempRoot::new("optional-offline");
    assert!(!super::ensure_runtime_assets(temp.path(), None)
        .await
        .unwrap());
    super::spawn_runtime_assets_prefetch(temp.path().to_path_buf(), None);
    super::trigger_runtime_assets_download(temp.path().to_path_buf(), None, None).unwrap();
    assert!(super::trigger_runtime_assets_download(
        temp.path().to_path_buf(),
        None,
        Some(&["rpr_fit".into()]),
    )
    .is_err());
    assert!(!store::root(temp.path()).exists());
    assert!(status_of(
        temp.path(),
        None,
        &super::manifest::assets_for_this_machine()
    )
    .iter()
    .all(|view| !view.downloadable));
}

#[tokio::test]
async fn test_installer_rejects_release_sources_before_connecting() {
    let temp = TempRoot::new("external-offline");
    let asset = super::manifest::assets_for_this_machine()
        .into_iter()
        .find(|spec| spec.id == "rpr_fit")
        .unwrap();
    let error = super::download::install(temp.path(), &asset, &reqwest::Client::new(), &[])
        .await
        .unwrap_err()
        .to_string();
    assert!(error.contains("disabled in tests"));
    assert!(!store::root(temp.path()).exists());
}

#[tokio::test]
async fn batch_install_locks_assets_sequentially_not_all_upfront() {
    let temp = TempRoot::new("sequential-locks");
    let bytes1 = npm_tarball(&[("package/one.bin", b'0', b"one")]);
    let bytes2 = npm_tarball(&[("package/two.bin", b'0', b"two")]);
    let asset1 = spec("asset1", "one.bin", b"one");
    let asset2 = spec("asset2", "two.bin", b"two");

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0")
        .await
        .expect("bind");
    let base = format!("http://{}", listener.local_addr().unwrap());
    let data_root_for_server = temp.path().to_path_buf();
    let saw_second_unlocked_during_first = Arc::new(std::sync::atomic::AtomicBool::new(false));
    let flag = saw_second_unlocked_during_first.clone();

    let server = tokio::spawn(async move {
        for expected in [bytes1, bytes2] {
            let (mut socket, _) = listener.accept().await.unwrap();
            let mut req = Vec::new();
            let mut buf = [0_u8; 1024];
            loop {
                let n = socket.read(&mut buf).await.unwrap_or(0);
                if n == 0 {
                    break;
                }
                req.extend_from_slice(&buf[..n]);
                if req.windows(4).any(|w| w == b"\r\n\r\n") {
                    break;
                }
            }
            let first_line = String::from_utf8_lossy(&req).lines().next().unwrap_or("").to_string();
            if first_line.contains("test-asset1") {
                // While asset1 is downloading, asset1 MUST be locked and asset2 MUST NOT be locked yet.
                assert!(store::lock_held_for_asset(&data_root_for_server, "asset1"));
                if !store::lock_held_for_asset(&data_root_for_server, "asset2") {
                    flag.store(true, Ordering::SeqCst);
                }
            }
            let mut resp = format!(
                "HTTP/1.1 200 OK\r\ncontent-length: {}\r\nconnection: close\r\n\r\n",
                expected.len()
            )
            .into_bytes();
            resp.extend_from_slice(&expected);
            let _ = socket.write_all(&resp).await;
        }
    });

    let client = reqwest::Client::builder().no_proxy().build().unwrap();
    let ok = ensure_specs_with_client(
        temp.path(),
        None,
        &[asset1.clone(), asset2.clone()],
        &[registry(&base)],
        &client,
    )
    .await
    .unwrap();
    server.await.unwrap();
    assert!(ok);
    assert!(
        saw_second_unlocked_during_first.load(Ordering::SeqCst),
        "second asset must NOT be locked before its own install starts"
    );
    assert!(store::installed_dir(temp.path(), &asset1).is_some());
    assert!(store::installed_dir(temp.path(), &asset2).is_some());
}

#[tokio::test]
async fn heartbeat_loss_aborts_publish_and_leaves_current_json_untouched() {
    let temp = TempRoot::new("heartbeat-loss");
    let bytes = npm_tarball(&[("package/file.bin", b'0', b"payload")]);
    let asset = spec("tool", "file.bin", b"payload");
    let lock = store::try_lock_asset(temp.path(), asset.id).unwrap().unwrap();

    // Simulate another process reclaiming the stale lock while this download is in flight.
    let lock_path = store::asset_lock_path(temp.path(), asset.id).unwrap();
    std::fs::write(&lock_path, b"reclaimed-by-other-process").unwrap();

    let (base, _hits, server) =
        serve_one("/@retainpdf/test-tool/-/test-tool-1.0.0.tgz".into(), bytes).await;
    let client = reqwest::Client::builder().no_proxy().build().unwrap();
    let err = super::download::install_with_lock(
        temp.path(),
        &asset,
        &client,
        &[registry(&base)],
        Some(&lock),
    )
    .await
    .expect_err("lost lock heartbeat must abort publish");
    server.await.unwrap();
    assert!(
        format!("{err:#}").contains("lock lost"),
        "unexpected error: {err:#}"
    );
    assert!(
        store::read_current(temp.path()).is_empty(),
        "current.json must not be updated when lock was lost"
    );
    assert_eq!(
        std::fs::read_to_string(&lock_path).unwrap(),
        "reclaimed-by-other-process",
        "dropping lost lock must not delete the reclaiming owner's lock"
    );
}

#[tokio::test]
async fn reinstall_uses_immutable_version_dir_and_atomic_pointer_switch() {
    let temp = TempRoot::new("immutable-switch");
    let bytes = npm_tarball(&[("package/file.bin", b'0', b"good-bytes")]);
    let asset = spec("tool", "file.bin", b"good-bytes");

    // Pre-populate an existing directory at tool/1.0.0 (e.g., previous working install).
    let existing_dir = store::root(temp.path()).join("tool/1.0.0");
    std::fs::create_dir_all(&existing_dir).unwrap();
    std::fs::write(existing_dir.join("file.bin"), b"old-working").unwrap();

    let (base, _hits, server) =
        serve_one("/@retainpdf/test-tool/-/test-tool-1.0.0.tgz".into(), bytes).await;
    let client = reqwest::Client::builder().no_proxy().build().unwrap();
    let installed_path = super::download::install(temp.path(), &asset, &client, &[registry(&base)])
        .await
        .expect("reinstall succeeds");
    server.await.unwrap();

    // Must have published into a fresh immutable versioned sibling rather than deleting tool/1.0.0 beforehand.
    assert_ne!(installed_path, existing_dir);
    let current = store::read_current(temp.path());
    assert!(current["tool"].dir.starts_with("tool/1.0.0-"));
    assert_eq!(
        store::installed_dir(temp.path(), &asset).as_deref(),
        Some(installed_path.as_path())
    );
}

#[tokio::test]
async fn partial_tarball_resumes_with_http_range_206_and_verifies_full_sha256() {
    let temp = TempRoot::new("range-resume");
    let bytes = npm_tarball(&[("package/file.bin", b'0', b"resumable-content-payload")]);
    let asset = spec("tool", "file.bin", b"resumable-content-payload");
    let split = bytes.len() / 2;
    assert!(split > 0 && split < bytes.len());

    // Pre-seed the deterministic partial tarball on disk with the first half.
    let root = store::root(temp.path());
    std::fs::create_dir_all(&root).unwrap();
    let partial_path = root.join(".tool-1.0.0.tgz");
    std::fs::write(&partial_path, &bytes[..split]).unwrap();

    let listener = tokio::net::TcpListener::bind("127.0.0.1:0")
        .await
        .expect("bind");
    let base = format!("http://{}", listener.local_addr().unwrap());
    let saw_range_header = Arc::new(std::sync::atomic::AtomicBool::new(false));
    let range_flag = saw_range_header.clone();
    let expected_header = format!("range: bytes={split}-");
    let full_bytes = bytes.clone();

    let server = tokio::spawn(async move {
        let (mut socket, _) = listener.accept().await.unwrap();
        let mut req = Vec::new();
        let mut buf = [0_u8; 2048];
        loop {
            let n = socket.read(&mut buf).await.unwrap_or(0);
            if n == 0 {
                break;
            }
            req.extend_from_slice(&buf[..n]);
            if req.windows(4).any(|w| w == b"\r\n\r\n") {
                break;
            }
        }
        let req_text = String::from_utf8_lossy(&req).to_ascii_lowercase();
        if req_text.contains(&expected_header) {
            range_flag.store(true, Ordering::SeqCst);
        }
        let tail = &full_bytes[split..];
        let mut resp = format!(
            "HTTP/1.1 206 Partial Content\r\ncontent-range: bytes {}-{}/{}\r\ncontent-length: {}\r\nconnection: close\r\n\r\n",
            split,
            full_bytes.len() - 1,
            full_bytes.len(),
            tail.len()
        )
        .into_bytes();
        resp.extend_from_slice(tail);
        let _ = socket.write_all(&resp).await;
    });

    let client = reqwest::Client::builder().no_proxy().build().unwrap();
    let installed = super::download::install(temp.path(), &asset, &client, &[registry(&base)])
        .await
        .expect("range resume install succeeds");
    server.await.unwrap();

    assert!(
        saw_range_header.load(Ordering::SeqCst),
        "downloader must send HTTP Range header when partial .tgz exists"
    );
    assert_eq!(
        std::fs::read(installed.join("file.bin")).unwrap(),
        b"resumable-content-payload"
    );
    assert!(!partial_path.exists(), "partial .tgz cleaned up after publish");
}
