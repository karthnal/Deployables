//! Keeps track of which models are running, on what memory, and starts or stops llama-server for them.

use crate::config::{Config, MB, Pressure};
use crate::gguf::{self, ModelInfo};
use crate::planner::{self, Plan, Slot};
use anyhow::{Context, Result, anyhow, bail};
use serde_json::{Value, json};
use std::collections::HashMap;
use std::process::Stdio;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::process::{Child, Command};

pub struct Instance {
    _child: Child, // killed when dropped
    pub port: u16,
    pub plan: Plan,
    pub ctx: u64,
    last_used: Instant,
    in_flight: usize,
}

pub struct Manager {
    pub cfg: Config,
    pub ram_total: u64,
    infos: Mutex<HashMap<String, Arc<ModelInfo>>>,
    loaded: Mutex<HashMap<String, Instance>>,
    /// One load at a time, so two loads never plan onto the same free memory.
    load_lock: tokio::sync::Mutex<()>,
    /// rpc-servers this process started itself.
    workers: Mutex<Vec<Child>>,
    /// Requests this node has sent to each peer and not yet finished. Added to the
    /// peer's own reported busy count so a burst of requests does not all pick the
    /// same idle peer before any of them show up in its next report.
    peer_outstanding: Mutex<Vec<u32>>,
    pub http: reqwest::Client,
}

/// Holds a model in use. While any lease is alive the model is not unloaded.
pub struct Lease {
    manager: Arc<Manager>,
    name: String,
    pub port: u16,
}

impl Drop for Lease {
    fn drop(&mut self) {
        if let Some(inst) = self.manager.loaded.lock().unwrap().get_mut(&self.name) {
            inst.in_flight = inst.in_flight.saturating_sub(1);
            inst.last_used = Instant::now();
        }
    }
}

/// Counts one request this node has sent to a peer. Dropped when the request (and its
/// streamed answer) finishes, so the peer's effective load drops back.
pub struct PeerGuard {
    manager: Arc<Manager>,
    idx: usize,
}

impl Drop for PeerGuard {
    fn drop(&mut self) {
        if let Some(n) = self.manager.peer_outstanding.lock().unwrap().get_mut(self.idx) {
            *n = n.saturating_sub(1);
        }
    }
}

/// Memory already promised to loaded models: bytes per device name, and RAM bytes.
#[derive(Default, Clone)]
pub struct Ledger {
    pub devices: HashMap<String, u64>,
    pub ram: u64,
}

impl Ledger {
    pub fn add(&mut self, plan: &Plan) {
        for (name, bytes) in &plan.device_bytes {
            *self.devices.entry(name.clone()).or_default() += bytes;
        }
        self.ram += plan.ram_bytes;
    }
}

impl Manager {
    pub fn new(cfg: Config, ram_total: u64) -> Arc<Manager> {
        Arc::new(Manager {
            cfg,
            ram_total,
            infos: Mutex::default(),
            loaded: Mutex::default(),
            load_lock: tokio::sync::Mutex::new(()),
            workers: Mutex::default(),
            peer_outstanding: Mutex::default(),
            http: reqwest::Client::new(),
        })
    }

    /// How many requests this machine is answering for a model right now.
    pub fn model_busy(&self, name: &str) -> u32 {
        self.loaded.lock().unwrap().get(name).map(|i| i.in_flight as u32).unwrap_or(0)
    }

    /// Records that a request is being sent to peer `idx`, until the returned guard drops.
    pub fn peer_dispatch(self: &Arc<Self>, idx: usize) -> PeerGuard {
        let mut out = self.peer_outstanding.lock().unwrap();
        if out.len() <= idx {
            out.resize(idx + 1, 0);
        }
        out[idx] += 1;
        PeerGuard { manager: self.clone(), idx }
    }

    /// Requests this node has in flight to peer `idx` but that the peer has not reported yet.
    pub fn peer_outstanding(&self, idx: usize) -> u32 {
        self.peer_outstanding.lock().unwrap().get(idx).copied().unwrap_or(0)
    }

