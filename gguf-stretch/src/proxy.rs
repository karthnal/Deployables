//! The one HTTP endpoint clients talk to. It reads the `model` field of each request,
//! finds the best place to run that model (this machine or a peer), makes sure it is
//! running there, and passes the request through.

use crate::manager::{Lease, Manager, PeerGuard};
use axum::Router;
use axum::body::{Body, Bytes};
use axum::extract::{DefaultBodyLimit, Path, Request, State};
use axum::http::request::Parts;
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Json, Response};
use axum::routing::{get, post};
use futures_util::StreamExt;
use futures_util::future::join_all;
use serde_json::{Value, json};
use std::sync::Arc;
use std::time::Duration;

type App = Arc<Manager>;

/// Marks a request that a peer already routed, so it is never bounced onward.
const HOP: &str = "x-gguf-stretch-hop";
/// How many queued requests a node loading the model from scratch is "worth". A node that
/// already has the model loaded is chosen over a cold one unless it is this much busier.
const LOAD_PENALTY: f64 = 2.0;

pub fn router(manager: App) -> Router {
    Router::new()
        .route("/health", get(|| async { "ok" }))
        .route("/status", get(status))
        .route("/v1/models", get(models))
        .route("/admin/load/{model}", post(load))
        .route("/admin/unload/{model}", post(unload))
        .route("/admin/plan/{model}", get(offer))
        .fallback(forward)
        .layer(DefaultBodyLimit::max(256 << 20))
        .with_state(manager)
}

fn fail(code: StatusCode, message: impl ToString) -> Response {
    let body = json!({ "error": { "message": message.to_string(), "type": "gguf_stretch_error" } });
    (code, Json(body)).into_response()
}

fn encode(segment: &str) -> String {
    segment
        .bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'.' | b'_' => (b as char).to_string(),
            other => format!("%{other:02X}"),
        })
        .collect()
}

async fn peer_get(m: &App, idx: usize, path: &str) -> Option<Value> {
    let url = format!("{}{}", m.cfg.peers[idx].url, path);
    let resp = m.http.get(url).header(HOP, "1").timeout(Duration::from_secs(3)).send().await.ok()?;
    if !resp.status().is_success() {
        return None;
    }
    resp.json().await.ok()
}

async fn status(State(m): State<App>, headers: HeaderMap) -> Json<Value> {
    let mut out = m.status();
    if !headers.contains_key(HOP) && !m.cfg.peers.is_empty() {
        let answers = join_all((0..m.cfg.peers.len()).map(|i| peer_get(&m, i, "/status"))).await;
        let peers: Vec<Value> = m
            .cfg
            .peers
            .iter()
            .zip(answers)
            .map(|(p, a)| json!({ "name": p.name, "url": p.url, "reachable": a.is_some(), "status": a }))
            .collect();
        out["peers"] = json!(peers);
    }
    Json(out)
}

async fn models(State(m): State<App>, headers: HeaderMap) -> Json<Value> {
    let mut data: Vec<Value> = m
        .cfg
        .models
        .keys()
        .map(|name| json!({ "id": name, "object": "model", "owned_by": "local", "loaded": m.is_loaded(name) }))
        .collect();
    if !headers.contains_key(HOP) {
        let answers = join_all((0..m.cfg.peers.len()).map(|i| peer_get(&m, i, "/v1/models"))).await;
        for (peer, answer) in m.cfg.peers.iter().zip(answers) {
            for entry in answer.as_ref().and_then(|a| a["data"].as_array()).into_iter().flatten() {
                let known = data.iter().any(|d| d["id"] == entry["id"]);
                if !known && entry["id"].is_string() {
                    data.push(json!({ "id": entry["id"], "object": "model", "owned_by": peer.name, "loaded": entry["loaded"] }));
                }
            }
        }
    }
    Json(json!({ "object": "list", "data": data }))
}

async fn load(State(m): State<App>, Path(model): Path<String>) -> Response {
    let Some(name) = m.cfg.resolve(&model).map(str::to_string) else {
        return fail(StatusCode::NOT_FOUND, format!("unknown model '{model}' on this machine"));
    };
    match m.acquire(&name).await {
        Ok(_lease) => Json(m.status()).into_response(),
        Err(e) => fail(StatusCode::SERVICE_UNAVAILABLE, format!("{e:#}")),
    }
}

async fn unload(State(m): State<App>, Path(model): Path<String>) -> Response {
    let Some(name) = m.cfg.resolve(&model).map(str::to_string) else {
        return fail(StatusCode::NOT_FOUND, format!("unknown model '{model}' on this machine"));
    };
    match m.unload(&name) {
        Ok(was_loaded) => Json(json!({ "model": name, "unloaded": was_loaded })).into_response(),
        Err(e) => fail(StatusCode::CONFLICT, e),
    }
}

