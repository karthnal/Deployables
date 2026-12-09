//! The one HTTP endpoint clients talk to. It reads the `model` field of each request,
//! makes sure that model is running, and passes the request through to its llama-server.

use crate::manager::Manager;
use axum::Router;
use axum::body::{Body, Bytes};
use axum::extract::{DefaultBodyLimit, Path, Request, State};
use axum::http::{HeaderMap, StatusCode, header};
use axum::response::{IntoResponse, Json, Response};
use axum::routing::{get, post};
use futures_util::StreamExt;
use serde_json::{Value, json};
use std::sync::Arc;

type App = Arc<Manager>;

pub fn router(manager: App) -> Router {
    Router::new()
        .route("/health", get(|| async { "ok" }))
        .route("/status", get(status))
        .route("/v1/models", get(models))
        .route("/admin/load/{model}", post(load))
        .route("/admin/unload/{model}", post(unload))
        .fallback(forward)
        .layer(DefaultBodyLimit::max(256 << 20))
        .with_state(manager)
}

fn fail(code: StatusCode, message: impl ToString) -> Response {
    let body = json!({ "error": { "message": message.to_string(), "type": "gguf_stretch_error" } });
    (code, Json(body)).into_response()
}

async fn status(State(m): State<App>) -> Json<Value> {
    Json(m.status())
}

async fn models(State(m): State<App>) -> Json<Value> {
    let data: Vec<Value> = m
        .cfg
        .models
        .keys()
        .map(|name| json!({ "id": name, "object": "model", "owned_by": "local", "loaded": m.is_loaded(name) }))
        .collect();
    Json(json!({ "object": "list", "data": data }))
}

async fn load(State(m): State<App>, Path(model): Path<String>) -> Response {
    let Some(name) = m.cfg.resolve(&model).map(str::to_string) else {
        return fail(StatusCode::NOT_FOUND, format!("unknown model '{model}'"));
    };
    match m.acquire(&name).await {
        Ok(_lease) => Json(m.status()).into_response(),
        Err(e) => fail(StatusCode::SERVICE_UNAVAILABLE, format!("{e:#}")),
    }
}

async fn unload(State(m): State<App>, Path(model): Path<String>) -> Response {
    let Some(name) = m.cfg.resolve(&model).map(str::to_string) else {
        return fail(StatusCode::NOT_FOUND, format!("unknown model '{model}'"));
    };
    match m.unload(&name) {
        Ok(was_loaded) => Json(json!({ "model": name, "unloaded": was_loaded })).into_response(),
        Err(e) => fail(StatusCode::CONFLICT, e),
    }
}

async fn forward(State(m): State<App>, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let body: Bytes = match axum::body::to_bytes(body, usize::MAX).await {
        Ok(b) => b,
        Err(e) => return fail(StatusCode::BAD_REQUEST, e),
    };

    let asked = serde_json::from_slice::<Value>(&body)
        .ok()
        .and_then(|v| v.get("model").and_then(Value::as_str).map(str::to_string));
    let name = match &asked {
        Some(asked) => match m.cfg.resolve(asked) {
            Some(name) => name.to_string(),
            None => return fail(StatusCode::NOT_FOUND, format!("unknown model '{asked}'. GET /v1/models lists the names")),
        },
        // Clients that send no model name still work when there is only one choice.
        None if m.cfg.models.len() == 1 => m.cfg.models.keys().next().unwrap().clone(),
        None => return fail(StatusCode::BAD_REQUEST, "the request has no \"model\" field"),
    };

    let lease = match m.acquire(&name).await {
        Ok(lease) => lease,
        Err(e) => return fail(StatusCode::SERVICE_UNAVAILABLE, format!("{e:#}")),
    };

    let path = parts.uri.path_and_query().map(|p| p.as_str()).unwrap_or("/");
    let url = format!("http://127.0.0.1:{}{}", lease.port, path);
    let mut headers = HeaderMap::new();
    for (k, v) in &parts.headers {
        if k != header::HOST && k != header::CONTENT_LENGTH && k != header::CONNECTION {
            headers.insert(k.clone(), v.clone());
        }
    }
    let upstream = match m.http.request(parts.method, url).headers(headers).body(body).send().await {
        Ok(r) => r,
        Err(e) => return fail(StatusCode::BAD_GATEWAY, format!("llama-server for '{name}' did not answer: {e}")),
    };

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
    response.body(Body::from_stream(stream)).unwrap()
}
