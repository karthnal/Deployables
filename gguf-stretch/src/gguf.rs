//! Minimal GGUF header reader: just enough to know how big each layer is.
//!
//! Nothing here loads weights. It reads the metadata and the tensor table,
//! then derives each tensor's size from the gap to the next tensor's offset,
//! so no per-quantization size table is needed.

use anyhow::{Context, Result, bail};
use std::collections::HashMap;
use std::fs::File;
use std::io::{BufReader, Read, Seek};
use std::path::{Path, PathBuf};

#[derive(Debug, Clone)]
enum Val {
    U(u64),
    F(f64),
    S(String),
    Arr,
}

#[derive(Debug, Clone)]
pub struct ModelInfo {
    pub arch: String,
    pub name: Option<String>,
    pub ctx_train: u64,
    pub n_embd: u64,
    pub n_head: u64,
    pub n_head_kv: u64,
    /// Weight bytes of each repeating block (`blk.N.*`), in layer order.
    pub layer_bytes: Vec<u64>,
    /// `output*` tensors: follow the last layer onto a GPU when everything is offloaded.
    pub output_bytes: u64,
    /// Everything else (token embeddings and so on): always in system RAM.
    pub other_bytes: u64,
    pub file_bytes: u64,
    pub shards: usize,
}

impl ModelInfo {
    pub fn blocks(&self) -> usize {
        self.layer_bytes.len()
    }

    /// KV cache bytes one layer needs at this context size (f16 keys + values).
    pub fn kv_bytes_per_layer(&self, ctx: u64) -> u64 {
        let kv_dim = if self.n_head > 0 {
            self.n_embd / self.n_head * self.n_head_kv
        } else {
            self.n_embd
        };
        ctx * kv_dim * 2 * 2
    }
}

fn rd_u32<R: Read>(r: &mut R) -> Result<u32> {
    let mut b = [0u8; 4];
    r.read_exact(&mut b)?;
    Ok(u32::from_le_bytes(b))
}

fn rd_u64<R: Read>(r: &mut R) -> Result<u64> {
    let mut b = [0u8; 8];
    r.read_exact(&mut b)?;
    Ok(u64::from_le_bytes(b))
}

fn rd_string<R: Read>(r: &mut R) -> Result<String> {
    let len = rd_u64(r)?;
    if len > 64 << 20 {
        bail!("string of {len} bytes in header, file looks corrupt");
    }
    let mut buf = vec![0u8; len as usize];
    r.read_exact(&mut buf)?;
    Ok(String::from_utf8_lossy(&buf).into_owned())
}

fn fixed_size(ty: u32) -> Option<u64> {
    match ty {
        0 | 1 | 7 => Some(1),
        2 | 3 => Some(2),
        4 | 5 | 6 => Some(4),
        10 | 11 | 12 => Some(8),
        _ => None,
    }
}

fn rd_value<R: Read + Seek>(r: &mut R, ty: u32) -> Result<Val> {
    Ok(match ty {
        0 | 7 => {
            let mut b = [0u8; 1];
            r.read_exact(&mut b)?;
            Val::U(b[0] as u64)
        }
        1 => {
            let mut b = [0u8; 1];
            r.read_exact(&mut b)?;
            Val::U((b[0] as i8).max(0) as u64)
        }
        2 => {
            let mut b = [0u8; 2];
            r.read_exact(&mut b)?;
            Val::U(u16::from_le_bytes(b) as u64)
        }
        3 => {
            let mut b = [0u8; 2];
            r.read_exact(&mut b)?;
            Val::U(i16::from_le_bytes(b).max(0) as u64)
        }
        4 => Val::U(rd_u32(r)? as u64),
        5 => Val::U((rd_u32(r)? as i32).max(0) as u64),
        6 => Val::F(f32::from_bits(rd_u32(r)?) as f64),
        8 => Val::S(rd_string(r)?),
        9 => {
            let elem = rd_u32(r)?;
            let count = rd_u64(r)?;
            if let Some(size) = fixed_size(elem) {
                r.seek_relative((count * size) as i64)?;
            } else if elem == 8 {
                // Tokenizer vocab: hundreds of thousands of strings we do not need.
                for _ in 0..count {
                    let len = rd_u64(r)?;
                    r.seek_relative(len as i64)?;
                }
            } else {
                for _ in 0..count {
                    rd_value(r, elem)?;
                }
            }
            Val::Arr
        }
        10 => Val::U(rd_u64(r)?),
        11 => Val::U((rd_u64(r)? as i64).max(0) as u64),
        12 => Val::F(f64::from_bits(rd_u64(r)?)),
        other => bail!("unknown GGUF value type {other}"),
    })
}

