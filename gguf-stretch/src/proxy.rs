//! The one HTTP endpoint clients talk to. It reads the `model` field of each request,
//! finds the best place to run that model (this machine or a peer), makes sure it is
//! running there, and passes the request through.

use crate::manager::{Lease, Manager};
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
use std::time::{Duration, Instant};

type App = Arc<Manager>;

/// Marks a request that a peer already routed, so it is never bounced onward.
const HOP: &str = "x-gguf-stretch-hop";
const STICKY: Duration = Duration::from_secs(20);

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
    Json(json!({ "model": name, "loaded": m.is_loaded(&name), "score": score })).into_response()
}

enum Route {
    Local(String),
    Peer(usize),
    Missing,
}

/// Picks where a request runs: wherever the model is already loaded, otherwise the
/// machine that can give it the fastest memory right now.
async fn route(m: &App, asked: &str, hop: bool) -> Route {
    let local = m.cfg.resolve(asked).map(str::to_string);
    let here = |local: Option<String>| local.map(Route::Local).unwrap_or(Route::Missing);
    if hop || m.cfg.peers.is_empty() {
        return here(local);
    }
    if local.as_ref().is_some_and(|l| m.is_loaded(l)) {
        return here(local);
    }
    let key = asked.to_ascii_lowercase();
    if let Some((idx, when)) = m.sticky.lock().unwrap().get(&key).copied() {
        if when.elapsed() < STICKY {
            return Route::Peer(idx);
        }
    }

    let path = format!("/admin/plan/{}", encode(asked));
    let offers = join_all((0..m.cfg.peers.len()).map(|i| peer_get(m, i, &path))).await;
    let to_peer = |idx: usize| {
        m.sticky.lock().unwrap().insert(key.clone(), (idx, Instant::now()));
        Route::Peer(idx)
    };
    if let Some(idx) = offers.iter().position(|o| o.as_ref().is_some_and(|o| o["loaded"] == true)) {
        return to_peer(idx);
    }
    let local_score = local.as_ref().and_then(|l| m.plan_now(l).ok().flatten()).map(|p| p.score);
    let best_peer = offers
        .iter()
        .enumerate()
        .filter_map(|(i, o)| Some((i, o.as_ref()?["score"].as_f64()?)))
        .max_by(|a, b| a.1.total_cmp(&b.1));
    match (local_score, best_peer) {
        (Some(mine), Some((idx, theirs))) if theirs > mine => to_peer(idx),
        (Some(_), _) => here(local),
        (None, Some((idx, _))) => to_peer(idx),
        // Nobody has free room: whoever knows the model unloads something for it.
        (None, None) if local.is_some() => here(local),
        (None, None) => match offers.iter().position(|o| o.is_some()) {
            Some(idx) => to_peer(idx),
            None => Route::Missing,
        },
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
                pass(&m, parts, body, &base, Some(lease), false)
                    .await
                    .unwrap_or_else(|e| fail(StatusCode::BAD_GATEWAY, format!("llama-server for '{name}' did not answer: {e}")))
            }
            Err(e) => fail(StatusCode::SERVICE_UNAVAILABLE, format!("{e:#}")),
        },
        Route::Peer(idx) => {
            let peer = &m.cfg.peers[idx];
            match pass(&m, parts, body, &peer.url, None, true).await {
                Ok(resp) => resp,
                Err(e) => {
                    m.sticky.lock().unwrap().retain(|_, (i, _)| *i != idx);
                    fail(StatusCode::BAD_GATEWAY, format!("peer '{}' did not answer: {e}", peer.name))
                }
            }
        }
    }
}

/// Sends the request on and streams the answer back.
async fn pass(m: &App, parts: Parts, body: Bytes, base: &str, lease: Option<Lease>, mark_hop: bool) -> reqwest::Result<Response> {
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
    // The lease rides along with the stream, so the model counts as busy until the last token is sent.
    let stream = upstream.bytes_stream().map(move |chunk| {
        let _busy = &lease;
        chunk
    });
    Ok(response.body(Body::from_stream(stream)).unwrap())
}
