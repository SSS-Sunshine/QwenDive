# Timed and relative input on Windows

Update both the gateway and client together. Older clients may silently ignore unknown actions.

To hold W while turning right, send one batch.

```json
[
  {"act":"key_down","key":"w"},
  {"act":"mouse_move_relative","dx":350,"dy":-30,"duration_ms":300},
  {"act":"wait","ms":800},
  {"act":"key_up","key":"w"}
]
```

- Use `key_hold` with a key from `VK_MAP` and `duration_ms` for a single timed press.
- Use `mouse_hold` with `button` (left or right) and `duration_ms` at the current cursor. Pair `mouse_down` and `mouse_up` within one batch for combined actions.
- `mouse_move_relative` accepts signed Windows input deltas from -5000 to 5000 per axis. Positive values move right and down. The default duration is 100 ms. Camera response depends on the application and sensitivity. Some applications ignore injected input.
- `drag` moves the left button from normalized (x, y) to (x2, y2) in 350 ms by default. Each coordinate ranges from 0 to 1000.
- Gestures accept integer durations of 1–5000 ms. While holding inputs, use only other gestures or waits. The client checks a shared six-second deadline until all inputs are released. Use `release_all` to end holds early.

The executor attempts to release batch-owned inputs on completion, stop, focus loss or failure. Forced process termination can prevent cleanup. Windows may reject input to higher-integrity windows. Failed SendInput calls report the number of accepted events and the client's elevation state. This does not identify the exact cause. Prefer running both apps without elevation. Elevating the full client would also grant privileges to background commands.

## Batch timeout

The gateway sends a 16-second input budget with its default 18-second timeout.
The remaining two seconds allow for screen capture, history recording and the reply.
The client rejects batches whose timed gestures and waits reach the budget before
sending any input. A monotonic deadline starts on receipt and includes queue time.
It is checked between actions, during gestures and waits, and between text chunks.
A blocking OS call cannot be interrupted mid-call. On timeout the gateway sends
`cancel_batch` with the original `req_id` so a late cancellation cannot stop a newer batch.

## Verification

Run `python -m unittest discover -s tests`. Windows integration tests replace SendInput with a mock. For a manual smoke test, use a disposable drawing canvas, drag between two points, then interrupt a long mouse hold and verify the button is released. Test camera motion separately in the intended application.
