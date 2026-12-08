use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;

use sha2::{Digest, Sha256};
use tokio::io::{AsyncReadExt, AsyncWriteExt};

use super::manifest::{AssetSpec, FileSpec, PackageSpec, Registry, MANIFEST};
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
            let mut head = format!(
                "HTTP/1.1 200 OK\r\ncontent-length: {}\r\nconnection: close\r\n\r\n",
                body.len()
            )
            .into_bytes();
            head.extend_from_slice(&body);
            head
        } else {
            b"HTTP/1.1 404 Not Found\r\ncontent-length: 0\r\nconnection: close\r\n\r\n".to_vec()
        };
        let _ = socket.write_all(&response).await;
    });
    (address, hits, task)
}

#[test]
fn manifest_parses_with_only_windows_desktop_and_linux_server_typst_assets() {
    let fonts = super::manifest::assets_for_platform(&MANIFEST, "win32-x64");
    let linux = super::manifest::assets_for_platform(&MANIFEST, "linux-x64");
    let unsupported = super::manifest::assets_for_platform(&MANIFEST, "darwin-arm64");

    assert_eq!(
        fonts.iter().map(|asset| asset.id).collect::<Vec<_>>(),
        ["fonts", "typst"]
    );
    assert_eq!(linux[1].bin.as_deref(), Some("typst"));
    assert_eq!(fonts[1].bin.as_deref(), Some("typst.exe"));
    assert_eq!(unsupported.len(), 1);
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
    let lock = store::try_lock(temp.path())
        .expect("lock attempt")
        .expect("lock acquired");
    assert!(store::lock_held(temp.path()));
    assert!(store::try_lock(temp.path())
        .expect("second lock attempt")
        .is_none());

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
