# One agent shape for georest and geeViz, and a chat CLI for both

Date: 2026-12-22. Status: approved in conversation, awaiting doc review.

## Intent

Two MCP servers have grown apart. The geeViz server (`geeViz/mcp/server.py`)
gives an agent a full working loop: find data, inspect it, look up code, run
code, map it, preview outputs, load skills. The georest server
(`georest/mcp/server.py`) is a list of one-source query tools plus
`load_skill`: no metadata inspection, no map, no output preview.

The user wants both servers to read the same way to an agent, so skills and
instructions carry from one to the other, and wants a local chat CLI,
installable from GitHub or PyPI as part of georest and geeViz, that gives a
person what the geeViz agent web app gives them: chat, the tools, maps,
outputs. It runs on the user's own machine with their own credentials and
whatever chat model they choose.

## Goals

- Both servers expose the same agent loop under the same tool names:
  discover, inspect, (geeViz only) run code, map, preview, skills, environment.
- georest's `inspect_asset` gives an agent everything there is to know about
  a non-Earth Engine dataset, as geeViz's does for an Earth Engine asset.
- georest gets map tools driven by reference (add a search result or URL), a
  check, a preview and a static export, with no `run_code`.
- `georest chat` and `geeviz chat`: one chat loop, written once in georest,
  extended by geeViz.
- A sign-in flow that sets up everything the MCP servers and the chosen chat
  model need, once, and reports what works.
- Full help on every command, and "did you mean" suggestions wherever a
  person types a name.

## Non-goals

- No `run_code` in georest (approach B, rejected: it would copy geeViz's
  sandbox and its security surface for a server that is mostly discovery).
- No hosted or remote mode: the CLI never talks to the deployed agent, has no
  tenants, no CDU billing, no Stripe, no admin.
- No full-screen terminal UI (Textual and the like). A line-oriented REPL,
  like Claude Code and Gemini CLI.
- No changes to the geeViz agent web app beyond attaching the georest MCP
  server to its tenants (Phase 1, below).

## Anti-goals (failure even if it works)

- A model API key or Google token readable from inside `run_code`, written to
  a log, a prompt, or a saved session.
- A second copy of the chat loop: `geeviz chat` must reuse georest's.
- georest gaining a hard Earth Engine or ADK dependency. Chat dependencies
  are an optional extra; Earth Engine stays in geeViz.
- Truncated tool output. The workspace rule stands: no `[:N]` caps; narrow
  the query instead.

## Approaches considered

| | Where the chat loop lives | Trade-off |
|---|---|---|
| **A (chosen)** | georest (`georest[chat]`), geeViz extends it (`geeViz[chat]`) | Written once; works without Earth Engine; mirrors the shared-core MCP design. Ties the CLI's release to georest's. |
| B | geeViz only | Simpler, but people without Earth Engine cannot use it and georest's MCP has no front end. |
| C | A separate `geeviz-cli` repo | Clean release, but a sixth repo versioned against two libraries that change weekly. |

For georest's map: **tool-driven (chosen)** over a georest `run_code`, for the
reason under Non-goals.

The CLI does **not** import `geeViz_agent`: that package is the web product
(FastAPI, tenants, billing). The CLI builds its own small ADK agent from the
parts that carry over: the MCP servers, their instructions and skills, ADK's
runner and a local SQLite session store.

---

## Phase 1: the common MCP shape

### The tool set

| Step | Tool | georest | geeViz |
|---|---|---|---|
| Discover | `search_datasets(query, source="all", bbox=None, datetime=None, max_results=50)` | new: wraps `georest.discover.search`; `source` is one of georest's source kinds or `all` | exists (Earth Engine, community, BigQuery); gains `source="georest"` and includes georest results under `all` |
| Inspect | `inspect_asset(asset_id)` | new (below) | exists; any id that is not an Earth Engine id is handed to georest's implementation |
| Look up code | `search_codebase(query, name, module)` | new, on a shared indexer (below) | exists; switches to the shared indexer |
| Run code | `run_code` | none | unchanged |
| Map | `map_control(action, ...)` | new (below) | exists; gains the `add` action for non-Earth Engine sources by reference |
| Preview | `view_output(filename)` | new | exists; extended to tables and text (below) |
| Skills | `load_skill(name)` | exists | lists georest's skills as well as its own |
| Environment | `env_info(action)` | new: `version`, `credentials` | exists; gains `credentials` |

georest's one-source tools (FIA, LCMS, water, EDW, STAC, Source Cooperative,
ScienceBase, earthquakes, elevation, portal, feature service) stay: they are
the query layer under discovery.

### `inspect_asset` in georest

Accepts anything `search_datasets` returns, or a raw reference:

- a search result row, or `catalog/collection/item` for STAC;
- a URL or local path to a COG, GeoTIFF, Zarr, GeoParquet, GeoJSON,
  FlatGeobuf, LAZ/COPC or PMTiles file;
- an Esri service or layer URL, or a portal item id;
- a Source Cooperative path.

Returns JSON, every field present when known:

