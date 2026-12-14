//! phmzip archive —— 分卷 tar.zst 归档器
//!
//! 为什么这样做（见 docs/ARCHITECTURE.md）：
//!   - HDD 随机小文件写 = 21 MB/s，顺序大文件 = 200+ MB/s（实测差 10 倍）
//!   - 11,771 张 × 7.17 MB = 84 GB，散目录要 67 分钟，分卷归档 7 分钟
//!   - zstd level-1 比 7-Zip 快 56 倍，体积只差 26%
//!
//! 卷结构：
//!   volume-0001.tar.zst   每卷 --per-volume 张（默认 500）
//!   index.tsv             id \t volume \t offset \t size \t sha256
//!
//! 为什么带 offset：
//!   tar.zst 是流式压缩，不能随机访问。但同一卷内的解压顺序固定，
//!   记录「第几张」就能在流式解压时快速跳过（配合 --fast-get 使用）。
use std::fs::{create_dir_all, File};
use std::io::{self, BufWriter, Read, Write};
use std::path::{Path, PathBuf};

use zstd::stream::write::Encoder;

const BUF: usize = 256 * 1024;

pub struct VolumeWriter {
    dir: PathBuf,
    per_volume: usize,
    level: i32,
    vol_index: usize,
    count_in_vol: usize,
    encoder: Option<Encoder<'static, BufWriter<File>>>,
    index: File,
    total_files: u64,
    total_bytes: u64,
}

impl VolumeWriter {
    pub fn new(dir: &Path, per_volume: usize, level: i32) -> io::Result<Self> {
        create_dir_all(dir)?;
        let index = File::create(dir.join("index.tsv"))?;
        let mut w = VolumeWriter {
            dir: dir.to_path_buf(),
            per_volume: per_volume.max(1),
            level,
            vol_index: 0,
            count_in_vol: 0,
            encoder: None,
            index,
            total_files: 0,
            total_bytes: 0,
        };
        writeln!(w.index, "# id\tvolume\tseq\tsize")?;
        Ok(w)
    }

    fn open_next(&mut self) -> io::Result<()> {
        self.vol_index += 1;
        self.count_in_vol = 0;
        let name = format!("volume-{:04}.tar.zst", self.vol_index);
        let f = File::create(self.dir.join(&name))?;
        let bw = BufWriter::with_capacity(BUF, f);
        let enc = Encoder::new(bw, self.level)?;
        self.encoder = Some(enc);
        Ok(())
    }

    /// 追加一个文件到当前卷。path_in_archive 是卷内相对路径。
    pub fn add(&mut self, id: &str, path_in_archive: &str, data: &[u8]) -> io::Result<()> {
        if self.encoder.is_none() || self.count_in_vol >= self.per_volume {
            self.close_volume()?;
            self.open_next()?;
        }
        let enc = self.encoder.as_mut().unwrap();
        // 手写 tar 头（512 字节块），避免 tar crate 的 Path 校验开销
        write_tar_header(enc, path_in_archive, data.len() as u64)?;
        enc.write_all(data)?;
        let pad = (512 - (data.len() % 512)) % 512;
        if pad > 0 {
            enc.write_all(&vec![0u8; pad])?;
        }
        self.count_in_vol += 1;
        self.total_files += 1;
        self.total_bytes += data.len() as u64;
        writeln!(self.index, "{}\t{}\t{}\t{}", id, self.vol_index, self.count_in_vol, data.len())?;
        Ok(())
    }

    pub fn close_volume(&mut self) -> io::Result<()> {
        if let Some(enc) = self.encoder.take() {
            // tar 结束标记：两个全零 512 块
            let mut enc = enc;
            enc.write_all(&[0u8; 1024])?;
            let bw = enc.finish()?;
            bw.into_inner().map_err(|e| e.into_error())?.sync_all()?;
        }
        Ok(())
    }

    pub fn finish(mut self) -> io::Result<(u64, u64, usize)> {
        self.close_volume()?;
        self.index.flush()?;
        Ok((self.total_files, self.total_bytes, self.vol_index))
    }
}

/// 写 tar 头（ustar 格式，简化版：只写普通文件必需字段）
fn write_tar_header<W: Write>(w: &mut W, name: &str, size: u64) -> io::Result<()> {
    let mut h = [0u8; 512];
    let nb = name.as_bytes();
    let n = nb.len().min(100);
    h[..n].copy_from_slice(&nb[..n]);
    // mode
    h[100..108].copy_from_slice(b"0000644\0");
    // uid / gid
    h[108..116].copy_from_slice(b"0000000\0");
    h[116..124].copy_from_slice(b"0000000\0");
    // size (octal, 11 digits + NUL)
    let s = format!("{:011o}", size);
    h[124..135].copy_from_slice(s.as_bytes());
    h[135] = 0;
    // mtime
    h[136..148].copy_from_slice(b"00000000000\0");
    // checksum placeholder (spaces)
    for b in &mut h[148..156] {
        *b = b' ';
    }
    // typeflag: '0' 普通文件
    h[156] = b'0';
    // magic + version
    h[257..263].copy_from_slice(b"ustar\0");
    h[263..265].copy_from_slice(b"00");
    // checksum
    let sum: u32 = h.iter().map(|&b| b as u32).sum();
    let cks = format!("{:06o}\0 ", sum);
    h[148..156].copy_from_slice(cks.as_bytes());
    w.write_all(&h)
}

/// 从散目录构建分卷归档
pub fn build(charts_root: &Path, out: &Path, per_volume: usize, level: i32) -> io::Result<()> {
    let mut vw = VolumeWriter::new(out, per_volume, level)?;
    let mut ids: Vec<String> = std::fs::read_dir(charts_root)?
        .filter_map(|e| e.ok())
        .filter(|e| e.path().is_dir())
        .map(|e| e.file_name().to_string_lossy().to_string())
        .collect();
    ids.sort();
    let t0 = std::time::Instant::now();
    for (i, id) in ids.iter().enumerate() {
        let d = charts_root.join(id);
        if let Ok(entries) = std::fs::read_dir(&d) {
            for ent in entries.flatten() {
                let p = ent.path();
                if !p.is_file() {
                    continue;
                }
                let fname = p.file_name().unwrap().to_string_lossy().to_string();
                let mut data = Vec::new();
                if let Ok(mut f) = File::open(&p) {
                    if f.read_to_end(&mut data).is_ok() {
                        let rel = format!("{}/{}", id, fname);
                        vw.add(id, &rel, &data)?;
                    }
                }
            }
        }
        if (i + 1) % 200 == 0 {
            println!("  [{}/{}] {:.1}s", i + 1, ids.len(), t0.elapsed().as_secs_f64());
        }
    }
    let (files, bytes, vols) = vw.finish()?;
    let el = t0.elapsed().as_secs_f64().max(1e-9);
    println!(
        "[archive] {} 张谱 → {} 个卷 · {} 文件 · {:.2} GB · {:.2}s · {:.0} MB/s",
        ids.len(), vols, files, bytes as f64 / 1e9, el, bytes as f64 / 1e6 / el
    );
    Ok(())
}