struct Header {
    meta: HashMap<String, Val>,
    /// (tensor name, bytes)
    tensors: Vec<(String, u64)>,
    file_bytes: u64,
}

fn read_header(path: &Path) -> Result<Header> {
    let file = File::open(path).with_context(|| format!("cannot open {}", path.display()))?;
    let file_bytes = file.metadata()?.len();
    let mut r = BufReader::with_capacity(1 << 20, file);

    let mut magic = [0u8; 4];
    r.read_exact(&mut magic)?;
    if &magic != b"GGUF" {
        bail!("{} is not a GGUF file", path.display());
    }
    let version = rd_u32(&mut r)?;
    if !(2..=3).contains(&version) {
        bail!("GGUF version {version} is not supported (need 2 or 3)");
    }
    let tensor_count = rd_u64(&mut r)?;
    let kv_count = rd_u64(&mut r)?;

    let mut meta = HashMap::new();
    for _ in 0..kv_count {
        let key = rd_string(&mut r)?;
        let ty = rd_u32(&mut r)?;
        let val = rd_value(&mut r, ty).with_context(|| format!("reading metadata key {key}"))?;
        meta.insert(key, val);
    }

    let mut offsets = Vec::with_capacity(tensor_count as usize);
    for _ in 0..tensor_count {
        let name = rd_string(&mut r)?;
        let n_dims = rd_u32(&mut r)?;
        r.seek_relative(n_dims as i64 * 8)?;
        let _ty = rd_u32(&mut r)?;
        let offset = rd_u64(&mut r)?;
        offsets.push((name, offset));
    }

    let align = match meta.get("general.alignment") {
        Some(Val::U(a)) if *a > 0 => *a,
        _ => 32,
    };
    let data_start = r.stream_position()?.div_ceil(align) * align;
    let data_len = file_bytes.saturating_sub(data_start);

    offsets.sort_by_key(|(_, off)| *off);
    let mut tensors = Vec::with_capacity(offsets.len());
    for i in 0..offsets.len() {
        let end = offsets.get(i + 1).map(|(_, o)| *o).unwrap_or(data_len);
        tensors.push((offsets[i].0.clone(), end.saturating_sub(offsets[i].1)));
    }
    Ok(Header { meta, tensors, file_bytes })
}

/// `model-00001-of-00003.gguf` -> all three paths. Anything else -> just itself.
fn shard_paths(path: &Path) -> Vec<PathBuf> {
    let single = vec![path.to_path_buf()];
    let Some(name) = path.file_name().and_then(|n| n.to_str()) else { return single };
    let Some(stem) = name.strip_suffix(".gguf") else { return single };
    if stem.len() < 16 || !stem.is_char_boundary(stem.len() - 15) {
        return single;
    }
    let (base, tail) = stem.split_at(stem.len() - 15);
    let t = tail.as_bytes();
    let digits = |s: &[u8]| s.iter().all(|c| c.is_ascii_digit());
    if t[0] != b'-' || &t[6..10] != b"-of-" || !digits(&t[1..6]) || !digits(&t[10..15]) {
        return single;
    }
    let total: usize = tail[10..15].parse().unwrap_or(1);
    (1..=total)
        .map(|i| path.with_file_name(format!("{base}-{i:05}-of-{total:05}.gguf")))
        .collect()
}

