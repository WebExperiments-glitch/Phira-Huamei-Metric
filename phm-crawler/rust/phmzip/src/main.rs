//! phmzip —— 流式归档过滤 / 解压器
//!
//! 为什么需要它（实测依据，见 docs/ARCHITECTURE.md）：
//!   - 归档里 99.98% 是 chart.json（38.4 GB），而音频/曲绘完全不需要
//!   - Windows 资源管理器解压是单线程 + 先落临时文件
//!   - Python tarfile 逐块读 + 逐文件写，串行时只有 17 MB/s
//!
//! 本工具的做法：
//!   1. 流式解压，边读边判断要不要（--filter），不需要的直接丢弃，不落盘
//!   2. `--workers` 控制写线程；HDD 上并发反而更慢（磁头寻道），默认 1
//!   3. 大缓冲顺序写（256 KB），减少 syscall
//!
//! 用法：
//!   phmzip filter <archive.tar.gz> <outdir> --keep json,yml,pec
//!   phmzip extract <archive.tar.gz> <outdir>
//!   phmzip list <archive.tar.gz> --limit 20
//!   phmzip bench <archive.tar.gz>
use std::env;
use std::fs::{create_dir_all, File};
use std::io::{self, BufWriter, Write, Read};
use std::path::{Path, PathBuf};
use std::process::exit;
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::mpsc;
use std::sync::Arc;
use std::thread;
use std::time::Instant;

mod archive;

use flate2::read::GzDecoder;
use tar::Archive;

const BUF: usize = 256 * 1024;

fn usage() -> ! {
    eprintln!(
        "phmzip —— streaming archive filter/extractor

USAGE:
  phmzip filter  <archive> <outdir> [--keep json,yml,pec] [--workers N]
  phmzip extract <archive> <outdir> [--workers N]
  phmzip list    <archive> [--limit N]
  phmzip bench   <archive> [--limit N]
  phmzip pack    <chartsdir> <outdir> [--per-volume N] [--level N]

NOTES:
  filter  只写 --keep 指定扩展名的文件，其余流式丢弃（不落盘）
  workers 写线程数；机械硬盘建议 1（并发寻道会降速），SSD 可用 4-8"
    );
    exit(2)
}

fn ext_of(name: &str) -> String {
    Path::new(name)
        .extension()
        .and_then(|s| s.to_str())
        .unwrap_or("")
        .to_ascii_lowercase()
}

/// 把归档内的相对路径映射到输出路径，并拒绝绝对路径 / .. 穿越。
fn safe_join(out: &Path, name: &str) -> Option<PathBuf> {
    let clean = name.replace('\\', "/");
    let mut p = out.to_path_buf();
    for part in clean.split('/') {
        if part.is_empty() || part == "." {
            continue;
        }
        if part == ".." {
            return None;
        }
        p.push(part);
    }
    Some(p)
}

struct Job {
    path: PathBuf,
    data: Vec<u8>,
}

fn main() {
    let args: Vec<String> = env::args().collect();
    if args.len() < 2 {
        usage();
    }
    let cmd = args[1].as_str();

    // 解析通用参数
    let mut keep: Vec<String> = vec!["json".into(), "yml".into(), "yaml".into(), "pec".into()];
    let mut workers: usize = 1;
    let mut limit: usize = 0;
    let mut per_volume: usize = 500;
    let mut level: i32 = 1;
    let mut pos: Vec<String> = Vec::new();
    let mut i = 2;
    while i < args.len() {
        match args[i].as_str() {
            "--keep" => {
                i += 1;
                if i < args.len() {
                    keep = args[i].split(',').map(|s| s.trim().to_ascii_lowercase()).collect();
                }
            }
            "--workers" => {
                i += 1;
                workers = args.get(i).and_then(|s| s.parse().ok()).unwrap_or(1).max(1);
            }
            "--per-volume" => {
                i += 1;
                per_volume = args.get(i).and_then(|s| s.parse().ok()).unwrap_or(500).max(1);
            }
            "--level" => {
                i += 1;
                level = args.get(i).and_then(|s| s.parse().ok()).unwrap_or(1);
            }
            "--limit" => {
                i += 1;
                limit = args.get(i).and_then(|s| s.parse().ok()).unwrap_or(0);
            }
            other => pos.push(other.to_string()),
        }
        i += 1;
    }

    match cmd {
        "filter" | "extract" => {
            if pos.len() < 2 {
                usage();
            }
            let keep_filter: Option<Vec<String>> =
                if cmd == "filter" { Some(keep) } else { None };
            run_extract(&pos[0], &pos[1], keep_filter, workers, limit);
        }
        "list" => {
            if pos.is_empty() {
                usage();
            }
            run_list(&pos[0], limit);
        }
        "pack" => {
            if pos.len() < 2 {
                usage();
            }
            if let Err(e) = archive::build(
                std::path::Path::new(&pos[0]),
                std::path::Path::new(&pos[1]),
                per_volume,
                level,
            ) {
                eprintln!("[fatal] pack: {}", e);
                exit(1);
            }
        }
        "bench" => {
            if pos.is_empty() {
                usage();
            }
            run_bench(&pos[0], limit);
        }
        _ => usage(),
    }
}

