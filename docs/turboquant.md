# KV cache lab

The KV cache lab is the second collapsible panel in the web UI, below the Reranker panel. It was previously called "TurboQuant"; this file, the `/api/turboquant/*` endpoints and the module `src/turboquant.py` still carry the old name.

The KV cache is the set of attention keys and values (K and V) that a model keeps for every token it has already processed. It grows with the length of the context. The panel lets you try two request-tuning profiles on Ollama, and it shows timing metrics together with an *estimate* of how much memory the KV cache takes.

---

## What the panel does and does not do

It does:

- Send one of two sets of Ollama options (`num_ctx` and `num_batch`) with each chat request. This is request tuning.
- Record latency, tokens per second and prompt-processing time for every answer, and average them per profile.
- Estimate the KV cache size with a formula, for the cache type you declare in `KV_CACHE_TYPE`, and draw a what-if chart of the same request at other precisions.

It does **not**:

- **Quantize anything.** The profiles do not change the precision of the KV cache, and the memory formula ignores the profile.
- **Implement TurboQuant.** The method from the paper appears only as a what-if bar labeled "3.5-bit*".
- **Measure KV memory.** The app cannot see how your inference server stores its cache, so you tell it with `KV_CACHE_TYPE` and it calculates.

Quantizing the KV cache for real is a setting of the inference server. [Quantizing the KV cache for real](#quantizing-the-kv-cache-for-real) shows how.

| What you see in the panel | Where it comes from |
|---------------------------|---------------------|
| Latency, tokens per second, prompt evaluation time, token counts | Measured: reported by Ollama or llama-server for that request |
| KV MEMORY (est.) and the saving against FP16 | Estimated: a formula and the `KV_CACHE_TYPE` you declared |
| What-if chart | Calculated: the same formula at other precisions, including a 3.5-bit rate that no server here can run |
| Profile comparison charts | Measured, then averaged over recent answers (see [How the comparison charts work](#how-the-comparison-charts-work)) |

---

## Profiles

| Panel label | `mode` | Ollama options sent with each chat request |
|-------------|--------|--------------------------------------------|
| Off (the "Default" bar in the charts) | `off` | none: Ollama's defaults |
| Profile A: ctx 4096 / batch 256 | `standard` | `num_ctx=4096`, `num_batch=256` |
| Profile B: ctx 4096 / batch 512 | `aggressive` | `num_ctx=4096`, `num_batch=512` |

`num_ctx` is the context window and `num_batch` is the prompt-processing batch size. They change how much the model handles at once and can change speed. They do not change how the KV cache is stored. The API still uses the original mode names, `standard` and `aggressive`.

- Profiles apply to the Ollama backend only. With the llama.cpp backend no options are sent (llama-server fixes its context size at start-up with `--ctx-size`), so those answers are always recorded under `off`, whatever profile is selected. A profile that was never applied does not get credit for the run.
- Ollama can reload the model when these options change between requests. The reload shows up as a larger `load_ms` on the next answer.
- A 4096-token window limits how much retrieved text fits in a prompt, and a server that gets a longer prompt can cut it without returning an error. The cut can remove the instructions at the start. The app prevents that: while a profile is on, the retrieved text is capped at twice the profile's `num_ctx` (8,192 characters, about 2,000 tokens, for both profiles), or at `MAX_CONTEXT_CHARS` if that is lower. The lowest-ranked chunks are dropped first and the best one is always kept.
- Embeddings never use these options.

---

## The KV cache memory estimate

```
tokens × 2 × KV_HIDDEN_DIM × KV_LAYERS × bytes_per_value
```

- `tokens`: prompt tokens plus generated tokens, as the server reports them.
- `2`: K and V are stored separately.
- `KV_HIDDEN_DIM`: the width of K (or V) in one layer, which is the head dimension times the number of KV heads. The default, 2048, is 256 × 8 for Gemma 3 12B.
- `KV_LAYERS`: the number of transformer layers. The default is 48.
- `bytes_per_value`: set by the cache type, as in the table below.

| Cache type | Bytes per value | Saving against f16 | 4096 tokens, default model shape |
|------------|-----------------|--------------------|----------------------------------|
| `f16` | 2.0 | none | 1536 MiB |
| `q8_0` | 1.0625 (34 bytes per 32 values) | 46.9 % | 816 MiB |
| `q4_0` | 0.5625 (18 bytes per 32 values) | 71.9 % | 432 MiB |
| 3.5-bit (what-if only) | 0.4375 (3.5 bits ÷ 8) | 78.1 % | 336 MiB |

In ggml, `q8_0` and `q4_0` store values in blocks of 32 with one 16-bit scale per block. That is why `q8_0` costs 8.5 bits per value and `q4_0` costs 4.5, and why the savings sit a little below the round 50 % and 75 %. (The panel prints binary megabytes as "MB".)

Three settings in `.env` control the estimate. They are read once at start-up, so restart the app after changing them.

| Variable | Default | Meaning |
|----------|---------|---------|
| `KV_CACHE_TYPE` | `f16` | How your inference server stores its cache: `f16`, `q8_0` or `q4_0`. Any other value stops the app at start-up. |
| `KV_HIDDEN_DIM` | `2048` | Head dimension times the number of KV heads |
| `KV_LAYERS` | `48` | Number of transformer layers |

With the default `f16` the panel reports a saving of 0 % for every profile. That is correct: nothing about the cache changed.

Limits of the estimate:

- The defaults describe Gemma 3 12B. Check them against the model that answers: the default Ollama model (`gemma4:latest`) and the llama.cpp example below (Gemma 3 12B) are different models. Look up `num_hidden_layers`, `num_key_value_heads` and `head_dim` in the model's `config.json`. The formula box in the UI always shows the default numbers, even when you override them.
- Models with sliding-window attention (Gemma 3 uses it in most layers) keep only a window of tokens in those layers, so for them the formula is an upper bound.
- K and V are assumed to use the same type. If you give them different types, the estimate is off.
- It counts the KV cache only, not the model weights or the compute buffers.

---

## How the comparison charts work

Each question runs once, with whichever profile is active at that moment. The panel does not run three inferences per question.

The server keeps the last 50 records in a single in-memory ring buffer and groups them by profile when it computes the averages. The first two charts (average latency and average tokens per second) show one bar per profile: Default, Profile A and Profile B. A profile with no record among the last 50 shows a dash. For example, after five questions on Profile B and none elsewhere, Default and Profile A show dashes until you ask at least one question with each.

The third chart is the what-if: the KV size of the **last** request at f16, q8_0, q4_0 and 3.5 bits. It is a calculator, not a measurement.

Keep in mind:

- History lives in memory. It is lost when the app restarts, and each worker process has its own. The page does not reload it, so after a page reload the charts stay empty until the next answer.
- Averages mix different questions and prompt lengths. To compare profiles, ask the same questions under each one.

---

## Metrics recorded for each answer

Every answer produces one record. It arrives as the `record` of the `metrics` event on `POST /api/query`, and the last 50 are kept for `GET /api/turboquant/metrics`.

| Field | Description |
|-------|-------------|
| `ts` | Unix time, in seconds, when the record was made |
| `mode` | Profile active when the question was asked: `off`, `standard` or `aggressive` |
| `prompt_tokens`, `gen_tokens`, `total_tokens` | Prompt tokens, generated tokens and their sum, as the server reports them |
| `total_ms` | Total request time. Ollama: its `total_duration`. llama.cpp: the app's own wall-clock time |
| `load_ms` | Model load time (Ollama's `load_duration`). Always 0 with llama.cpp |
| `prompt_eval_ms` | Prompt processing time (prefill) |
| `eval_ms` | Generation time (decode) |
| `tokens_per_sec` | `gen_tokens` divided by the generation time in seconds; 0 when that time is unknown |
| `kv_cache_type` | The declared `KV_CACHE_TYPE` |
| `kv_bytes` | Estimated KV cache size for `total_tokens` at `kv_cache_type` |
| `kv_bytes_fp16` | The same estimate at f16 |
| `memory_reduction` | Saving against f16, in percent: 0.0 for `f16`, 46.9 for `q8_0`, 71.9 for `q4_0` |
| `whatif_kv_bytes` | The estimate at each precision, with the keys `f16`, `q8_0`, `q4_0` and `tq35` (3.5 bits, what-if only) |

With llama.cpp the timings come from the `usage` and `timings` objects that llama-server returns. If it sends no `timings`, `prompt_eval_ms` is 0 and `eval_ms` falls back to the wall-clock time, so `tokens_per_sec` is only a rough figure.

---

## About TurboQuant

TurboQuant is a vector quantization method by Amir Zandieh, Majid Daliri, Majid Hadian and Vahab Mirrokni ([arXiv:2504.19874](https://arxiv.org/abs/2504.19874), ICLR 2026). For KV caches, the paper reports quality-neutral results at 3.5 bits per channel and marginal degradation at 2.5 bits.

This project does not implement it. The what-if chart includes a 3.5-bit bar (0.4375 bytes per value) next to the types a server can run today, so you can see what that rate would mean for memory. Neither Ollama's nor llama-server's cache types include a 3.5-bit option, so the bar cannot be switched on with the settings below.

---

## Quantizing the KV cache for real

Ollama and llama.cpp can both store the KV cache in 8 or 4 bits instead of 16. It is a setting of the **server**, applied when the server starts. You cannot change it per request, and this app cannot change it for you. It is separate from the quantization of the model's weights, such as a Q4_0 GGUF file.

Quantizing costs some precision, and how much depends on the model and the task. Try it on your own documents.

Two steps, whichever server you use:

1. Start the server with the cache type you want (below).
2. Set `KV_CACHE_TYPE` in `.env` to the same value, so the panel's estimate matches, and restart the app. With Docker: `docker compose up -d --force-recreate api`.

---

### Ollama

Set two environment variables on the Ollama server and restart it:

```bash
# Linux / macOS
OLLAMA_FLASH_ATTENTION=1 OLLAMA_KV_CACHE_TYPE=q8_0 ollama serve
```

```powershell
# Windows PowerShell
$env:OLLAMA_FLASH_ATTENTION = "1"; $env:OLLAMA_KV_CACHE_TYPE = "q8_0"; ollama serve
```

| `OLLAMA_KV_CACHE_TYPE` | Saving against f16 |
|------------------------|--------------------|
| `f16` (default) | none |
| `q8_0` | 46.9 % |
| `q4_0` | 71.9 % |

- The cache can only be quantized when flash attention is on. Recent Ollama versions enable it by themselves where the backend and hardware support it; `OLLAMA_FLASH_ATTENTION=1` forces it on.
- The setting is global: every model Ollama runs uses it.
- Ollama's FAQ says `q8_0` uses "approximately 1/2" and `q4_0` "approximately 1/4" of the f16 memory. The exact figures are 53.1 % and 28.1 % of f16, which is the savings in the table above.
- The FAQ describes the loss in precision as very small for `q8_0` and small to medium for `q4_0`, more noticeable at long contexts, and says it varies by model.
- If Ollama already runs as a desktop app or a service, `ollama serve` fails because the port is taken. Set the variables where that Ollama reads its environment, then restart it. On macOS, use `launchctl setenv` and restart the app. On Linux, run `systemctl edit ollama.service`, add `Environment="OLLAMA_KV_CACHE_TYPE=q8_0"` (and the flash attention line) under `[Service]`, then `systemctl daemon-reload` and `systemctl restart ollama`. On Windows, quit Ollama from the task bar, add the variables to your user environment variables, and start it again.

---

### llama.cpp

The **llama.cpp** button in the panel's BACKEND row sends answers to a [llama-server](https://github.com/ggml-org/llama.cpp/tree/master/tools/server) instead of Ollama. You choose the KV cache type with flags when you start the server. Embeddings still come from Ollama, whichever backend you pick.

#### 1. Install llama.cpp

Build it from source (needs CMake and a C++ compiler):

```bash
git clone https://github.com/ggml-org/llama.cpp
cd llama.cpp
cmake -B build -DGGML_CUDA=ON      # leave out -DGGML_CUDA=ON without an NVIDIA GPU
cmake --build build --config Release
```

The binary is `build/bin/llama-server`. With Visual Studio on Windows it is usually in `build\bin\Release\`. Add `-j N` to the second command to build in parallel.

You can also download a pre-built binary from the [releases page](https://github.com/ggml-org/llama.cpp/releases). The [llama.cpp README](https://github.com/ggml-org/llama.cpp) lists the other ways to install it.

#### 2. Download a GGUF model

The examples use Google's Gemma 3 12B, quantization-aware trained for Q4_0: [`google/gemma-3-12b-it-qat-q4_0-gguf`](https://huggingface.co/google/gemma-3-12b-it-qat-q4_0-gguf). The repository is gated. Open that page while logged in to Hugging Face and accept the license first. Then:

```bash
pip install -U huggingface_hub     # provides the `hf` command
hf auth login                      # needs a token: https://huggingface.co/settings/tokens
hf download google/gemma-3-12b-it-qat-q4_0-gguf gemma-3-12b-it-q4_0.gguf --local-dir ./models/gemma-3-12b
```

The file is about 8 GB. The repository also holds `mmproj-model-f16-12B.gguf`, the vision projector, which this text-only setup does not need. llama-server can also fetch a model on its own with `-hf <user>/<model>`; see its README.

#### 3. Start llama-server with a quantized KV cache

```bash
./build/bin/llama-server \
  --model ./models/gemma-3-12b/gemma-3-12b-it-q4_0.gguf \
  --cache-type-k q8_0 \
  --cache-type-v q8_0 \
  --ctx-size 4096 \
  --host 0.0.0.0 \
  --port 8080
```

In PowerShell, put the command on one line, or end each line with a backtick instead of `\`.

| Option | Notes |
|--------|-------|
| `--cache-type-k`, `--cache-type-v` | The cache types for K and V. Use the same one for both, because the estimate assumes it. `q8_0` saves 46.9 % against the default `f16` and `q4_0` saves 71.9 %. llama-server accepts more types (such as `q4_1`, `q5_0`, `q5_1` and `iq4_nl`), but `KV_CACHE_TYPE` only knows `f16`, `q8_0` and `q4_0`. |
| `--ctx-size 4096` | Enough for the default `topK` of 3 and the default chunk size of 1000 characters. The app sends up to `MAX_CONTEXT_CHARS` of retrieved text (12,000 characters, about 3,000 tokens, by default), plus the rules, the question and the answer, so if you retrieve more or larger chunks, raise this value or lower `MAX_CONTEXT_CHARS`. The app reports an HTTP 400 from llama-server as "The llama.cpp server rejected the request...", which can mean the prompt is longer than the context size. |
| `--host 0.0.0.0` | Needed on Linux for Docker; see step 4. |
| `--port 8080` | Matches `LLAMACPP_HOST`. Pass it explicitly: the default port is not the same in every llama.cpp version. |

A quantized V cache needs flash attention. Recent llama.cpp builds default to `--flash-attn auto`, which turns it on where the model and backend support it. If the server stops with a flash attention error, try `--flash-attn on`; older builds use a bare `-fa` flag instead.

Check that it is up:

```bash
curl http://127.0.0.1:8080/health     # {"status": "ok"} once the model has loaded
```

When the model loads, llama-server's log reports the sizes of the K and V caches with their types (the wording differs between versions). That is a real number to compare with the panel's estimate.

#### 4. Reach the server from Docker

By default the app runs in a container and reaches the host through `host.docker.internal`, which `docker-compose.yml` maps to the host gateway. Compose takes the address from `DOCKER_LLAMACPP_HOST` (default `http://host.docker.internal:8080`), not from `LLAMACPP_HOST`.

- **Linux:** the container reaches the host over the Docker network, not over loopback, so a server bound to `127.0.0.1` is out of reach. Start llama-server with `--host 0.0.0.0`, as above.
- **Docker Desktop (Windows, macOS):** a server bound to the default `127.0.0.1` is normally reachable too, as it is for Ollama.

`--host 0.0.0.0` listens on every network interface, so anyone who can reach your machine can use the server. llama-server has no authentication unless you start it with `--api-key`, and this app does not send an API key, so do not use that option here. Restrict the port with a firewall if the machine is on a shared network.

#### 5. Select the backend

Click **llama.cpp** in the BACKEND row of the panel, or call the API:

```bash
curl -X POST http://localhost:3001/api/backend/config \
  -H "Content-Type: application/json" \
  -d '{"backend": "llamacpp"}'
```

The settings live in `.env`. The values below are the defaults except `KV_CACHE_TYPE`; change them if your server runs elsewhere.

```env
# App run directly (uvicorn)
LLAMACPP_HOST=http://127.0.0.1:8080
# App run with Docker Compose
DOCKER_LLAMACPP_HOST=http://host.docker.internal:8080
LLAMACPP_MODEL=gemma-3-12b
# Must match --cache-type-k and --cache-type-v
KV_CACHE_TYPE=q8_0
```

- Give the base URL only, without a trailing slash and without `/v1`. The app appends `/v1/chat/completions`.
- `LLAMACPP_MODEL` is sent as the `model` field of every request. For a llama-server started with a single model it is just a label.
- The health check (`GET /api/health`) does not look at llama-server. If it is down, asking a question returns an `error` event such as "No llama.cpp server at ...".
- Ollama must keep running with the embedding model, because embeddings always come from Ollama.

---

### The approaches compared

| | Panel profiles | Ollama `OLLAMA_KV_CACHE_TYPE` | llama-server `--cache-type-k/v` |
|---|---|---|---|
| Quantizes the KV cache | No | Yes | Yes |
| Where you set it | The panel, per request | Ollama's environment, at server start | The llama-server command line, at start |
| Scope | Chat requests sent to Ollama | Every model Ollama runs | The model that server loaded |
| Memory figure in the panel | Estimate from `KV_CACHE_TYPE`; the profile has no effect | Estimate from `KV_CACHE_TYPE`; set it to match | Estimate from `KV_CACHE_TYPE`; set it to match |
| Setup | None | Restart Ollama with two variables | Build llama.cpp, download a GGUF |
| Embeddings | Ollama | Ollama | Ollama (always) |

---

## API endpoints

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/api/turboquant/config` | Current profile: `{"enabled": false, "mode": "off"}` |
| `POST` | `/api/turboquant/config` | Set the profile with `enabled` (boolean) and `mode` (`"off"`, `"standard"` or `"aggressive"`). When `enabled` is false the mode becomes `off`. An unknown mode returns 422. |
| `GET` | `/api/turboquant/metrics` | `{"records": [...], "summary": {...}}`: the last 50 records and the per-profile averages |
| `GET` | `/api/backend/config` | The active backend plus the llama.cpp host and model |
| `POST` | `/api/backend/config` | Switch the backend: `{"backend": "ollama"}` or `{"backend": "llamacpp"}` |

```bash
# Turn the lab on with Profile B
curl -X POST http://localhost:3001/api/turboquant/config \
  -H "Content-Type: application/json" \
  -d '{"enabled": true, "mode": "aggressive"}'

# Check the current profile
curl http://localhost:3001/api/turboquant/config

# Last 50 records and the averages per profile
curl http://localhost:3001/api/turboquant/metrics
```

The [API reference](api.md) lists every field and error.
