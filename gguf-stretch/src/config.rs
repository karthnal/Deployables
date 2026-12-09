use anyhow::{Context, Result, bail};
use serde::Deserialize;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::path::{Path, PathBuf};

pub const MB: u64 = 1024 * 1024;

#[derive(Debug, Clone, Copy, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "lowercase")]
pub enum Pressure {
    /// Keep everything loaded and push the new model onto slower memory.
    #[default]
    Spill,
    /// Unload idle models first so the new one gets the fastest memory.
    Evict,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Config {
    #[serde(default = "default_listen")]
    pub listen: String,
    /// Every .gguf in this folder becomes a model named after its file.
    pub models_dir: Option<PathBuf>,
    /// Unload a model after this many idle minutes. 0 keeps models loaded.
    #[serde(default = "default_idle")]
    pub idle_minutes: u64,
    #[serde(default)]
    pub on_pressure: Pressure,
    #[serde(default = "default_load_timeout")]
    pub load_timeout_secs: u64,
    #[serde(default = "default_log_dir")]
    pub log_dir: PathBuf,
    #[serde(default = "default_ctx")]
    pub default_ctx: u64,
    #[serde(default)]
    pub ram: Ram,
    #[serde(default, rename = "backend")]
    pub backends: Vec<Backend>,
    /// Other machines running gguf-stretch. Requests are sent to whichever machine suits best.
    #[serde(default, rename = "peer")]
    pub peers: Vec<Peer>,
    #[serde(default)]
    pub models: BTreeMap<String, Model>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Peer {
    pub name: String,
    /// For example "http://192.168.1.20:8080"
    pub url: String,
}

#[derive(Debug, Clone, Copy, Deserialize, PartialEq, Eq, Default)]
#[serde(rename_all = "lowercase")]
pub enum RpcPosition {
    #[default]
    First,
    Last,
}

/// A llama.cpp rpc-server whose cards join this backend, so one model can span them.
/// It can be on another machine, or a different llama.cpp build on this one.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Worker {
    /// host:port the rpc-server listens on.
    pub address: String,
    /// Set to have gguf-stretch start this rpc-server itself (same machine only).
    pub server: Option<PathBuf>,
    #[serde(default)]
    pub args: Vec<String>,
    #[serde(default)]
    pub env: HashMap<String, String>,
    #[serde(default, rename = "device")]
    pub devices: Vec<Device>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Ram {
    /// Leave empty to read the machine's installed RAM.
    pub total_mb: Option<u64>,
    /// RAM kept free for Windows and everything else.
    #[serde(default = "default_ram_reserve")]
    pub reserve_mb: u64,
    #[serde(default = "one")]
    pub speed: f64,
    pub threads: Option<u32>,
}

impl Default for Ram {
    fn default() -> Self {
        Ram { total_mb: None, reserve_mb: default_ram_reserve(), speed: 1.0, threads: None }
    }
}

/// One llama-server build and the GPUs that build can see, in the order it lists them.
#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Backend {
    pub name: String,
    pub server: PathBuf,
    #[serde(default)]
    pub args: Vec<String>,
    #[serde(default)]
    pub env: HashMap<String, String>,
    #[serde(default, rename = "device")]
    pub devices: Vec<Device>,
    #[serde(default, rename = "worker")]
    pub workers: Vec<Worker>,
    /// Whether llama-server lists the workers' cards before or after its own.
    #[serde(default)]
    pub rpc_position: RpcPosition,
}

impl Backend {
    /// Every card this backend can place layers on, in llama-server's device order.
    pub fn all_devices(&self) -> Vec<&Device> {
        let remote = self.workers.iter().flat_map(|w| w.devices.iter());
        match self.rpc_position {
            RpcPosition::First => remote.chain(self.devices.iter()).collect(),
            RpcPosition::Last => self.devices.iter().chain(remote).collect(),
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Device {
    /// Two backends that list the same name share that card's memory budget.
    pub name: String,
    pub vram_mb: u64,
    #[serde(default = "default_vram_reserve")]
    pub reserve_mb: u64,
    /// Relative speed against system RAM (1.0). Only the ordering matters.
    #[serde(default = "default_gpu_speed")]
    pub speed: f64,
    /// Scratch memory llama.cpp needs on a card as soon as it holds any layer.
    #[serde(default = "default_overhead")]
    pub overhead_mb: u64,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Model {
    pub path: PathBuf,
    pub ctx: Option<u64>,
    /// Pin to one backend instead of letting the planner choose.
    pub backend: Option<String>,
    pub max_gpu_layers: Option<usize>,
    #[serde(default)]
    pub aliases: Vec<String>,
    #[serde(default)]
    pub args: Vec<String>,
}

fn default_listen() -> String {
    "127.0.0.1:8080".into()
}
fn default_idle() -> u64 {
    30
}
fn default_load_timeout() -> u64 {
    1800
}
fn default_log_dir() -> PathBuf {
    "logs".into()
}
fn default_ctx() -> u64 {
    4096
}
fn default_ram_reserve() -> u64 {
    4096
}
fn default_vram_reserve() -> u64 {
    512
}
fn default_gpu_speed() -> f64 {
    10.0
}
fn default_overhead() -> u64 {
    700
}
fn one() -> f64 {
    1.0
}

impl Config {
    pub fn load(path: &Path) -> Result<Config> {
        let text = std::fs::read_to_string(path)
            .with_context(|| format!("cannot read config {}", path.display()))?;
        let mut cfg: Config =
            toml::from_str(&text).with_context(|| format!("config {} is invalid", path.display()))?;

        if let Some(dir) = cfg.models_dir.clone() {
            let entries = std::fs::read_dir(&dir)
                .with_context(|| format!("cannot read models_dir {}", dir.display()))?;
            let mut found: Vec<PathBuf> = entries
                .filter_map(|e| e.ok().map(|e| e.path()))
                .filter(|p| p.extension().is_some_and(|x| x.eq_ignore_ascii_case("gguf")))
                .collect();
            found.sort();
            for path in found {
                let Some(stem) = path.file_stem().and_then(|s| s.to_str()) else { continue };
                // Of a split model only the first part is a model; the rest follow it.
                let name = match stem.rsplit_once("-of-") {
                    Some((head, _)) => match head.strip_suffix("-00001") {
                        Some(base) => base,
                        None => continue,
                    },
                    None => stem,
                };
                if cfg.models.values().any(|m| m.path == path) {
                    continue;
                }
                cfg.models.entry(name.to_string()).or_insert(Model {
                    path,
                    ctx: None,
                    backend: None,
                    max_gpu_layers: None,
                    aliases: vec![],
                    args: vec![],
                });
            }
        }

        if cfg.backends.is_empty() && cfg.peers.is_empty() {
            bail!("config needs at least one [[backend]] (a llama-server build) or one [[peer]] (another machine)");
        }
        for w in cfg.backends.iter().flat_map(|b| &b.workers) {
            let port_ok = w.address.rsplit_once(':').is_some_and(|(h, p)| !h.is_empty() && p.parse::<u16>().is_ok());
            if !port_ok {
                bail!("worker address '{}' must look like host:port", w.address);
            }
        }
        for p in &mut cfg.peers {
            p.url = p.url.trim_end_matches('/').to_string();
        }
        let mut names = HashSet::new();
        for b in &cfg.backends {
            if !names.insert(b.name.as_str()) {
                bail!("backend name '{}' is used twice", b.name);
            }
        }
        for (name, m) in &cfg.models {
            if let Some(b) = &m.backend {
                if !names.contains(b.as_str()) {
                    bail!("model '{name}' is pinned to backend '{b}', which does not exist");
                }
            }
        }
        Ok(cfg)
    }

    /// Looks a model up by name or alias, ignoring case.
    pub fn resolve(&self, wanted: &str) -> Option<&str> {
        self.models
            .iter()
            .find(|(name, m)| {
                name.eq_ignore_ascii_case(wanted) || m.aliases.iter().any(|a| a.eq_ignore_ascii_case(wanted))
            })
            .map(|(name, _)| name.as_str())
    }
}