    pub fn info(&self, name: &str) -> Result<Arc<ModelInfo>> {
        if let Some(info) = self.infos.lock().unwrap().get(name) {
            return Ok(info.clone());
        }
        let model = self.cfg.models.get(name).ok_or_else(|| anyhow!("unknown model '{name}'"))?;
        let info = Arc::new(gguf::inspect(&model.path)?);
        self.infos.lock().unwrap().insert(name.to_string(), info.clone());
        Ok(info)
    }

    pub fn ctx_for(&self, name: &str) -> u64 {
        self.cfg.models.get(name).and_then(|m| m.ctx).unwrap_or(self.cfg.default_ctx)
    }

    pub fn ledger(&self) -> Ledger {
        let mut ledger = Ledger::default();
        for inst in self.loaded.lock().unwrap().values() {
            ledger.add(&inst.plan);
        }
        ledger
    }

    pub fn ram_budget(&self) -> u64 {
        self.ram_total.saturating_sub(self.cfg.ram.reserve_mb * MB)
    }

    /// Best placement for a model given what is already promised, across all allowed backends.
    pub fn best_plan(&self, name: &str, ledger: &Ledger) -> Result<Option<Plan>> {
        let model = self.cfg.models.get(name).ok_or_else(|| anyhow!("unknown model '{name}'"))?;
        let info = self.info(name)?;
        let ram_free = self.ram_budget().saturating_sub(ledger.ram);
        let mut best: Option<Plan> = None;
        for backend in &self.cfg.backends {
            if model.backend.as_ref().is_some_and(|b| *b != backend.name) {
                continue;
            }
            let slots: Vec<Slot> = backend
                .all_devices()
                .into_iter()
                .map(|d| Slot {
                    name: d.name.clone(),
                    free: (d.vram_mb.saturating_sub(d.reserve_mb) * MB)
                        .saturating_sub(ledger.devices.get(&d.name).copied().unwrap_or(0)),
                    speed: d.speed,
                    overhead: d.overhead_mb * MB,
                })
                .collect();
            let candidate = planner::plan(
                &backend.name,
                &info,
                self.ctx_for(name),
                &slots,
                ram_free,
                self.cfg.ram.speed,
                model.max_gpu_layers,
            );
            if let Some(c) = candidate {
                if best.as_ref().is_none_or(|b| c.score > b.score) {
                    best = Some(c);
                }
            }
        }
        Ok(best)
    }

    /// Returns the model ready to take a request, loading it first if needed.
    pub async fn acquire(self: &Arc<Self>, name: &str) -> Result<Lease> {
        if let Some(lease) = self.try_lease(name) {
            return Ok(lease);
        }
        let _loading = self.load_lock.lock().await;
        if let Some(lease) = self.try_lease(name) {
            return Ok(lease);
        }

        let ideal = self.best_plan(name, &Ledger::default())?.ok_or_else(|| {
            anyhow!("'{name}' does not fit in this machine's GPUs plus RAM, even with nothing else loaded")
        })?;
        let plan = loop {
            let plan = self.best_plan(name, &self.ledger())?;
            let good_enough = match (&plan, self.cfg.on_pressure) {
                (Some(_), Pressure::Spill) => true,
                (Some(p), Pressure::Evict) => p.score >= ideal.score - 1e-9,
                (None, _) => false,
            };
            if good_enough {
                break plan.unwrap();
            }
            match self.evict_one_idle() {
                Some(gone) => eprintln!("[{gone}] unloaded to make room for {name}"),
                None => match plan {
                    Some(p) => break p,
                    None => bail!("no memory left for '{name}' and every loaded model is busy"),
                },
            }
        };

        let port = self.start(name, plan).await?;
        Ok(Lease { manager: self.clone(), name: name.to_string(), port })
    }

    fn try_lease(self: &Arc<Self>, name: &str) -> Option<Lease> {
        let mut loaded = self.loaded.lock().unwrap();
        let inst = loaded.get_mut(name)?;
        inst.in_flight += 1;
        inst.last_used = Instant::now();
        Some(Lease { manager: self.clone(), name: name.to_string(), port: inst.port })
    }

