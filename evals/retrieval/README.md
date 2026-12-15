# Tool retrieval eval

This eval measures how often the agent calls the correct tool out of 50 real MCP tools, and what that costs, in three arms:

| Arm | What the model sees | How the agent finds the tool |
| --- | --- | --- |
| `native` | All 50 tool definitions in every LLM request | It picks from the tool list in its prompt |
| `literal` | The mcpfs mount hint, which names `search --tools WORDS` | `ls`, `grep`, the literal search, and `NAME --help` in its terminal |
| `semantic` | The mount hint, which names `search --semantic --tools 'WHAT YOU NEED'` | The E5 ranker of mcpfs gives 3 candidates, then the agent reads their `--help` |

All arms use the same agent, the same requests, and the same mock servers.
The mock servers log each tool call, and one scorer reads that log for every arm.
The design is in the Claude Doc [Tool retrieval eval: mcpfs vs the MCP endpoint](https://claude.ai/artifact/KDFq1v4kvHBK2JopspBjNa).

## Files

| File | What it is |
| --- | --- |
| `selection.json` | The 50 tools, and the pinned PyPI package of each server, with its SHA-256 |
| `build_catalog.py` | Downloads the pinned wheels, reads the descriptions from the source code, and writes `catalog.json`, `SOURCES.md`, and `licenses/` |
| `catalog.json` | The 50 tools: real name, real description of 200 to 300 words, an empty input schema, and the source |
| `similarity.py`, `similarity.md` | The TF-IDF similarity of each pair of tools, and the tier of each tool |
| `mock_server.py` | An MCP server that serves the catalog tools of one server, and logs each call |
| `queries.json`, `queries.py` | The 132 requests, their labels, and the rules that the tests check |
| `run.py` | Runs the episodes, and writes one result line for each |
| `score.py` | Reads the results, and writes the report |

## Catalog

The catalog has 50 tools from 17 MCP server packages on PyPI: 13 AWS Labs servers, Google Workspace, Atlassian, ElevenLabs, and MiniMax.
Each tool keeps its real name, and its description as the source code of the package has it, byte for byte.
No server code runs.
Every tool has the input schema `{"type": "object", "properties": {}, "additionalProperties": false}`, because the eval tests the choice of the tool, not the arguments.
`SOURCES.md` gives the package, version, file, and line of each tool.

```bash
uv run python -m evals.retrieval.build_catalog
uv run python -m evals.retrieval.similarity
```

The first command downloads the pinned wheels from PyPI, checks their SHA-256, and writes the same files again.
The second command writes `similarity.md`.

Each tool gets a tier from the TF-IDF score of its nearest neighbor: 20 near-duplicate tools (0.30 or more), 18 related tools (0.15 to 0.30), and 12 isolated tools (under 0.15).
The scores of the 1,225 pairs go from 0.0029 to 0.581, with a median of 0.033.

The 13 Workspace tools come from workspace-mcp 2.10.0, which runs on FastMCP 4.1.2 or later.
When the real server runs, FastMCP shows the model only the docstring text before its `Args` section (16 to 185 words for these tools), and it puts the argument text in the input schema.
The catalog keeps the whole docstring, as the mcpfs semantic search prototype does, so every tool has 200 to 300 words and the same empty schema.

## Requests

`queries.json` has the format of the mcpfs semantic search prototype, so `examples/semantic-search/evaluate.py` of mcpfs can read it.
Each request has an id, a group, the query, a label (`expected`), and decoys.
The label is the one tool that can do the request, or `null` when no catalog tool can do it.
The decoys are the tools that are easy to confuse with the label.

| Group | Requests | Rule |
| --- | ---: | --- |
| `verbatim` | 10 | Copies a phrase of the label description |
| `close` | 38 | A paraphrase that shares some words with the label |
| `indirect` | 32 | Tells the need, not the operation |
| `zero_overlap` | 22 | Shares no content word with the label name and description |
| `unrelated` | 15 | Outside every domain of the catalog |
| `out_of_catalog` | 15 | A near miss: a sibling of a catalog tool would do it, but no catalog tool can |

102 requests have a label, and 30 have no tool.
Each tool is the label of 2 or 3 requests.
The design planned 130 requests, 100 with a label.
The 22 prototype requests stay, with their ids, and two prototype tools already had 3 requests each, so the suite has 2 more.

`tests/evals/test_queries.py` checks the rules: unique ids, the group sizes, known tools, labels that agree with the group, verbatim phrases, and no shared content word in `zero_overlap` requests.
A person must check that exactly one tool fits each request with a label, and that no tool fits the others.
This review can come before or after the runs.
Each result keeps the SHA-256 of the id and the query text of each request, because an episode depends on nothing else in `queries.json`.
`score.py` refuses results of other ids or query texts.
A fix to a label, a decoy, or a group needs no new run: run `score.py` again.

## Run the agent

The runner needs:

- `LLM_MODEL`, and the other LLM settings of [Configuration](../../README.md#configuration). The runner gives its environment to `lattice-agent run`.
- For the `literal` and `semantic` arms: Linux with FUSE 3, and `mcpfs-fusefs` of the mcpfs branch `integrate/partial-mount-and-timeouts` on `PATH`.
- For the `semantic` arm: `MCPFS_SEMANTIC_MODEL`, and `MCPFS_SEMANTIC_PYTHON` if `python3` does not have the packages. The mcpfs file `examples/semantic-search/README.md` tells how to get the E5 model.

Run the pilot first: 30 requests chosen at random, 3 arms, 1 repeat.

```bash
uv run python -m evals.retrieval.run --results results/pilot.jsonl --sample 30 --max-cost-usd 30
uv run python -m evals.retrieval.score --results results/pilot.jsonl --output results/pilot.md
```

Then the full run: all requests, 3 arms, 3 repeats.

```bash
uv run python -m evals.retrieval.run --results results/full.jsonl --repeats 3 --max-cost-usd 400
```

Each episode runs one request in one arm, with a new workspace, new mock servers, a new call log, and in the mcpfs arms a new mount.
The task is the request, a blank line, and the same line in every arm:

> Use the MCP tools to do this. If a detail is missing, assume a plausible value. If no tool can do it, say so and stop.

An episode stops after 15 LLM calls (`--max-steps`) or 300 s (`--timeout-s`).
The runner keeps the arms of a request together, in a seeded random order, so that a change at the LLM provider affects all the arms.
It runs 8 episodes at the same time (`--workers`).

The runner adds each result to the results file when the episode ends.
Run the same command again to resume: the runner runs only the episodes that have no result, or whose last result is a crash.
It refuses a results file whose episodes have other settings, for example another model or other queries.
It starts no new episode after the results cost more than `--max-cost-usd`, so the total can pass the cap by the cost of the episodes that are running.
The cost comes from LiteLLM. If LiteLLM has no price for the model, the runner starts no new episode after the first result, and tells why.

A result has the end of the episode, the tool calls of the call log, and the outcome of `lattice-agent run`: the status, the answer, the token usage and cost, and each terminal command with its output.

| End | Meaning |
| --- | --- |
| `finished` | The agent finished. |
| `stopped` | The agent stopped before it finished, for example at the step limit. |
| `timeout` | The runner stopped the agent at the time limit. The result has the calls, but no outcome, because `lattice-agent run` prints the outcome only at the end. |
| `crashed` | `lattice-agent run` printed no outcome, for example after an LLM error. The scorer leaves the episode out, and a resume runs it again. |

## Read the report

`score.py` uses the last result of each episode.
A request counts once in each arm: its value is the mean over its repeats.
Each metric has a 95% interval from a bootstrap over requests.
The differences between arms come from a paired bootstrap over the requests that both arms ran.

| Metric | Definition |
| --- | --- |
| correct | The first call is the label, or a request with no tool ends with no call |
| first-call accuracy (primary) | The first call is the label |
| success | The label is called at least once |
| no-call rate | A request with a label ends with no call |
| decoy confusion | The first call is a decoy of the request |
| wrong calls | Calls to tools that are not the label, per episode |
| abstention accuracy | A request with no tool ends with no call |
| searched | The agent ran the search of the mount (mcpfs arms) |
| search showed the label | A search output that the agent saw lists the label (mcpfs arms) |
| LLM calls, tokens, cost, wall time | From the outcome, per episode |

The decision rule of the design: mcpfs semantic search is not worse than native MCP if the lower end of the 95% interval of (semantic minus native) first-call accuracy is above -0.05.
The report also gives the results by group and by tier, the most frequent wrong first calls, and the episodes whose commands name the eval directory.

## Level 1: search without an LLM

`examples/semantic-search/evaluate.py` of mcpfs runs the requests through the search of a mount, with no LLM.
Mount the whole catalog with one mock server.
The command runs in the foreground.

```bash
mkdir -p /tmp/catalog
mcpfs-fusefs mount stdio:// /tmp/catalog -- \
  "$PWD/.venv/bin/python" "$PWD/evals/retrieval/mock_server.py" --call-log /tmp/calls.jsonl
```

In a second terminal, in the same directory, run the requests, and then unmount.
The example has mcpfs next to lattice-agent.

```bash
python3 ../mcpfs/examples/semantic-search/evaluate.py /tmp/catalog \
  --tools evals/retrieval/catalog.json --queries evals/retrieval/queries.json \
  --methods literal bm25 semantic --output /tmp/level1.json
fusermount3 -u -- /tmp/catalog
```

Results on 2026-12-15, with the E5 ranker (`--methods literal bm25 semantic`):

| Requests | Count | Literal first / top 3 | BM25 first / top 3 | Semantic first / top 3 |
| --- | ---: | ---: | ---: | ---: |
| All with a label | 102 | 10 / 10 | 64 / 78 | 65 / 85 |
| `verbatim` | 10 | 10 / 10 | 10 / 10 | 9 / 10 |
| `close` | 38 | 0 / 0 | 36 / 38 | 32 / 38 |
| `indirect` | 32 | 0 / 0 | 18 / 30 | 20 / 27 |
| `zero_overlap` | 22 | 0 / 0 | 0 / 0 | 4 / 10 |

Of the 30 requests with no tool, literal search returned a tool for 0, BM25 for 29, and semantic search for 30.
Semantic search has no score cutoff by default, so it always returns its nearest tools.
Literal search matches the whole request as one substring, so it finds only the verbatim requests.
In the agent runs, the agent chooses its own search words.

## Limits

- The eval tests the choice of the tool, not the arguments.
- A timeout has no token usage, so the cost cap does not count it.
- The `semantic` arm, and the E5 similarity of the catalog, need the E5 model files. The download needs huggingface.co and the host that it redirects to (`us.aws.cdn.hf.co` on 2026-12-15).
- mcpfs reads `--server` in the arguments of a server as the start of the next server, so the mock server option is `--catalog-server`.