- **identity:** title, source, license, citation, links;
- **space:** extent in lon/lat, native CRS, resolution;
- **time:** temporal coverage;
- **raster:** bands with dtype, nodata, scale/offset, units, and classes
  (value, name, color);
- **vector:** fields with types, the distinct values of low-cardinality
  fields, feature count;
- **multi-asset items:** assets with keys, media types and `opens_as`;
- `how_to_use`: the exact `map_control(action="add", ...)` call and the
  Python call (`open_asset`, `open_cog`, ...) that reads it.

Built from what exists: `COGSource.describe()`, `stac.assets`, Esri service
JSON, the vector readers. A reference georest cannot open returns an error
naming the formats it can, with a "did you mean" when the reference is close
to a known catalog or collection.

### `map_control` in georest

One georest `Map` per MCP session, in the server process.

| action | does |
|---|---|
| `add` | `source` (a search row, id or URL), optional `viz`, `name`, `visible`; calls `Map.addLayer` |
| `layers` | lists layers, visibility, viz |
| `clear` | removes all layers |
| `check` | opens each layer and reads one tile at the current view through the view server; reports per layer pass, fail (with the error) or blank (no data in view) |
| `preview` | renders each layer's tiles at the current view to PNGs in the output folder, for `view_output` |
| `export` | `check`, then `Map.export_html` to the output folder with baked tiles (the GSL about-page map is the reference), returns the path |
| `view` | `check`, then opens the map through the local geoView server and returns the URL |

`center` and `zoom` arguments set the view for `check` and `preview`, as
geeViz's `preview` does.

### `view_output`

- **Images** (PNG, JPEG, GIF, WebP): returned inline, as geeViz does now.
- **Tables** (CSV, Parquet): returned whole, as JSON rows, with column types.
- **JSON and text:** returned whole.
- **HTML:** its title plus a PNG screenshot when Playwright is installed,
  otherwise the path and a note that a screenshot needs Playwright.

### Shared code

The parts both servers need move into a new georest module,
`georest.agentkit`:

- the AST module indexer (today `_ast_extract_members` and friends in
  geeViz's server);
- non-Earth Engine `inspect_asset`;
- `view_output`;
- the skills merge;
- credential reporting for `env_info`.

geeViz's server imports these. georest does not import geeViz.

### The agent web app

The askterra tenant (and any tenant using the geeViz MCP) gains the georest
MCP server as a second stdio server in `tenant.yaml`. Then geeViz drops its
duplicates: `search_fia`, `fia_estimate`, `lcms_summary`. Both changes ship
in the same release. Otherwise the web agent loses FIA and LCMS.

---

## Phase 2: the chat CLI

### Packaging

- **georest:**
  - `georest[chat]` adds `google-adk`, `litellm`, `rich`, `prompt_toolkit`
    and `keyring`.
  - Entry points: `georest chat`, `georest login`, `georest logout` and
    `georest auth`.
  - A new `georest` console script is the umbrella command. The existing
    `georest-login` (ArcGIS) and `georest-mcp` keep working unchanged.
- **geeViz:**
  - `geeViz[chat]` requires `georest[chat]`.
  - Its console script `geeviz` has the same subcommands. It attaches the
    geeViz MCP server as well as georest's and makes the Earth Engine step of
    `login` required.
- **Python version:** if ADK needs a newer Python than georest's floor
  (3.9), the `chat` extra states its own floor. The rest of georest is
  unaffected.

### The loop

- An ADK `LlmAgent` whose instruction is:
  - the attached MCP servers' own instructions, which carry the skills
    index;
  - a short CLI preamble: outputs open locally, the user is at a terminal.
- **Tools:** one `McpToolset` per attached server, each run over stdio as a
  subprocess.
- **Sessions:** ADK's database session service on SQLite in the user data
  directory (`platformdirs`). Conversation compaction is on, as in the web
  agent.
- **Display:**
  - streamed text, rendered as Markdown with `rich`;
  - tool calls shown as one collapsed line each (name, key arguments,
    ok/error), expandable with `/show <n>`;
  - code shown with syntax highlighting.
- **Cancel:** Ctrl+C cancels the running turn, and a second Ctrl+C at the
  prompt exits.
- **Outputs:**
  - files the tools write land in a per-session output folder;
  - when an image or table appears, the CLI prints its path and a small
    preview: a table's header and shape (the whole table is in the file),
    and for an image, its dimensions;
  - `map_control` view and export results open in the browser on
    `/map`, or automatically with `--open-maps`.

### Approvals

Read-only tools run without asking. These ask first, showing what they will
do:

- `run_code`, with the code shown;
- any `map_control` action that opens a browser;
- `manage_asset`.

The answer is `y`, `n` or `a` (always, for this tool, this session).
`--approve auto` skips asking. This is the designer's call; tell the user.

### Commands and flags

`georest chat [--model M] [--resume [ID]] [--approve ask|auto] [--open-maps]
[--no-geeviz] [-p PROMPT]`: `-p` runs one prompt non-interactively and prints
the answer (for scripts), as `claude -p` does.

| In-chat command | does |
|---|---|
| `/help [command]` | the command list, or one command's full help |
| `/model [name]` | show or switch the chat model |
| `/login [target]`, `/auth` | as the shell commands, without leaving |
| `/skills`, `/skill <name>` | list skills; load one into the conversation |
| `/tools` | list the attached tools by server |
| `/map` | open the current map |
| `/outputs` | list this session's output files |
| `/save [path]` | save the session's code as a script (geeViz's `save_session`) |
| `/sessions`, `/resume <id>` | list and reopen past sessions |
| `/clear` | start a new session |
| `/show <n>` | expand tool call n |
| `/exit` | quit |