    /// Unloads the model that has been idle longest. None when all are mid-request.
    fn evict_one_idle(&self) -> Option<String> {
        let mut loaded = self.loaded.lock().unwrap();
        let name = loaded
            .iter()
            .filter(|(_, i)| i.in_flight == 0)
            .min_by_key(|(_, i)| i.last_used)
            .map(|(n, _)| n.clone())?;
        loaded.remove(&name);
        Some(name)
    }

    async fn start(&self, name: &str, plan: Plan) -> Result<u16> {
        let model = &self.cfg.models[name];
        let backend = self.cfg.backends.iter().find(|b| b.name == plan.backend).unwrap();
        let ctx = self.ctx_for(name);
        let port = std::net::TcpListener::bind("127.0.0.1:0")?.local_addr()?.port();

        std::fs::create_dir_all(&self.cfg.log_dir)?;
        let log_path = self.cfg.log_dir.join(format!("{name}.log"));
        let log = std::fs::File::create(&log_path)?;

        let mut cmd = Command::new(&backend.server);
        cmd.arg("-m").arg(&model.path);
        cmd.args(["--host", "127.0.0.1", "--port", &port.to_string(), "--alias", name]);
        cmd.args(["-c", &ctx.to_string(), "-ngl", &plan.ngl().to_string()]);
        if let Some(split) = plan.tensor_split() {
            cmd.args(["--tensor-split", &split]);
        }
        if !backend.workers.is_empty() {
            let addresses: Vec<&str> = backend.workers.iter().map(|w| w.address.as_str()).collect();
            cmd.args(["--rpc", &addresses.join(",")]);
        }
        if let Some(threads) = self.cfg.ram.threads {
            cmd.args(["--threads", &threads.to_string()]);
        }
        cmd.args(&backend.args).args(&model.args);
        cmd.envs(&backend.env);
        cmd.stdin(Stdio::null()).stdout(log.try_clone()?).stderr(log).kill_on_drop(true);

        eprintln!("[{name}] loading: {}", describe(&plan));
        let mut child = cmd
            .spawn()
            .with_context(|| format!("cannot start {} (backend '{}')", backend.server.display(), backend.name))?;

        let started = Instant::now();
        let health = format!("http://127.0.0.1:{port}/health");
        loop {
            if let Some(status) = child.try_wait()? {
                bail!("llama-server for '{name}' stopped while loading ({status}). See {}", log_path.display());
            }
            if let Ok(resp) = self.http.get(&health).timeout(Duration::from_secs(5)).send().await {
                if resp.status().is_success() {
                    break;
                }
            }
            if started.elapsed() > Duration::from_secs(self.cfg.load_timeout_secs) {
                bail!("'{name}' was not ready after {}s. See {}", self.cfg.load_timeout_secs, log_path.display());
            }
            tokio::time::sleep(Duration::from_millis(500)).await;
        }
        eprintln!("[{name}] ready on port {port} after {:.0}s", started.elapsed().as_secs_f64());

        self.loaded.lock().unwrap().insert(
            name.to_string(),
            Instance { _child: child, port, plan, ctx, last_used: Instant::now(), in_flight: 1 },
        );
        Ok(port)
    }

    /// Unloads a model. Returns false if it was not loaded; errors if it is mid-request.
    pub fn unload(&self, name: &str) -> Result<bool> {
        let mut loaded = self.loaded.lock().unwrap();
        match loaded.get(name) {
            None => Ok(false),
            Some(inst) if inst.in_flight > 0 => bail!("'{name}' is answering a request right now"),
            Some(_) => {
                loaded.remove(name);
                Ok(true)
            }
        }
    }

    pub fn unload_all(&self) {
        self.loaded.lock().unwrap().clear();
        self.workers.lock().unwrap().clear();
    }

    /// Where the model would go if loaded right now, without unloading anything.
    pub fn plan_now(&self, name: &str) -> Result<Option<Plan>> {
        self.best_plan(name, &self.ledger())
    }

