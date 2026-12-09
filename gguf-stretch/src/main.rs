mod config;
mod gguf;
mod manager;
mod planner;
mod proxy;

use anyhow::{Context, Result, anyhow};
use clap::{Parser, Subcommand};
use config::{Config, MB};
use manager::{Ledger, Manager, describe, gb};
use std::path::PathBuf;
use std::time::Duration;

#[derive(Parser)]
#[command(version, about = "Runs GGUF models that are too big for one GPU by spreading them over old cards and system RAM")]
struct Cli {
    /// Config file
    #[arg(short, long, default_value = "stretch.toml", global = true)]
    config: PathBuf,
    #[command(subcommand)]
    command: Cmd,
}

#[derive(Subcommand)]
enum Cmd {
    /// Start the API server and load models on demand
    Serve,
    /// Show where models would be placed if loaded in this order. Starts nothing
    Plan { models: Vec<String> },
    /// Show the layer sizes of a GGUF file
    Inspect { file: PathBuf },
    /// Show this machine's RAM and NVIDIA cards, to help write the config
    Devices,
}

fn ram_total(cfg: Option<&Config>) -> u64 {
    if let Some(mb) = cfg.and_then(|c| c.ram.total_mb) {
        return mb * MB;
    }
    match sysinfo::System::new() {
        Ok(mut sys) => {
            sys.refresh_memory();
            sys.total_memory()
        }
        Err(e) => {
            eprintln!("cannot read installed RAM ({e}); set total_mb under [ram] in the config");
            0
        }
    }
}

fn main() -> Result<()> {
    let cli = Cli::parse();
    match cli.command {
        Cmd::Inspect { file } => inspect(&file),
        Cmd::Devices => devices(),
        Cmd::Plan { models } => plan(Config::load(&cli.config)?, models),
        Cmd::Serve => tokio::runtime::Runtime::new()?.block_on(serve(Config::load(&cli.config)?)),
    }
}

fn inspect(file: &std::path::Path) -> Result<()> {
    let info = gguf::inspect(file)?;
    let layers: u64 = info.layer_bytes.iter().sum();
    println!("{}", file.display());
    if let Some(name) = &info.name {
        println!("  name            {name}");
    }
    println!("  architecture    {}", info.arch);
    println!("  file size       {} in {} file(s)", gb(info.file_bytes), info.shards);
    println!("  layers          {} blocks, {} in total, largest {:.0} MB", info.blocks(), gb(layers), *info.layer_bytes.iter().max().unwrap() as f64 / MB as f64);
    println!("  output layer    {:.0} MB", info.output_bytes as f64 / MB as f64);
    println!("  always in RAM   {:.0} MB (embeddings and other tensors)", info.other_bytes as f64 / MB as f64);
    println!("  trained context {}", info.ctx_train);
    for ctx in [4096u64, 8192, 32768] {
        println!("  KV cache at {ctx:>5} context: {:.0} MB per layer", info.kv_bytes_per_layer(ctx) as f64 / MB as f64);
    }
    Ok(())
}

fn devices() -> Result<()> {
    println!("System RAM: {}", gb(ram_total(None)));
    let query = ["--query-gpu=index,name,memory.total,memory.free,driver_version", "--format=csv,noheader,nounits"];
    match std::process::Command::new("nvidia-smi").args(query).output() {
        Ok(out) if out.status.success() => {
            println!("NVIDIA cards (index, name, total MB, free MB, driver):");
            for line in String::from_utf8_lossy(&out.stdout).lines() {
                println!("  {line}");
            }
        }
        _ => println!("nvidia-smi did not run, so NVIDIA cards cannot be listed here."),
    }
    println!("Cards from other vendors are not probed: put their memory size in the config by hand.");
    Ok(())
}

fn plan(cfg: Config, mut models: Vec<String>) -> Result<()> {
    if models.is_empty() {
        models = cfg.models.keys().cloned().collect();
    }
    let total = ram_total(Some(&cfg));
    let manager = Manager::new(cfg, total);
    println!("RAM budget {} ({} installed, minus the reserve)", gb(manager.ram_budget()), gb(total));
    let mut ledger = Ledger::default();
    for asked in &models {
        let name = manager.cfg.resolve(asked).ok_or_else(|| anyhow!("unknown model '{asked}'"))?.to_string();
        match manager.best_plan(&name, &ledger)? {
            Some(p) => {
                println!("{name} (context {}):\n  {}", manager.ctx_for(&name), describe(&p));
                println!("  llama-server flags: -ngl {}{}", p.ngl(), p.tensor_split().map(|s| format!(" --tensor-split {s}")).unwrap_or_default());
                ledger.add(&p);
            }
            None => println!("{name}:\n  does not fit next to the models above"),
        }
    }
    println!("RAM left after these: {}", gb(manager.ram_budget().saturating_sub(ledger.ram)));
    Ok(())
}

async fn serve(cfg: Config) -> Result<()> {
    let total = ram_total(Some(&cfg));
    let listen = cfg.listen.clone();
    let manager = Manager::new(cfg, total);
    eprintln!(
        "gguf-stretch: {} model(s), {} backend(s), {} peer(s), RAM budget {}",
        manager.cfg.models.len(),
        manager.cfg.backends.len(),
        manager.cfg.peers.len(),
        gb(manager.ram_budget())
    );

    manager.start_workers().await?;

    let reaper = manager.clone();
    tokio::spawn(async move {
        loop {
            tokio::time::sleep(Duration::from_secs(30)).await;
            reaper.reap_idle();
        }
    });

    let listener = tokio::net::TcpListener::bind(&listen).await.with_context(|| format!("cannot listen on {listen}"))?;
    eprintln!("listening on http://{listen}  (OpenAI-style API under /v1, memory view at /status)");
    axum::serve(listener, proxy::router(manager.clone()))
        .with_graceful_shutdown(async {
            let _ = tokio::signal::ctrl_c().await;
        })
        .await?;
    manager.unload_all();
    Ok(())
}