fn open_reader(path: &str) -> io::Result<Box<dyn Read>> {
    let f = File::open(path)?;
    let lower = path.to_ascii_lowercase();
    let br = io::BufReader::with_capacity(BUF, f);
    if lower.ends_with(".gz") || lower.ends_with(".tgz") {
        Ok(Box::new(GzDecoder::new(br)))
    } else if lower.ends_with(".zst") || lower.ends_with(".tar.zst") {
        let d = zstd::stream::read::Decoder::new(br)?;
        Ok(Box::new(d))
    } else {
        Ok(Box::new(br))
    }
}

fn run_extract(src: &str, outdir: &str, keep: Option<Vec<String>>, workers: usize, limit: usize) {
    let out = PathBuf::from(outdir);
    if let Err(e) = create_dir_all(&out) {
        eprintln!("[fatal] cannot create {}: {}", out.display(), e);
        exit(1);
    }
    let reader = match open_reader(src) {
        Ok(r) => r,
        Err(e) => {
            eprintln!("[fatal] cannot open {}: {}", src, e);
            exit(1);
        }
    };
    let mut ar = Archive::new(reader);

    let n_files = Arc::new(AtomicU64::new(0));
    let n_bytes = Arc::new(AtomicU64::new(0));
    let n_skip = Arc::new(AtomicU64::new(0));
    let n_fail = Arc::new(AtomicU64::new(0));
    let inflight = Arc::new(AtomicUsize::new(0));

    // 写线程池：有界通道，避免内存爆掉
    let (tx, rx) = mpsc::sync_channel::<Job>(workers * 16);
    let rx = Arc::new(std::sync::Mutex::new(rx));
    let mut handles = Vec::new();
    for _ in 0..workers {
        let rx = Arc::clone(&rx);
        let n_files = Arc::clone(&n_files);
        let n_bytes = Arc::clone(&n_bytes);
        let n_fail = Arc::clone(&n_fail);
        let inflight = Arc::clone(&inflight);
        handles.push(thread::spawn(move || loop {
            let job = {
                let guard = rx.lock().unwrap();
                guard.recv()
            };
            let job = match job {
                Ok(j) => j,
                Err(_) => return, // 发送端关闭
            };
            if let Some(parent) = job.path.parent() {
                let _ = create_dir_all(parent);
            }
            match File::create(&job.path) {
                Ok(f) => {
                    let mut w = BufWriter::with_capacity(BUF, f);
                    if w.write_all(&job.data).is_ok() && w.flush().is_ok() {
                        n_files.fetch_add(1, Ordering::Relaxed);
                        n_bytes.fetch_add(job.data.len() as u64, Ordering::Relaxed);
                    } else {
                        n_fail.fetch_add(1, Ordering::Relaxed);
                    }
                }
                Err(_) => {
                    n_fail.fetch_add(1, Ordering::Relaxed);
                }
            }
            inflight.fetch_sub(1, Ordering::Relaxed);
        }));
    }

    let t0 = Instant::now();
    let mut seen = 0usize;
    let entries = match ar.entries() {
        Ok(e) => e,
        Err(e) => {
            eprintln!("[fatal] bad archive: {}", e);
            exit(1);
        }
    };

    for entry in entries {
        let mut entry = match entry {
            Ok(e) => e,
            Err(_) => {
                n_fail.fetch_add(1, Ordering::Relaxed);
                continue;
            }
        };
        if !entry.header().entry_type().is_file() {
            continue;
        }
        let name = match entry.path() {
            Ok(p) => p.to_string_lossy().to_string(),
            Err(_) => continue,
        };
        let ext = ext_of(&name);
        if let Some(ref k) = keep {
            if !k.iter().any(|x| x == &ext) {
                n_skip.fetch_add(1, Ordering::Relaxed);
                continue;
            }
        }
        let mut data = Vec::new();
        if entry.read_to_end(&mut data).is_err() {
            n_fail.fetch_add(1, Ordering::Relaxed);
            continue;
        }
        let path = match safe_join(&out, &name) {
            Some(p) => p,
            None => {
                n_skip.fetch_add(1, Ordering::Relaxed);
                continue;
            }
        };
        inflight.fetch_add(1, Ordering::Relaxed);
        if tx.send(Job { path, data }).is_err() {
            break;
        }
        seen += 1;
        if limit > 0 && seen >= limit {
            break;
        }
    }
    drop(tx);
    for h in handles {
        let _ = h.join();
    }

    let el = t0.elapsed().as_secs_f64().max(1e-9);
    let files = n_files.load(Ordering::Relaxed);
    let bytes = n_bytes.load(Ordering::Relaxed);
    let skip = n_skip.load(Ordering::Relaxed);
    let fail = n_fail.load(Ordering::Relaxed);
    println!(
        "[done] wrote={} skipped={} failed={}  {:.2} GB  {:.2}s  → {:.0} files/s  {:.0} MB/s",
        files,
        skip,
        fail,
        bytes as f64 / 1e9,
        el,
        files as f64 / el,
        bytes as f64 / 1e6 / el
    );
}

