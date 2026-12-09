//! Decides where each layer of a model goes: which GPUs, and how much stays in system RAM.

use crate::gguf::ModelInfo;

/// A GPU as the planner sees it right now.
#[derive(Debug, Clone)]
pub struct Slot {
    pub name: String,
    pub free: u64,
    pub speed: f64,
    pub overhead: u64,
}

#[derive(Debug, Clone)]
pub struct Plan {
    pub backend: String,
    /// Blocks placed on each of the backend's devices, in device order.
    pub gpu_layers: Vec<usize>,
    pub cpu_layers: usize,
    /// True when the output layer also sits on a GPU.
    pub output_on_gpu: bool,
    /// Bytes reserved per device name.
    pub device_bytes: Vec<(String, u64)>,
    pub ram_bytes: u64,
    /// Average speed weight over all layers. Higher is faster.
    pub score: f64,
}

impl Plan {
    /// Value for llama-server's `-ngl`.
    pub fn ngl(&self) -> usize {
        self.gpu_layers.iter().sum::<usize>() + self.output_on_gpu as usize
    }

    /// Value for `--tensor-split`: one layer count per device.
    pub fn tensor_split(&self) -> Option<String> {
        if self.gpu_layers.len() < 2 || self.ngl() == 0 {
            return None;
        }
        let mut counts = self.gpu_layers.clone();
        if self.output_on_gpu {
            if let Some(last) = counts.iter().rposition(|c| *c > 0) {
                counts[last] += 1;
            }
        }
        Some(counts.iter().map(|c| c.to_string()).collect::<Vec<_>>().join(","))
    }
}

/// Plans one model on one backend. Returns None when it does not fit even with all of RAM.
pub fn plan(
    backend: &str,
    info: &ModelInfo,
    ctx: u64,
    slots: &[Slot],
    ram_free: u64,
    ram_speed: f64,
    max_gpu_layers: Option<usize>,
) -> Option<Plan> {
    let blocks = info.blocks();
    let kv = info.kv_bytes_per_layer(ctx);
    // Blocks are nearly the same size; budgeting with the largest keeps every card safe.
    let per_layer = info.layer_bytes.iter().max().copied().unwrap_or(0) + kv;

    let mut gpu_layers = vec![0usize; slots.len()];
    let mut left = blocks.min(max_gpu_layers.unwrap_or(usize::MAX));
    let mut order: Vec<usize> = (0..slots.len()).collect();
    order.sort_by(|a, b| slots[*b].speed.total_cmp(&slots[*a].speed));
    for i in order {
        // A card slower than RAM would only hurt.
        if left == 0 || slots[i].speed <= ram_speed || slots[i].free <= slots[i].overhead {
            continue;
        }
        let fit = ((slots[i].free - slots[i].overhead) / per_layer.max(1)) as usize;
        gpu_layers[i] = fit.min(left);
        left -= gpu_layers[i];
    }
    let on_gpu: usize = gpu_layers.iter().sum();
    let cpu_layers = blocks - on_gpu;

    let mut device_bytes: Vec<(String, u64)> = slots
        .iter()
        .zip(&gpu_layers)
        .filter(|(_, n)| **n > 0)
        .map(|(s, n)| (s.name.clone(), *n as u64 * per_layer + s.overhead))
        .collect();

    // With every block on a GPU the output layer can follow, if the last card has room.
    let mut output_on_gpu = false;
    if cpu_layers == 0 {
        if let Some(last) = gpu_layers.iter().rposition(|n| *n > 0) {
            let used = gpu_layers[last] as u64 * per_layer + slots[last].overhead;
            if slots[last].free >= used + info.output_bytes {
                output_on_gpu = true;
                device_bytes.last_mut().unwrap().1 += info.output_bytes;
            }
        }
    }

    let ram_bytes = cpu_layers as u64 * per_layer
        + info.other_bytes
        + if output_on_gpu { 0 } else { info.output_bytes };
    if ram_bytes > ram_free {
        return None;
    }

    let weighted: f64 = slots.iter().zip(&gpu_layers).map(|(s, n)| s.speed * *n as f64).sum::<f64>()
        + ram_speed * cpu_layers as f64;
    Some(Plan {
        backend: backend.to_string(),
        gpu_layers,
        cpu_layers,
        output_on_gpu,
        device_bytes,
        ram_bytes,
        score: weighted / blocks.max(1) as f64,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const GB: u64 = 1 << 30;

    /// 40 blocks of 0.5 GB, 1 GB of embeddings, 1 GB output layer. No KV cost (ctx 0).
    fn model() -> ModelInfo {
        ModelInfo {
            arch: "t".into(),
            name: None,
            ctx_train: 0,
            n_embd: 0,
            n_head: 0,
            n_head_kv: 0,
            layer_bytes: vec![GB / 2; 40],
            output_bytes: GB,
            other_bytes: GB,
            file_bytes: 22 * GB,
            shards: 1,
        }
    }

    fn slot(name: &str, free_gb: u64, speed: f64) -> Slot {
        Slot { name: name.into(), free: free_gb * GB, speed, overhead: GB }
    }

    #[test]
    fn fits_on_one_card() {
        let p = plan("b", &model(), 0, &[slot("big", 24, 10.0)], 8 * GB, 1.0, None).unwrap();
        assert_eq!(p.gpu_layers, vec![40]);
        assert_eq!(p.ngl(), 41);
        assert!(p.output_on_gpu);
        assert_eq!(p.ram_bytes, GB);
        assert_eq!(p.device_bytes, vec![("big".to_string(), 22 * GB)]);
    }

    #[test]
    fn fills_fast_card_then_old_cards_then_ram() {
        let slots = [slot("k80-a", 5, 3.0), slot("new", 9, 10.0), slot("k80-b", 5, 3.0)];
        let p = plan("b", &model(), 0, &slots, 16 * GB, 1.0, None).unwrap();
        // new: (9-1)/0.5 = 16, each K80 half: (5-1)/0.5 = 8, rest on RAM
        assert_eq!(p.gpu_layers, vec![8, 16, 8]);
        assert_eq!(p.cpu_layers, 8);
        assert_eq!(p.ngl(), 32);
        assert_eq!(p.tensor_split().unwrap(), "8,16,8");
        assert_eq!(p.ram_bytes, 4 * GB + 2 * GB);
    }

    #[test]
    fn ram_only_and_too_big() {
        let p = plan("cpu", &model(), 0, &[], 32 * GB, 1.0, None).unwrap();
        assert_eq!((p.ngl(), p.cpu_layers), (0, 40));
        assert_eq!(p.score, 1.0);
        assert!(plan("cpu", &model(), 0, &[], 8 * GB, 1.0, None).is_none());
    }

    #[test]
    fn output_layer_counts_in_split() {
        let slots = [slot("a", 11, 10.0), slot("b", 13, 5.0)];
        let p = plan("b", &model(), 0, &slots, 8 * GB, 1.0, None).unwrap();
        assert_eq!(p.gpu_layers, vec![20, 20]);
        assert_eq!(p.tensor_split().unwrap(), "20,21");
    }
}
