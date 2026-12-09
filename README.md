# lattice-agent

lattice-agent is the agent harness for Lattice.
The harness runs the default [OpenHands](https://github.com/OpenHands/software-agent-sdk) agent on one task, or it starts a chat with the agent in [Agent Canvas](https://www.npmjs.com/package/@openhands/agent-canvas), the OpenHands web UI.
A self-hosted [Langfuse](https://github.com/langfuse/langfuse) records each run, and each turn of a chat, as one trace.

## How it works

```
lattice-agent ──OTLP/HTTP──> OTel Collector ──OTLP/HTTP + API keys──> Langfuse
 (OpenHands SDK)              127.0.0.1:4318                           127.0.0.1:3000
```

The OpenHands SDK writes OpenTelemetry spans through Laminar (`lmnr`).
The harness sends these spans to the collector in `deploy/`.
The collector removes the duplicate LiteLLM spans and the spans that are not part of agent work, maps the Laminar attributes to Langfuse attributes, and sends the result to Langfuse.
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
| Environment | The value of `LANGFUSE_TRACING_ENVIRONMENT`, or `default` |
| Agent observations | `lattice-agent` (the root) and `conversation` |
| Generation observations | Each LLM call, with model, messages, token usage and cost |
| Tool observations | Each tool call, with its input, output and `tool_call_id` |

### Chats

`lattice-agent canvas` starts Agent Canvas with the same OpenHands SDK as the CLI.
Agent Canvas runs an OpenHands agent server, and the agent server sends its spans to the collector.
The agent server also makes a span for each HTTP request and for each update that an ACP agent streams.
The collector drops these spans, because they are not part of a turn.

```
Browser ──> Agent Canvas ──> agent server ──OTLP/HTTP──> OTel Collector ──> Langfuse
            127.0.0.1:8100   (OpenHands SDK)
```

Each turn of a chat is one trace: the user message, the agent's work, and the reply.
A turn shows in Langfuse when the agent finishes the turn, so you do not have to close the chat.

| Langfuse field | Value in a chat |
| --- | --- |
| Session | The conversation ID. One chat is one session. |
| Trace | One turn |
| Root observation | `conversation`, with the user message as input and the agent's reply as output |
| User | The value of `--user-id` |
| Tags | `lattice-agent`, `chat` |
| Metadata | `harness_version`, `tenant`, `user` |
| Environment | The value of `LANGFUSE_TRACING_ENVIRONMENT`, or `default` |

An ACP agent, such as Claude Code, calls its LLM in its own process.
In a chat with an ACP agent, each turn has one generation, `acp.completion`.
The generation shows the model, the token usage and the cost that the ACP server reports.

## Data residency

No trace data leaves the machine that runs the stack.
These settings make sure of it:

- Langfuse runs on your infrastructure with `TELEMETRY_ENABLED=false`.
- The stack publishes its ports on `127.0.0.1` only.
- The harness refuses to start when `LMNR_PROJECT_API_KEY` or `LMNR_BASE_URL` is set, because these send traces to Laminar.
- The harness sets `LITELLM_LOCAL_MODEL_COST_MAP=True`, so LiteLLM reads its price table from the package and does not download it.
- `lattice-agent canvas` turns off the PostHog telemetry of Agent Canvas in the UI, the agent server and the automation service.
  Agent Canvas can still show its consent banner for usage data, and it sends no usage data for either answer.

The Agent Canvas UI loads its fonts from Google Fonts, so the browser sends that request.
The request contains no chat data.

The LLM calls go to the provider that `LLM_MODEL` and `LLM_BASE_URL` select.
In a chat, they go to the provider that you select in Agent Canvas.
Use a self-hosted model or a private endpoint if prompts must also stay on your infrastructure.

## Requirements

- Docker with Compose v2
- [uv](https://docs.astral.sh/uv/)
- OpenSSL, which `deploy/init-env.sh` uses to make secrets
- For chats: Node.js 22 or later, and git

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

## Install the command

Install `lattice-agent` as a uv tool, so that the command works in every folder.
Run this command in the repository folder.

```bash
uv tool install --editable . --constraints <(uv export --frozen --no-dev --no-emit-project --no-hashes --quiet)
```

- The tool gets the dependency versions in `uv.lock`, so it runs the same OpenHands SDK as the tests.
- With `--editable`, the tool runs the code in this folder, so `git pull` also updates the command.
- After a pull that changes `uv.lock`, run the install command again.
- uv puts the command in `~/.local/bin`. If your shell does not find the command, run `uv tool update-shell`.

`uv sync` alone installs the command only in `.venv`.
Then `uv run lattice-agent` works only in the repository folder, and a plain `lattice-agent` gives "command not found".

## Run a task

Set the LLM and the collector endpoint.

```bash
export LLM_MODEL=openai/gpt-4o-mini
export LLM_API_KEY=...
export OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318
```

Run the agent.

```bash
lattice-agent run "Add a README to this project." --workspace ~/code/demo --user-id andy
```

The agent stops after 500 steps, the OpenHands limit. Each step is one LLM call.
To set a different limit, use `--max-steps`.

## Use MCP servers

`lattice-agent run --mcp-config mcp.json` gives the agent the MCP servers of a config file.
`--mcp-mode` selects how the agent reaches the servers.

| `--mcp-mode` | How the agent reaches the servers |
| --- | --- |
| `mcpfs` (default) | [mcpfs](https://github.com/andyqioe/mcpfs) mounts the servers as files. The agent finds and runs the tools with its terminal. |
| `native` | The agent connects to the servers as an MCP client. Every LLM request lists all the tools of all the servers. With more than one server, each tool name starts with the server name: `SERVER_TOOL`. |

Write the servers to a JSON file, in the `mcpServers` format of other MCP clients.

```json
{
  "mcpServers": {
    "dummy": {"command": ".venv/bin/python", "args": ["tests/mcpfs/dummy_server.py"]},
    "docs": {"url": "https://developers.openai.com/mcp", "timeout_s": 30}
  }
}
```

| Key | Meaning |
| --- | --- |
| `command`, `args` | A local server. mcpfs starts it and talks to it on stdio. |
| `url` | A Streamable HTTP server |
| `timeout_s` | The time limit of a tool call or a resource read, in seconds. The default is 5. |

Run the agent with the file.

```bash
lattice-agent run "Add 2 and 3 with the MCP tools." --mcp-config mcp.json --mcp-mode native
```

In native mode, OpenHands starts the servers before the first step, and it stops them after the run.

### Mount MCP servers with mcpfs

In mcpfs mode, each MCP tool is a command that the agent runs in its terminal.
The harness mounts the servers before the agent starts, and it unmounts them after the agent stops.
It also unmounts them when Ctrl-C, SIGTERM, or SIGKILL stops the run.

mcpfs needs Linux with FUSE 3 (`fusermount3`), and the harness needs `setpriv` from util-linux 2.33 or later.
Build mcpfs from the branch `integrate/partial-mount-and-timeouts`, and add its binaries to `PATH`.

```bash
git clone -b integrate/partial-mount-and-timeouts https://github.com/andyqioe/mcpfs
cargo build --manifest-path mcpfs/Cargo.toml --workspace --locked --release
export PATH="$PWD/mcpfs/target/release:$PATH"
```

```bash
lattice-agent run "Add 2 and 3 with the MCP tools." --mcp-config mcp.json --mcp-mount /tmp/mcp
```

- The mount is at `--mcp-mount`. Without `--mcp-mount`, the mount is in a new temporary directory.
- The system prompt tells the agent where the mount is, and how to find, read and run the tools.
- `--mcp-search` selects the tool search that the system prompt names.
  `literal` (the default) lists the tools whose name or description holds the words.
  `semantic` ranks the tools by meaning with a local embedding model, and shows the best 3.
  The semantic search needs `MCPFS_SEMANTIC_PYTHON` and `MCPFS_SEMANTIC_MODEL` in the environment of the run (see the mcpfs README).
- `--mcp-search` and `--mcp-mount` work only in mcpfs mode.
- Each server has a directory, `SERVER/tools`. The directory `tools` holds the tools of all the servers. When two servers have a tool with the same name, the name in `tools` starts with the server name: `tools/SERVER:NAME`.
- mcpfs logs to stderr each server that started, each server that failed and why, and the mount point when the mount is ready.
- When a server does not start, the other servers stay mounted, and `SERVER/error.txt` tells why. When no server starts, the command exits with code 2 and does not start the agent. The error names the servers.
- The harness stops mcpfs with SIGTERM, and mcpfs then unmounts and stops its servers. mcpfs gets SIGTERM also when the harness dies, for example from SIGKILL, because the harness starts it with `setpriv --pdeathsig TERM`.
- If mcpfs itself gets SIGKILL during a run, the mount stays as a dead mount until the run ends. Then the harness removes it.
- `lattice-agent canvas` does not mount MCP servers.

## Chat with the agent

Start the stack first.
Then start Agent Canvas.

```bash
lattice-agent canvas --user-id andy
```

Open http://localhost:8100.
On the first start, Agent Canvas asks for the LLM: select a provider and a model, or enter a LiteLLM model name and a base URL on the Advanced tab.
Press Ctrl-C to stop Agent Canvas and its agent server.

| Option | Default | Meaning |
| --- | --- | --- |
| `--user-id` | Your OS user name | The user to record on the traces |
| `--tenant` | `local` | The tenant to record in the trace metadata |
| `--port` | `8100` | The port of the Agent Canvas UI |

The command runs Agent Canvas 1.50.0 with these settings:

- The agent server runs from the OpenHands SDK that lattice-agent installs.
  For a git install of the SDK, the command downloads that commit to `~/.cache/lattice-agent/software-agent-sdk` on the first start.
- Agent Canvas keeps its settings and chats in `~/.lattice-agent/canvas`, apart from `~/.openhands`.
  So it does not change an Agent Canvas that you start with `npx @openhands/agent-canvas`.
- Agent Canvas uses ports 8100, 18100 and 18101, so it can run next to an Agent Canvas on the default ports.
- The traces go to `http://127.0.0.1:4318`, unless an `OTEL_EXPORTER_OTLP_*` variable selects a different collector.
  The command stops when no collector answers there.

## Configuration

| Variable | Required | Meaning |
| --- | --- | --- |
| `LLM_MODEL` | Yes | The [LiteLLM model name](https://docs.litellm.ai/docs/providers), for example `openai/gpt-4o-mini` |
| `LLM_API_KEY` | No | The API key of the LLM provider |
| `LLM_BASE_URL` | No | The base URL of an OpenAI-compatible endpoint |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | No | The OTLP/HTTP address of the collector. Tracing is off when no OTLP endpoint is set. |
| `LANGFUSE_TRACING_ENVIRONMENT` | No | The [Langfuse environment](https://langfuse.com/docs/observability/features/environments) of the traces, for example `staging`. Use at most 40 lowercase letters, digits, `-` and `_`. Langfuse uses `default` when the variable is not set. |

The harness uses OTLP over HTTP (`http/protobuf`) unless `OTEL_EXPORTER_OTLP_PROTOCOL` selects a different protocol.
`OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` and `OTEL_ENDPOINT` also turn on tracing.

The collector reads the Langfuse keys from `LANGFUSE_INIT_PROJECT_PUBLIC_KEY` and `LANGFUSE_INIT_PROJECT_SECRET_KEY` in `deploy/.env`.
To send traces to a different Langfuse, change the exporter endpoint in `deploy/otel-collector.yaml` and set the keys of that project.

## Output

The harness writes the outcome of the run to stdout as one JSON object.

```json
{
  "conversation_id": "5430afe8-5071-4470-b77d-11c1150cd2bc",
  "status": "finished",
  "answer": "...",
  "usage": {
    "llm_calls": 4,
    "input_tokens": 61234,
    "cache_read_tokens": 45012,
    "cache_write_tokens": 15890,
    "output_tokens": 812,
    "cost_usd": 0.0731
  },
  "commands": [
    {"line": "/tmp/mcp/search --tools add", "output": "tools/add\n"},
    {"line": "/tmp/mcp/tools/add --first 2 --second 3", "output": "{\"result\": 5}\n"}
  ]
}
```

| Field | Meaning |
| --- | --- |
| `status` | `finished`, or why the agent stopped: `error` (for example at `--max-steps`) or `stuck` |
| `answer` | The last message of the agent |
| `usage` | The LLM calls of the run and their tokens. `input_tokens` counts all prompt tokens, also the tokens that were read from or written to the prompt cache. `cost_usd` is the cost that the provider reports, or that LiteLLM calculates from its price list. It is 0 when neither knows the price of the model. |
| `commands` | The terminal commands of the agent, in order. `line` is the command, and `output` is the output that the agent saw. `output` is empty when the run stopped before the command ended. |

The agent progress and the logs go to stderr.
The exit code tells the result.

| Exit code | Meaning |
| --- | --- |
| 0 | The agent finished the task. |
| 1 | The agent stopped before it finished, for example because of an error or the step limit. |
| 2 | The settings are not correct. The harness did not start the agent. |

`lattice-agent canvas` also exits with 2 when it cannot start Agent Canvas.

## Tests

The end-to-end tests need the stack.
Each test reads the traces back from the Langfuse API.

- One test runs the CLI with a mock LLM.
- Two tests start the agent server with the environment of `lattice-agent canvas` and chat with it, as the Agent Canvas UI does.
  One chat uses the OpenHands agent with a mock LLM.
  The other chat uses an ACP agent with a fake ACP server, as a chat with Claude Code does.
- One test sends spans to the collector and checks which spans the collector drops.

The MCP tests in `tests/mcpfs` do not need the stack.
They use `tests/mcpfs/dummy_server.py`, an MCP server with 50 tools, and they run the CLI with a mock LLM.
The tests that mount need Linux with FUSE 3 and `mcpfs-fusefs` on `PATH`. Without these, for example on macOS, these tests skip.
The tests of the native mode need no FUSE.

```bash
uv run pytest tests/mcpfs -rs
```

The tests in `tests/evals` check the tool retrieval eval in `evals/retrieval`.
Its [README](evals/retrieval/README.md) tells how to run the eval.

The tests set `LANGFUSE_TRACING_ENVIRONMENT` to `e2e`, so Langfuse files the test traces under the environment `e2e`.
To hide the test traces in Langfuse, clear `e2e` in the Environment filter.

```bash
uv run pytest
```

Run the checks before each commit.

```bash
uv run ruff check . && uv run ruff format --check . && uv run pyright
```