/// What this machine can offer for a model: peers ask this before sending work here.
async fn offer(State(m): State<App>, Path(model): Path<String>) -> Response {
    let Some(name) = m.cfg.resolve(&model).map(str::to_string) else {
        return fail(StatusCode::NOT_FOUND, format!("unknown model '{model}' on this machine"));
    };
    let score = m.plan_now(&name).ok().flatten().map(|p| p.score);
    Json(json!({
        "model": name,
        "loaded": m.is_loaded(&name),
        "busy": m.model_busy(&name),
        "score": score,
    }))
    .into_response()
}

enum Route {
    Local(String),
    Peer(usize),
    Missing,
}

/// One machine's ability to serve a model right now.
#[derive(Clone, Copy, Debug)]
struct Candidate {
    /// False for an unreachable peer, or one that cannot place the model at all.
    servable: bool,
    /// Already running the model, so no load wait.
    loaded: bool,
    /// Requests it is answering for this model (plus, for a peer, ones we have sent it
    /// that it has not reported yet).
    busy: f64,
    /// Placement speed, for tie-breaks. Faster wins.
    score: f64,
}

/// Lower is better: how loaded a machine is, with a penalty for having to load the model.
fn cost(c: &Candidate) -> f64 {
    c.busy + if c.loaded { 0.0 } else { LOAD_PENALTY }
}

/// Picks the least-loaded servable machine, breaking ties toward the faster one. This is
/// what spreads a burst of requests across a swarm of equal nodes instead of piling them
/// onto whichever one happened to load the model first.
fn choose(cands: &[Candidate]) -> Option<usize> {
    cands
        .iter()
        .enumerate()
        .filter(|(_, c)| c.servable)
        .min_by(|(_, a), (_, b)| cost(a).total_cmp(&cost(b)).then(b.score.total_cmp(&a.score)))
        .map(|(i, _)| i)
}

/// Decides where a request runs. Candidate 0 is this machine, the rest are peers in order.
async fn route(m: &App, asked: &str, hop: bool) -> Route {
    let local = m.cfg.resolve(asked).map(str::to_string);
    // A hopped request stays here: a peer already chose this machine, so never bounce on.
    if hop || m.cfg.peers.is_empty() {
        return local.map(Route::Local).unwrap_or(Route::Missing);
    }

    let mut cands = vec![match &local {
        Some(name) => Candidate {
            servable: true, // local can always load by evicting if it must
            loaded: m.is_loaded(name),
            busy: m.model_busy(name) as f64,
            score: m.plan_now(name).ok().flatten().map_or(0.0, |p| p.score),
        },
        None => Candidate { servable: false, loaded: false, busy: 0.0, score: 0.0 },
    }];

    let path = format!("/admin/plan/{}", encode(asked));
    let offers = join_all((0..m.cfg.peers.len()).map(|i| peer_get(m, i, &path))).await;
    for (i, offer) in offers.iter().enumerate() {
        cands.push(match offer {
            Some(o) => {
                let loaded = o["loaded"] == true;
                let placeable = loaded || o["score"].is_f64();
                Candidate {
                    servable: placeable,
                    loaded,
                    busy: o["busy"].as_f64().unwrap_or(0.0) + m.peer_outstanding(i) as f64,
                    score: o["score"].as_f64().unwrap_or(0.0),
                }
            }
            None => Candidate { servable: false, loaded: false, busy: 0.0, score: 0.0 },
        });
    }

    match choose(&cands) {
        Some(0) => Route::Local(local.unwrap()),
        Some(i) => Route::Peer(i - 1),
        None => Route::Missing,
    }
}