    /// Starts the rpc-servers that the config asks this machine to run.
    pub async fn start_workers(&self) -> Result<()> {
        std::fs::create_dir_all(&self.cfg.log_dir)?;
        let mut started = Vec::new();
        for backend in &self.cfg.backends {
            for (n, w) in backend.workers.iter().enumerate() {
                let Some(server) = &w.server else { continue };
                let (host, port) = w.address.rsplit_once(':').unwrap();
                let log_path = self.cfg.log_dir.join(format!("worker-{}-{n}.log", backend.name));
                let log = std::fs::File::create(&log_path)?;
                let mut cmd = Command::new(server);
                cmd.args(["--host", host, "--port", port]).args(&w.args).envs(&w.env);
                cmd.stdin(Stdio::null()).stdout(log.try_clone()?).stderr(log).kill_on_drop(true);
                let child = cmd.spawn().with_context(|| format!("cannot start rpc worker {}", server.display()))?;
                eprintln!("[worker {}] started on {} for backend '{}'", n, w.address, backend.name);
                started.push((child, log_path));
            }
        }
        tokio::time::sleep(Duration::from_millis(if started.is_empty() { 0 } else { 1500 })).await;
        for (child, log_path) in &mut started {
            if let Some(status) = child.try_wait()? {
                bail!("an rpc worker stopped right after starting ({status}). See {}", log_path.display());
            }
        }
        self.workers.lock().unwrap().extend(started.into_iter().map(|(c, _)| c));
        Ok(())
    }

    /// Unloads models nobody has used for `idle_minutes`.
    pub fn reap_idle(&self) {
        if self.cfg.idle_minutes == 0 {
            return;
        }
        let limit = Duration::from_secs(self.cfg.idle_minutes * 60);
        self.loaded.lock().unwrap().retain(|name, inst| {
            let keep = inst.in_flight > 0 || inst.last_used.elapsed() < limit;
            if !keep {
                eprintln!("[{name}] unloaded after {} idle minutes", self.cfg.idle_minutes);
            }
            keep
        });
    }

    pub fn is_loaded(&self, name: &str) -> bool {
        self.loaded.lock().unwrap().contains_key(name)
    }

    pub fn status(&self) -> Value {
        let ledger = self.ledger();
        let mut devices = Vec::new();
        let mut seen = std::collections::HashSet::new();
        for backend in &self.cfg.backends {
            for d in backend.all_devices() {
                if seen.insert(&d.name) {
                    let used = ledger.devices.get(&d.name).copied().unwrap_or(0) / MB;
                    devices.push(json!({
                        "name": d.name,
                        "budget_mb": d.vram_mb.saturating_sub(d.reserve_mb),
                        "planned_mb": used,
                    }));
                }
            }
        }
        let loaded = self.loaded.lock().unwrap();
        let models: Vec<Value> = loaded
            .iter()
            .map(|(name, i)| {
                json!({
                    "name": name,
                    "backend": i.plan.backend,
                    "port": i.port,
                    "ctx": i.ctx,
                    "gpu_layers": i.plan.gpu_layers,
                    "ram_layers": i.plan.cpu_layers,
                    "ram_mb": i.plan.ram_bytes / MB,
                    "busy_requests": i.in_flight,
                    "idle_secs": i.last_used.elapsed().as_secs(),
                })
            })
            .collect();
        json!({
            "ram": { "budget_mb": self.ram_budget() / MB, "planned_mb": ledger.ram / MB },
            "devices": devices,
            "loaded": models,
        })
    }
}

pub fn gb(bytes: u64) -> String {
    format!("{:.1} GB", bytes as f64 / (1u64 << 30) as f64)
}

/// One line saying where the layers of a plan go.
pub fn describe(plan: &Plan) -> String {
    let mut parts: Vec<String> = Vec::new();
    let mut bytes = plan.device_bytes.iter();
    for n in plan.gpu_layers.iter().filter(|n| **n > 0) {
        let (name, b) = bytes.next().unwrap();
        parts.push(format!("{n} layers on {name} ({})", gb(*b)));
    }
    if plan.cpu_layers > 0 {
        parts.push(format!("{} layers in system RAM", plan.cpu_layers));
    }
    format!("backend {}: {}; {} of RAM in total", plan.backend, parts.join(", "), gb(plan.ram_bytes))
}
