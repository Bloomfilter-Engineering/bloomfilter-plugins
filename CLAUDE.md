# bloomfilter-plugins

Monorepo of Bloomfilter "agent-miner" plugins that capture agent activity from five
coding-assistant runtimes. Each runtime has **one cross-platform plugin** covering Windows, macOS,
Linux, and WSL. The `-windows` variants are deprecated and kept only so existing installs keep
working — never install one alongside its cross-platform replacement, or every event is captured
twice.

| Runtime | Cross-platform plugin (use this) | Deprecated |
| --- | --- | --- |
| Claude Code | `bloomfilter-agent-miner-claude-code` | `-claude-code-windows` |
| Codex | `agent-miner-codex` | `agent-miner-codex-windows` |
| Copilot (VS Code + CLI) | `bloomfilter-agent-miner-copilot` | — |
| Cursor | `bloomfilter-agent-miner-cursor` | `-cursor-windows` (and `-cursor-unified`, an alias) |
| Antigravity | `bloomfilter-agent-miner-antigravity` | — |

> **Install** is documented in `README.md` (Setup + Install Plugins, per runtime). This file
> covers **uninstalling** plugins during local testing — which the README does not.

## Uninstalling plugins (macOS & Windows)

CLI/marketplace commands (Claude Code, Codex) are identical on both OSes. Only the file-copy
runtime (Cursor local install) has OS-specific paths.

### Claude Code

Managed by the `claude` CLI (same command on macOS and Windows):

```bash
claude plugin uninstall bloomfilter-agent-miner-claude-code          # or ...-claude-code-windows
# optional: also drop the marketplace so it can't reinstall
claude plugin marketplace remove bloomfilter-plugins
```

`claude plugin disable <name>` turns it off without uninstalling. `claude plugin list` shows
what's installed. Restart Claude Code to apply.

### Codex

Managed by the `codex` CLI (same command on both OSes):

```bash
codex plugin remove agent-miner-codex                 # or agent-miner-codex-windows
# optional: also remove the local marketplace
codex plugin marketplace remove bloomfilter-plugins
```

Alternatively disable in `~/.codex/config.toml` (macOS/Linux) / `%USERPROFILE%\.codex\config.toml`
(Windows): set `[plugins."agent-miner-codex@bloomfilter-plugins"] enabled = false`. Restart Codex.

### Copilot (VS Code + CLI)

In VS Code, uninstall through the editor:

1. Extensions view (`Cmd+Shift+X` / `Ctrl+Shift+X`), search `@agentPlugins`, right-click the
   plugin → **Uninstall**.
2. Remove the marketplace entry from VS Code `settings.json` so it can't reinstall:
   `"chat.plugins.marketplaces": ["Bloomfilter-Engineering/bloomfilter-plugins"]` → delete it.

Same steps on macOS and Windows.

The Copilot CLI has its own commands (same on both OSes):

```bash
copilot plugin uninstall bloomfilter-agent-miner-copilot
copilot plugin marketplace remove bloomfilter-plugins   # optional
```

### Cursor

**Marketplace install (Teams/Enterprise):** remove it from Cursor → Plugins panel.

**Local install (Free/Pro dev):** delete the copied plugin directory, then run
**Developer: Reload Window** in Cursor.

macOS/Linux:
```bash
rm -rf ~/.cursor/plugins/local/agent-miner-cursor-unified
```

Windows (PowerShell):
```powershell
Remove-Item -Recurse -Force "$env:USERPROFILE\.cursor\plugins\local\agent-miner-cursor-unified"
```

Replace the trailing dir name for the legacy plugins (`agent-miner-cursor`,
`agent-miner-cursor-windows`) if those were installed. Install only ONE Cursor plugin at a time —
multiple cause duplicate event capture.

## Refreshing after local edits

Every runtime loads the plugin from an **installed copy/snapshot**, not directly from this repo,
so editing files here does nothing until you refresh that install. Two kinds of edits behave
differently:

- **`scripts/*.py`** — Python hooks are spawned fresh on every hook fire, so once the *installed*
  copy is up to date, edits take effect on the next event with no restart.
- **`plugin.json` / `hooks/hooks.json` / manifests** — read at load time, so they require a
  reload/restart (and, for the copy-based runtimes, a re-copy) to apply.

> For Codex and Claude Code, local edits are only visible if the plugin was installed from a
> **local** marketplace (`add <local-repo-path>`), not the GitHub remote the README uses. Add the
> local path first (see per-runtime steps below).

### Claude Code

```bash
# one-time: point at the working tree instead of the GitHub remote
claude plugin marketplace add /path/to/bloomfilter-plugins

# after each edit:
claude plugin marketplace update bloomfilter-plugins
claude plugin update bloomfilter-agent-miner-claude-code   # or ...-claude-code-windows
```

Restart Claude Code to apply manifest/`hooks.json` changes. Same commands on macOS and Windows.

### Codex

Codex caches the marketplace snapshot, so re-point it at the repo to pull edits:

```bash
codex plugin marketplace remove bloomfilter-plugins
codex plugin marketplace add /path/to/bloomfilter-plugins   # source_type=local; auto-re-enables the plugin
```