pub fn inspect(path: &Path) -> Result<ModelInfo> {
    let paths = shard_paths(path);
    let mut meta = HashMap::new();
    let mut tensors = Vec::new();
    let mut file_bytes = 0;
    for (i, p) in paths.iter().enumerate() {
        let h = read_header(p)?;
        if i == 0 {
            meta = h.meta;
        }
        tensors.extend(h.tensors);
        file_bytes += h.file_bytes;
    }

    let arch = match meta.get("general.architecture") {
        Some(Val::S(s)) => s.clone(),
        _ => bail!("{} has no general.architecture key", path.display()),
    };
    let num = |key: &str| match meta.get(&format!("{arch}.{key}")) {
        Some(Val::U(v)) => *v,
        Some(Val::F(v)) => *v as u64,
        _ => 0,
    };

    let mut blocks = num("block_count") as usize;
    let mut layer_bytes = vec![0u64; blocks];
    let (mut output_bytes, mut other_bytes) = (0u64, 0u64);
    for (name, bytes) in &tensors {
        let block = name
            .strip_prefix("blk.")
            .and_then(|rest| rest.split('.').next())
            .and_then(|n| n.parse::<usize>().ok());
        match block {
            Some(idx) => {
                if idx >= layer_bytes.len() {
                    layer_bytes.resize(idx + 1, 0);
                }
                layer_bytes[idx] += bytes;
            }
            None if name.starts_with("output") => output_bytes += bytes,
            None => other_bytes += bytes,
        }
    }
    blocks = layer_bytes.len();
    if blocks == 0 {
        bail!("{} has no transformer blocks (not a text model?)", path.display());
    }

    let n_head = num("attention.head_count");
    let n_head_kv = match num("attention.head_count_kv") {
        0 => n_head,
        v => v,
    };
    Ok(ModelInfo {
        name: match meta.get("general.name") {
            Some(Val::S(s)) => Some(s.clone()),
            _ => None,
        },
        ctx_train: num("context_length"),
        n_embd: num("embedding_length"),
        n_head,
        n_head_kv,
        layer_bytes,
        output_bytes,
        other_bytes,
        file_bytes,
        shards: paths.len(),
        arch,
    })
}

#[cfg(test)]
pub mod tests {
    use super::*;
    use std::io::Write;

    fn w_str(out: &mut Vec<u8>, s: &str) {
        out.extend((s.len() as u64).to_le_bytes());
        out.extend(s.as_bytes());
    }

    /// Writes a tiny but valid GGUF: 2 blocks of 2 tensors, an embedding and an output tensor.
    pub fn write_fake(path: &Path) {
        let tensors: [(&str, u64); 6] = [
            ("token_embd.weight", 640),
            ("blk.0.attn_q.weight", 320),
            ("blk.0.ffn_up.weight", 960),
            ("blk.1.attn_q.weight", 320),
            ("blk.1.ffn_up.weight", 960),
            ("output.weight", 640),
        ];
        let mut out = Vec::new();
        out.extend(b"GGUF");
        out.extend(3u32.to_le_bytes());
        out.extend((tensors.len() as u64).to_le_bytes());
        out.extend(6u64.to_le_bytes());

        w_str(&mut out, "general.architecture");
        out.extend(8u32.to_le_bytes());
        w_str(&mut out, "fake");
        for (key, val) in [
            ("fake.block_count", 2u32),
            ("fake.embedding_length", 64),
            ("fake.attention.head_count", 8),
            ("fake.attention.head_count_kv", 2),
        ] {
            w_str(&mut out, key);
            out.extend(4u32.to_le_bytes());
            out.extend(val.to_le_bytes());
        }
        // A string array, to prove the vocab skip lands on the right byte.
        w_str(&mut out, "tokenizer.ggml.tokens");
        out.extend(9u32.to_le_bytes());
        out.extend(8u32.to_le_bytes());
        out.extend(3u64.to_le_bytes());
        for tok in ["a", "bc", "def"] {
            w_str(&mut out, tok);
        }

        let mut offset = 0u64;
        for (name, bytes) in tensors {
            w_str(&mut out, name);
            out.extend(1u32.to_le_bytes());
            out.extend(bytes.to_le_bytes());
            out.extend(0u32.to_le_bytes());
            out.extend(offset.to_le_bytes());
            offset += bytes;
        }
        out.resize(out.len().div_ceil(32) * 32, 0);
        out.resize(out.len() + offset as usize, 0);
        File::create(path).unwrap().write_all(&out).unwrap();
    }

    #[test]
    fn reads_layer_sizes() {
        let path = std::env::temp_dir().join(format!("gguf-stretch-test-{}.gguf", std::process::id()));
        write_fake(&path);
        let info = inspect(&path).unwrap();
        std::fs::remove_file(&path).unwrap();
        assert_eq!(info.arch, "fake");
        assert_eq!(info.layer_bytes, vec![1280, 1280]);
        assert_eq!(info.other_bytes, 640);
        assert_eq!(info.output_bytes, 640);
        // 64 / 8 heads * 2 kv heads = 16 dims, k+v, f16
        assert_eq!(info.kv_bytes_per_layer(100), 100 * 16 * 4);
    }

    #[test]
    fn finds_shards() {
        let all = shard_paths(Path::new("/m/big-00001-of-00003.gguf"));
        assert_eq!(all.len(), 3);
        assert_eq!(all[2], Path::new("/m/big-00003-of-00003.gguf"));
        assert_eq!(shard_paths(Path::new("/m/plain.gguf")).len(), 1);
    }
}
