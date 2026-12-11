# Streaming and multimodal (RAI-WP22)

**Edition:** Community Core (Apache-2.0)  
**Repository:** `ztechnium/raicentral`  
**Depends on:** RAI-WP17 (unified gateway), RAI-WP09 (message interception)

Safe streaming with cooperative cancellation, modality validation before upstream, and usage settlement (including partial usage on cancel).

## Streaming lifecycle

```text
REQUEST_ACCEPTED
  → UPSTREAM_CONNECTED
  → FIRST_TOKEN
  → STREAM_CHUNK*
  → STREAM_COMPLETED
     or STREAM_CANCELLED / STREAM_ABORTED
```

Cancellation sources:

- Client disconnect (`GeneratorExit`)
- Max stream duration (`PROVIDER_GATEWAY_MAX_STREAM_DURATION_SECONDS`)
- Cooperative `StreamCancel.cancel(reason=...)`

Receipt `execution_report.stream_lifecycle` records phases, TTFT, and cancel reason.

## Usage settlement

- Non-stream: settle when the response body returns (unchanged)
- Stream: virtual-key RPM/TPM reservation is settled in the stream `on_done` hook
- Cancelled streams still attach provider-reported usage when the collector observed it

## Modality validation

Before upstream, the gateway inventories content parts (OpenAI chat/responses, Anthropic `content`, Gemini `contents`) and enforces an allowlist.

| Setting | Default | Meaning |
|---|---|---|
| `PROVIDER_GATEWAY_ALLOWED_MODALITIES` | empty → Core defaults | Comma-separated modalities |
| `PROVIDER_GATEWAY_MODALITY_STRICT` | `true` | Reject unknown part types |

Core defaults allow: `text`, `image_url`, `image`, `input_audio`, `audio`, `file`, `input_file`, `document`.  
`video_url` is **not** allowed unless explicitly configured.

Disallowed modalities return `400 MODALITY_NOT_ALLOWED` with **no upstream call**.

## Verification

```bash
uv run pytest tests/provider_gateway/test_streaming_multimodal_wp22.py -q
```
