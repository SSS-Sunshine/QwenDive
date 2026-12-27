# Multi-Lane Full-Duplex Runtime (`v5.1`)

QwenDive separates **concurrent cognitive inference** from **exclusive physical actuation**, automatically scaling from 1 up to **8 simultaneous active lanes** per session (`QWENDIVE_MAX_LANES`, default `8`) with a unified **`SharedDuplexContext`** across all lanes.

## Why Multi-Lane Full-Duplex?

A single-lane voice agent feels half-duplex for two reasons:
1. It waits for End-of-Speech (VAD silence) before sending anything to the server.
2. While executing or answering one request, every new question has to wait in a serial FIFO queue.

QwenDive addresses both at the system level:

| Lane Role | Concurrency | Mouse/Keyboard Lock | Purpose |
| --- | :---: | :---: | --- |
| **Actuator Lane (`A*`)** | At most 1 active | Exclusive `_input_lock` | Multi-step desktop control (`click`, `type`, `drag`, `key_hold`, etc.) with live mid-flight steering |
| **Parallel QA / Callout Lanes (`Q*`)** | Up to `N - 1` simultaneous | Lock-free | Read-only screen Q&A, error explanation, and progressive token-by-token callout cards while other lanes run |
| **Speculative Prefill Lane (`S*`)** | Up to 1 background | Lock-free (preemptible) | Triggered by mid-sentence `local_transcript_partial` while the user is still speaking; warms vLLM visual prefill and reuses matching plans at EOS |

## Configuration

In `.env` on the Linux gateway:

```bash
# Single vLLM endpoint (uses vLLM Continuous Batching + shared Prefix Cache across N lanes)
QWENDIVE_VLLM_URL=http://127.0.0.1:8145/v1

# Optional: distribute N lanes across multiple vLLM servers with least-inflight load balancing
QWENDIVE_VLLM_URLS=http://127.0.0.1:8145/v1,http://127.0.0.1:8146/v1

# Auto-scaling concurrent lane cap per session (auto-scales 1..8 on demand)
QWENDIVE_MAX_LANES=8
```

On the Windows client:
- **Runtime lane count switcher**: Tray / right-click menu → `并发通道` cycles `2 → 4 → 6 → 7` lanes live via WebSocket `config`.
- **Headphone true-duplex mic mode**: Tray / right-click menu → `耳机真全双工麦` (or `QWENDIVE_DUPLEX_MIC=1`) keeps recording normal-volume user speech even while AI voice playback is active.
- **Multi-card streaming overlay**: `callout_stream` updates each lane's floating card live token-by-token (`▍`), allowing up to 6 concurrent cards on screen without overwriting each other.
