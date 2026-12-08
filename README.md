# lattice-agent

lattice-agent is the agent harness for Lattice.
The harness runs the default [OpenHands](https://github.com/OpenHands/software-agent-sdk) agent on one task.
A self-hosted [Langfuse](https://github.com/langfuse/langfuse) records each run as one trace.

## How it works

```
lattice-agent ──OTLP/HTTP──> OTel Collector ──OTLP/HTTP + API keys──> Langfuse
 (OpenHands SDK)              127.0.0.1:4318                           127.0.0.1:3000
```

The OpenHands SDK writes OpenTelemetry spans through Laminar (`lmnr`).
The harness sends these spans to the collector in `deploy/`.
The collector removes the duplicate LiteLLM spans, maps the Laminar attributes to Langfuse attributes, and sends the result to Langfuse.
Only the collector holds the Langfuse API keys.
The agent process does not get the keys, so an agent sandbox cannot read them.

The harness adds a root span named `lattice-agent` to each run.
The root span has the task as input and the run outcome as output.
Langfuse shows each run like this:

| Langfuse field | Value |
| --- | --- |
| Session | The OpenHands conversation ID |
| User | The value of `--user-id` |
| Tags | `lattice-agent` |
| Metadata | `harness_version` |
| Agent observations | `lattice-agent` (the root) and `conversation` |
| Generation observations | Each LLM call, with model, messages, token usage and cost |
| Tool observations | Each tool call, with its input, output and `tool_call_id` |

## Data residency

No trace data leaves the machine that runs the stack.
These settings make sure of it:

- Langfuse runs on your infrastructure with `TELEMETRY_ENABLED=false`.
- The stack publishes its ports on `127.0.0.1` only.
- The harness refuses to start when `LMNR_PROJECT_API_KEY` or `LMNR_BASE_URL` is set, because these send traces to Laminar.
- The harness sets `LITELLM_LOCAL_MODEL_COST_MAP=True`, so LiteLLM reads its price table from the package and does not download it.

The LLM calls go to the provider that `LLM_MODEL` and `LLM_BASE_URL` select.
Use a self-hosted model or a private endpoint if prompts must also stay on your infrastructure.

## Requirements

- Docker with Compose v2
- [uv](https://docs.astral.sh/uv/)
- OpenSSL, which `deploy/init-env.sh` uses to make secrets

## Start the stack

Make the secrets file.
The script writes random secrets to `deploy/.env` and never overwrites the file.

```bash
deploy/init-env.sh
```

Start Langfuse and the collector.

```bash
docker compose -f deploy/compose.yaml up -d
```

On the first start, Langfuse makes the `lattice` organization, the `lattice-agent` project, the project API keys and an admin user.
To open the UI, go to http://localhost:3000.
The sign-in email is `admin@lattice.local`.
The password is the value of `LANGFUSE_INIT_USER_PASSWORD` in `deploy/.env`.

## Run a task

Install the harness.

```bash
uv sync
```

Set the LLM and the collector endpoint.

```bash
export LLM_MODEL=openai/gpt-4o-mini
export LLM_API_KEY=...
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
```

Run the agent.

```bash
uv run lattice-agent run "Add a README to this project." --workspace ~/code/demo --user-id andy
```

## Configuration

| Variable | Required | Meaning |
| --- | --- | --- |
| `LLM_MODEL` | Yes | The [LiteLLM model name](https://docs.litellm.ai/docs/providers), for example `openai/gpt-4o-mini` |
| `LLM_API_KEY` | No | The API key of the LLM provider |
| `LLM_BASE_URL` | No | The base URL of an OpenAI-compatible endpoint |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | No | The OTLP/HTTP address of the collector. Tracing is off when no OTLP endpoint is set. |

The harness uses OTLP over HTTP (`http/protobuf`) unless `OTEL_EXPORTER_OTLP_PROTOCOL` selects a different protocol.
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` and `OTEL_ENDPOINT` also turn on tracing.

The collector reads the Langfuse keys from `LANGFUSE_INIT_PROJECT_PUBLIC_KEY` and `LANGFUSE_INIT_PROJECT_SECRET_KEY` in `deploy/.env`.
To send traces to a different Langfuse, change the exporter endpoint in `deploy/otel-collector.yaml` and set the keys of that project.

## Output

The harness writes the outcome of the run to stdout as one JSON object.

```json
{"conversation_id": "5430afe8-5071-4470-b77d-11c1150cd2bc", "status": "finished", "answer": "..."}
```

The agent progress and the logs go to stderr.
The exit code tells the result.

| Exit code | Meaning |
| --- | --- |
| 0 | The agent finished the task. |
| 1 | The agent stopped before it finished, for example because of an error or the iteration limit. |
| 2 | The settings are not correct. The harness did not start the agent. |

## Tests

The end-to-end test needs the stack.
The test starts a mock LLM, runs the CLI, and reads the trace back from the Langfuse API.

```bash
uv run pytest
```

Run the checks before each commit.

```bash
uv run ruff check . && uv run ruff format --check . && uv run pyright
```