async fn forward(State(m): State<App>, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let body: Bytes = match axum::body::to_bytes(body, usize::MAX).await {
        Ok(b) => b,
        Err(e) => return fail(StatusCode::BAD_REQUEST, e),
    };
    let hop = parts.headers.contains_key(HOP);

    let asked = serde_json::from_slice::<Value>(&body)
        .ok()
        .and_then(|v| v.get("model").and_then(Value::as_str).map(str::to_string));
    let target = match &asked {
        Some(asked) => route(&m, asked, hop).await,
        // Clients that send no model name still work when there is only one choice.
        None if m.cfg.models.len() == 1 => Route::Local(m.cfg.models.keys().next().unwrap().clone()),
        None => return fail(StatusCode::BAD_REQUEST, "the request has no \"model\" field"),
    };

    match target {
        Route::Missing => {
            let asked = asked.unwrap_or_default();
            fail(StatusCode::NOT_FOUND, format!("unknown model '{asked}'. GET /v1/models lists the names"))
        }
        Route::Local(name) => match m.acquire(&name).await {
            Ok(lease) => {
                let base = format!("http://127.0.0.1:{}", lease.port);
                pass(&m, parts, body, &base, Keepalive::Local(lease), false)
                    .await
                    .unwrap_or_else(|e| fail(StatusCode::BAD_GATEWAY, format!("llama-server for '{name}' did not answer: {e}")))
            }
            Err(e) => fail(StatusCode::SERVICE_UNAVAILABLE, format!("{e:#}")),
        },
        Route::Peer(idx) => {
            let peer = &m.cfg.peers[idx];
            let guard = m.peer_dispatch(idx);
            match pass(&m, parts, body, &peer.url, Keepalive::Peer(guard), true).await {
                Ok(resp) => resp,
                Err(e) => fail(StatusCode::BAD_GATEWAY, format!("peer '{}' did not answer: {e}", peer.name)),
            }
        }
    }
}

/// Kept alive as long as a request (and its streamed answer) is in flight, so the model
/// or peer it went to stays counted as busy until the last byte is sent. The variants are
/// held only for their `Drop`, never read, hence the allow.
#[allow(dead_code)]
enum Keepalive {
    Local(Lease),
    Peer(PeerGuard),
}

/// Sends the request on and streams the answer back.
async fn pass(m: &App, parts: Parts, body: Bytes, base: &str, keep: Keepalive, mark_hop: bool) -> reqwest::Result<Response> {
    let path = parts.uri.path_and_query().map(|p| p.as_str()).unwrap_or("/");
    let mut headers = HeaderMap::new();
    for (k, v) in &parts.headers {
        if k != header::HOST && k != header::CONTENT_LENGTH && k != header::CONNECTION {
            headers.insert(k.clone(), v.clone());
        }
    }
    let mut request = m.http.request(parts.method, format!("{base}{path}")).headers(headers).body(body);
    if mark_hop {
        request = request.header(HOP, "1");
    }
    let upstream = request.send().await?;

    let mut response = Response::builder().status(upstream.status());
    for (k, v) in upstream.headers() {
        if k != header::TRANSFER_ENCODING && k != header::CONNECTION && k != header::CONTENT_LENGTH {
            response = response.header(k, v);
        }
    }
    // The keepalive rides along with the stream, so the destination counts as busy until
    // the last token is sent.
    let stream = upstream.bytes_stream().map(move |chunk| {
        let _busy = &keep;
        chunk
    });
    Ok(response.body(Body::from_stream(stream)).unwrap())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn c(servable: bool, loaded: bool, busy: f64, score: f64) -> Candidate {
        Candidate { servable, loaded, busy, score }
    }

    #[test]
    fn spreads_across_equal_idle_nodes() {
        // Local is answering 2 requests; two peers are loaded and idle. Pick an idle peer.
        let cands = [c(true, true, 2.0, 5.0), c(true, true, 0.0, 5.0), c(true, true, 0.0, 5.0)];
        assert_eq!(choose(&cands), Some(1));
    }

    #[test]
    fn least_busy_loaded_node_wins() {
        let cands = [c(true, true, 3.0, 9.0), c(true, true, 1.0, 2.0), c(true, true, 2.0, 9.0)];
        assert_eq!(choose(&cands), Some(1));
    }

    #[test]
    fn prefers_a_loaded_node_over_a_cold_one_until_it_is_too_busy() {
        // Loaded node with 1 in-flight (cost 1) beats a cold node (cost LOAD_PENALTY = 2).
        assert_eq!(choose(&[c(true, true, 1.0, 5.0), c(true, false, 0.0, 9.0)]), Some(0));
        // Loaded node now at 3 in-flight (cost 3) loses to the cold node (cost 2).
        assert_eq!(choose(&[c(true, true, 3.0, 5.0), c(true, false, 0.0, 9.0)]), Some(1));
    }

    #[test]
    fn faster_node_breaks_a_tie() {
        let cands = [c(true, true, 1.0, 3.0), c(true, true, 1.0, 10.0)];
        assert_eq!(choose(&cands), Some(1));
    }

    #[test]
    fn skips_unreachable_and_reports_none_when_nobody_can_serve() {
        assert_eq!(choose(&[c(false, false, 0.0, 0.0), c(true, false, 0.0, 1.0)]), Some(1));
        assert_eq!(choose(&[c(false, false, 0.0, 0.0), c(false, false, 0.0, 0.0)]), None);
    }
}