fn run_list(src: &str, limit: usize) {
    let reader = match open_reader(src) {
        Ok(r) => r,
        Err(e) => {
            eprintln!("[fatal] {}", e);
            exit(1);
        }
    };
    let mut ar = Archive::new(reader);
    let (mut n, mut b) = (0u64, 0u64);
    let mut shown = 0usize;
    if let Ok(entries) = ar.entries() {
        for entry in entries.flatten() {
            if !entry.header().entry_type().is_file() {
                continue;
            }
            n += 1;
            b += entry.header().size().unwrap_or(0);
            if limit == 0 || shown < limit {
                if let Ok(p) = entry.path() {
                    println!("{}", p.to_string_lossy());
                    shown += 1;
                }
            }
        }
    }
    println!("── total {} files, {:.2} GB", n, b as f64 / 1e9);
}

fn run_bench(src: &str, limit: usize) {
    // 纯读取吞吐：不解压到磁盘，衡量算法上限
    let reader = match open_reader(src) {
        Ok(r) => r,
        Err(e) => {
            eprintln!("[fatal] {}", e);
            exit(1);
        }
    };
    let mut ar = Archive::new(reader);
    let t0 = Instant::now();
    let (mut n, mut b) = (0u64, 0u64);
    let mut buf = vec![0u8; BUF];
    if let Ok(entries) = ar.entries() {
        for entry in entries.flatten() {
            if !entry.header().entry_type().is_file() {
                continue;
            }
            let mut e = entry;
            while let Ok(k) = e.read(&mut buf) {
                if k == 0 {
                    break;
                }
                b += k as u64;
            }
            n += 1;
            if limit > 0 && n as usize >= limit {
                break;
            }
        }
    }
    let el = t0.elapsed().as_secs_f64().max(1e-9);
    println!(
        "[bench] read {} files {:.2} GB  {:.2}s → {:.0} files/s  {:.0} MB/s",
        n,
        b as f64 / 1e9,
        el,
        n as f64 / el,
        b as f64 / 1e6 / el
    );
}