### Sign-in

| Piece | Needed by | How |
|---|---|---|
| Chat model | both | **Gemini:** AI Studio key. **Vertex AI:** Google sign-in and project. **Claude:** Anthropic key. **OpenAI:** OpenAI key. **Local:** Ollama or LM Studio URL, no key. Other than Gemini, models go through ADK's LiteLLM wrapper. |
| Google account | `geeviz chat` (required); Vertex, BigQuery, GCS for both | geeViz's `robust_init` browser flow, with cloud-platform scope, so one sign-in covers Earth Engine, Vertex, BigQuery and GCS. Project saved as `GEE_PROJECT`. No eeAuth proxy. |
| ArcGIS | secured Esri services (optional) | the existing `georest.esri.auth.login` |
| Earthdata, USGS | NASA and USGS sources (optional) | pasted: `EARTHDATA_TOKEN`, `USGS_API_KEY` |
| Basemap key | geoView (optional) | `GOOGLE_MAPS_API_KEY`; the built-in key otherwise |
| S3, Azure | the cloud-storage bridge (optional) | their standard profiles and variables, read, not re-implemented |

- **Commands:**
  - `georest login` walks through every piece, showing current state, and
    changes only what the user picks.
  - `georest login <target>` does one piece. Targets: `model`, `google`,
    `esri`, `earthdata`, `usgs` and `maps`.
  - `georest logout [target]` removes saved credentials.
  - `georest auth status` tests each credential with a cheap call (a model
    "ping", `ee.data.getAssetRoots` or similar, an Esri portal self call)
    and prints which tools each makes available.
- **First run:** `georest chat` with no model configured starts
  `georest login model`. `geeviz chat` with no Earth Engine also starts
  `login google`.
- **Storage:**
  - secrets in the OS keychain (`keyring`);
  - everything else in `config.toml` in the user config directory.
- **Precedence:** environment variable, then keychain or config, then
  nothing.
- **Headless:** with no keychain or browser, environment variables and
  `GOOGLE_APPLICATION_CREDENTIALS` (a service account) work with no prompts.
  Earth Engine falls back to its copy-a-code sign-in.
- **Isolation:**
  - Each MCP subprocess's environment is built from scratch. It gets the
    data credentials its tools need and never a model API key.
  - The CLI's own logs, saved sessions and error output pass through a
    redactor that masks every stored secret value.

### Help and "did you mean"

- **Full help** for `--help` on the umbrella command and on every
  subcommand. It covers:
  - what the command does, in a sentence;
  - every flag, with its default and the environment variable that sets it;
  - two or three real examples;
  - exit codes.

  `georest help <command>` and in-chat `/help <command>` print the same
  text, from one source.
- **"Did you mean"** appears wherever a person types a name:
  - subcommands, flags, slash commands and login targets;
  - model names, skill names and session ids.

  It uses `difflib.get_close_matches` against the known names, offering up
  to three, and never auto-runs a guess:

  ```
  $ georest chta
  georest: unknown command "chta". Did you mean "chat"?
  ```

  An unknown flag lists the close flags. An unknown slash command does the
  same and suggests `/help`.
- **Server tools:** `load_skill` and `inspect_asset` in both servers return
  the same suggestions when a name is close to a real one. The agent sees
  them too.

---

## Testing

- **Phase 1:**
  - unit tests for `inspect_asset` on one fixture of each format, run
    offline with local files;
  - `map_control` add, check, export on a local COG, with the export opened
    headless (as for the GSL map);
  - `view_output` per file type;
  - a test that both servers expose the common tool names;
  - in geeViz, a test that a non-Earth Engine id in `inspect_asset` reaches
    georest.
- **Phase 2:**
  - the loop driven with a scripted fake model (ADK accepts a custom model)
    over the real MCP servers: a turn calls a tool and prints;
  - an approval prompt blocks `run_code` until answered;
  - Ctrl+C cancels a turn;
  - `--resume` restores;
  - the redactor masks a planted key in logs and sessions;
  - an MCP subprocess's environment has no model key;
  - "did you mean" for each kind of name;
  - every subcommand's `--help` lists every flag.
- **One live smoke test** per model provider behind an opt-in marker.

## Left to the builder

- The exact layout of `georest.agentkit` and `georest.chat`.
- Rendering details (colors, spinner).
- Which cheap call proves each credential.
- How PMTiles and LAZ/COPC metadata are read: through existing georest
  readers where they exist, otherwise a minimal header read.