Restart Codex. (`codex plugin marketplace upgrade` only refreshes *Git* snapshots, not local ones.)
Same commands on both OSes.

### Copilot (VS Code)

VS Code loads from its install dir, not the repo, so re-sync the edited files, then just fire the
next hook — no editor restart needed. `scripts/*.py` and the `hooks/run-hook.*` launchers are all
read fresh on every hook fire, so copying them is enough:

macOS/Linux:
```bash
SRC=/path/to/bloomfilter-plugins/plugins/agent-miner-copilot
DST=~/.vscode/agent-plugins/github.com/Bloomfilter-Engineering/bloomfilter-plugins/plugins/agent-miner-copilot
cp "$SRC"/scripts/*.py "$DST"/scripts/
cp "$SRC"/hooks/run-hook.sh "$SRC"/hooks/run-hook.ps1 "$DST"/hooks/
```

Windows (PowerShell): copy `scripts\*.py` and `hooks\run-hook.ps1` from the repo into the matching
`%USERPROFILE%\.vscode\agent-plugins\...\agent-miner-copilot\scripts\` and `...\hooks\` install dirs.

> Verify the exact install dir first (`diff -q` the repo vs. the install copy) — the path above was
> observed during debugging and the host app may relocate it. Manifest/`hooks.json` changes still
> need a full reinstall via the Extensions view.

### Cursor

Local install is a **directory copy, not a symlink**, so re-copy the whole plugin dir and reload:

macOS/Linux:
```bash
# Remove the installed copy first — cp -R into an existing dir nests instead of refreshing.
rm -rf ~/.cursor/plugins/local/agent-miner-cursor-unified
cp -R /path/to/bloomfilter-plugins/plugins/agent-miner-cursor-unified \
      ~/.cursor/plugins/local/agent-miner-cursor-unified
```

Windows (PowerShell):
```powershell
# Remove the installed copy first — Copy-Item -Recurse into an existing dir nests instead of refreshing.
Remove-Item -Recurse -Force "$env:USERPROFILE\.cursor\plugins\local\agent-miner-cursor-unified" -ErrorAction SilentlyContinue
Copy-Item -Recurse -Force "C:\path\to\bloomfilter-plugins\plugins\agent-miner-cursor-unified" `
  "$env:USERPROFILE\.cursor\plugins\local\agent-miner-cursor-unified"
```

Then run **Developer: Reload Window** in Cursor. Do not symlink — Cursor's loader did not pick up
a symlinked plugin dir in practice.

### Antigravity

Remove the installed copy and re-copy (or reinstall via `agy plugin uninstall` / `agy plugin install`):

macOS/Linux:
```bash
rm -rf ~/.gemini/config/plugins/agent-miner-antigravity
cp -R /path/to/bloomfilter-plugins/plugins/agent-miner-antigravity \
      ~/.gemini/config/plugins/agent-miner-antigravity
```

Windows (PowerShell):
```powershell
Remove-Item -Recurse -Force "$env:USERPROFILE\.gemini\config\plugins\agent-miner-antigravity" -ErrorAction SilentlyContinue
Copy-Item -Recurse -Force "C:\path\to\bloomfilter-plugins\plugins\agent-miner-antigravity" `
  "$env:USERPROFILE\.gemini\config\plugins\agent-miner-antigravity"
```

Refresh or restart the Antigravity App after manifest or `hooks.json` changes; `scripts/*.py` changes take effect on the next hook fire.

## Shared config

All plugins read one config: macOS `~/.config/bloomfilter/config.json`,
Windows `%APPDATA%\bloomfilter\config.json` (or the `BLOOMFILTER_API_KEY` env var). Local batch
output lands in the sibling `batches/` dir.

### Pointing at staging (internal only)

The config has no `url` by default, so the plugins upload to production
(`DEFAULT_API_URL` in `scripts/bloomfilter_common.py`). Customers leave it unset; only internal
testing needs to change it.

The staging **API** is `https://staging-api.bloomfilter.app` — NOT `staging.bloomfilter.app`,
which is the web app you open in a browser. Posting to the web app host gets you a bare
Cloudflare `403 / error code: 1010` (it rejects the plugin's default `Python-urllib` user agent),
which looks nothing like "wrong hostname".

macOS/Linux — add the `url` key alongside `api_key`:
```bash
python3 - <<'PY'
import json, pathlib
p = pathlib.Path.home() / ".config/bloomfilter/config.json"
d = json.loads(p.read_text(encoding="utf-8-sig"))
d["url"] = "https://staging-api.bloomfilter.app"
p.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8")
PY
```

Windows (PowerShell):
```powershell
$p = "$env:APPDATA\bloomfilter\config.json"
$c = Get-Content $p -Raw | ConvertFrom-Json
$c | Add-Member -NotePropertyName url -NotePropertyValue "https://staging-api.bloomfilter.app" -Force
$c | ConvertTo-Json | Set-Content $p -Encoding utf8
```

A staging key against production answers `401 Unauthorized`; production is the default, so that is
what a missing `url` looks like. Config is re-read on every hook fire, so no restart is needed —
confirm with `upload_batch: response status=201` in `debug.log` (sibling of `config.json`).
