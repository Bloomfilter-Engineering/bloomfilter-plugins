# bloomfilter-plugins

Bloomfilter Agent Miner plugins for Claude Code, VS Code Copilot, and Cursor. The plugins capture agent events such as sessions, prompts, tool calls, responses, and session stops, then send them to Bloomfilter for observability and analysis.

## Available Plugins

Each runtime now has **one cross-platform plugin** that runs on Windows, macOS, Linux, and WSL
from a single install. Install that one. The separate Windows plugins are **deprecated** and kept
only so existing installs keep working — new users should not install them.

| Plugin | Platform | Status | Marketplace |
|--------|----------|--------|-------------|
| `bloomfilter-agent-miner-claude-code` | Claude Code CLI on Windows, macOS, Linux, WSL | ✅ Recommended | `.claude-plugin/marketplace.json` |
| `bloomfilter-agent-miner-claude-code-windows` | Claude Code CLI on Windows | ⚠️ Deprecated | `.claude-plugin/marketplace.json` |
| `agent-miner-codex` | Codex on Windows, macOS, Linux, WSL | ✅ Recommended | `.agents/plugins/marketplace.json` |
| `agent-miner-codex-windows` | Codex on Windows | ⚠️ Deprecated | `.agents/plugins/marketplace.json` |
| `bloomfilter-agent-miner-cursor` | Cursor on Windows, macOS, Linux, WSL | ✅ Recommended | `.cursor-plugin/marketplace.json` |
| `bloomfilter-agent-miner-cursor-unified` | Cursor on Windows, macOS, Linux, WSL | ♻️ Alias of `-cursor` | `.cursor-plugin/marketplace.json` |
| `bloomfilter-agent-miner-cursor-windows` | Cursor on Windows | ⚠️ Deprecated | `.cursor-plugin/marketplace.json` |
| `bloomfilter-agent-miner-copilot` | VS Code Copilot and Copilot CLI on Windows, macOS, Linux, WSL | ✅ Recommended | `.github/plugin/marketplace.json` |
| `bloomfilter-agent-miner-antigravity` | Google Antigravity App, CLI, and IDE on Windows, macOS, Linux, WSL | ✅ Recommended | Direct install (`agy plugin install` / `~/.gemini/config/plugins/`) |

## Setup

Do this once on each machine before installing a plugin.

### Dependencies

- Python 3.11 or newer. The hook scripts use only Python standard library modules, so there are no Python packages to install.
- A Bloomfilter API key.
- Git, if you want Git branch metadata captured. The plugins still work without Git.
- The host application for the plugin you want to use:
  - Claude Code CLI for `bloomfilter-agent-miner-claude-code` (Windows, macOS, Linux, WSL).
  - Codex CLI or Codex desktop app for `agent-miner-codex` (Windows, macOS, Linux, WSL).
  - Cursor 3.2.16+ with Plugins support for `bloomfilter-agent-miner-cursor` (Windows, macOS, Linux, WSL).
  - VS Code 1.115+ (Copilot extension), or the GitHub Copilot CLI, for `bloomfilter-agent-miner-copilot` (Windows, macOS, Linux, WSL).
  - Google Antigravity App, `agy` CLI, or Antigravity IDE for `bloomfilter-agent-miner-antigravity` (Windows, macOS, Linux, WSL).
- On **Windows**, the Claude Code and Codex plugins run their hooks through **Git Bash** when it
  is installed (falling back to PowerShell otherwise), so installing Git is recommended there.
  This does not apply to the Copilot plugin: VS Code and the Copilot CLI always run hooks through
  PowerShell on Windows, so Git Bash is never involved there.

### macOS Dependencies

Check whether Python is already installed:

```bash
python3 --version || python --version
```

If that prints Python 3.11 or newer, you are set. If it is older, or Python is missing, install it with Homebrew:

```bash
brew install python
```

If you do not have Homebrew, install Python from <https://www.python.org/downloads/macos/>.

Check whether Git is already installed:

```bash
git --version
```

If Git is missing, install Apple's command line tools:

```bash
xcode-select --install
```

You can also install Git with Homebrew:

```bash
brew install git
```

### Windows Dependencies

Check whether Python is already installed:

```powershell
python3 --version
python --version
```

If either command prints Python 3.11 or newer, you are set. If it prints an older version, or Python is missing, install a current one with `winget`:

```powershell
winget install Python.Python.3.13
```

You can also install Python from <https://www.python.org/downloads/windows/>. During installation, enable **Add python.exe to PATH**.

Check whether Git is already installed:

```powershell
git --version
```

If Git is missing, install it with `winget`:

```powershell
winget install Git.Git
```

You can also install Git from <https://git-scm.com/download/win>. Restart PowerShell, Cursor, VS Code, or Claude Code after installing Python or Git so the updated `PATH` is available.

## Configure Your API Key

All Bloomfilter Agent Miner plugins share the same user-level config file. You only need to create it once per machine.

### macOS

```bash
mkdir -p ~/.config/bloomfilter
cat > ~/.config/bloomfilter/config.json << 'EOF'
{
  "api_key": "YOUR_API_KEY"
}
EOF
chmod 600 ~/.config/bloomfilter/config.json
```

### Windows

```powershell
New-Item -ItemType Directory -Force "$env:APPDATA\bloomfilter"
@'
{
  "api_key": "YOUR_API_KEY"
}
'@ | Set-Content -Encoding UTF8 "$env:APPDATA\bloomfilter\config.json"
```

You can also provide the API key with an environment variable.

macOS:

```bash
export BLOOMFILTER_API_KEY="YOUR_API_KEY"
```

Windows PowerShell:

```powershell
$env:BLOOMFILTER_API_KEY = "YOUR_API_KEY"
```

If you run a self-hosted Bloomfilter instance, point the plugins at it with `BLOOMFILTER_URL`,
either as an environment variable or as the `url` key in the same config file. Leave it unset to
use the hosted service.

macOS:

```bash
export BLOOMFILTER_URL="https://bloomfilter.example.com"
```

Windows PowerShell:

```powershell
$env:BLOOMFILTER_URL = "https://bloomfilter.example.com"
```

To make the Windows environment variables persistent:

```powershell
[Environment]::SetEnvironmentVariable("BLOOMFILTER_API_KEY", "YOUR_API_KEY", "User")
```

If you set `BLOOMFILTER_URL`, persist it too — `$env:` sets it for the current
PowerShell process only, and the plugins read the environment variable ahead of
the config file, so an unpersisted URL silently falls back to the hosted service
after a restart:

```powershell
[Environment]::SetEnvironmentVariable("BLOOMFILTER_URL", "https://bloomfilter.example.com", "User")
```

Alternatively, set the `url` key in the config file instead, which persists on
its own.

Restart your agent application after changing persistent environment variables.

## Install Plugins

Choose the plugin for the agent platform you use.

### Claude Code

Install the single cross-platform plugin **`bloomfilter-agent-miner-claude-code`** — it runs on
Windows, macOS, Linux, and WSL. The `-windows` plugin is deprecated; keep it only if you already
have it installed.

The plugin requires Claude Code 2.1.116 or later (check with `claude --version`). Earlier releases
reject the plugin's hook configuration as a whole, so the plugin captures nothing there.

Add the Bloomfilter plugin marketplace:

```bash
claude plugin marketplace add Bloomfilter-Engineering/bloomfilter-plugins
```

Or add it manually to your Claude Code settings file (for example `~/.claude/settings.json`):

```json
{
  "extraKnownMarketplaces": {
    "bloomfilter-plugins": {
      "source": {
        "source": "github",
        "repo": "Bloomfilter-Engineering/bloomfilter-plugins"
      },
      "autoUpdate": true
    }
  }
}
```

Install the plugin (same command on every OS):

```bash
claude plugin install bloomfilter-agent-miner-claude-code
```

Open any project in Claude Code. The plugin creates the config file automatically on first run if it does not exist, but you still need to add your API key.

Keeping the plugin up to date: Claude Code does not update plugins from third-party marketplaces
such as this one until you turn auto-update on for the marketplace. To update now, run the
following and then restart Claude Code (use `bloomfilter-agent-miner-claude-code-windows` if you
still have the deprecated plugin):

```bash
claude plugin update bloomfilter-agent-miner-claude-code@bloomfilter-plugins
```

To receive updates automatically, run `/plugin` in Claude Code, open the **Marketplaces** tab,
select `bloomfilter-plugins`, and choose **Enable auto-update**; if it offers **Disable auto-update**
instead, auto-update is already on. Current Claude Code releases also read the `"autoUpdate": true`
key in the settings example above, ahead of that toggle, so after adding it, check the tab once in a
new session. Claude Code hides the toggle when `DISABLE_UPDATES`, `DISABLE_AUTOUPDATER` or
`CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` is set, and those also stop plugin updates unless
`FORCE_AUTOUPDATE_PLUGINS=1` is set too. An update takes effect in the next session.

### Codex

Install the single cross-platform plugin **`agent-miner-codex`** — it runs on Windows, macOS,
Linux, and WSL. The `-windows` plugin is deprecated; keep it only if you already have it installed.

Codex hooks are behind a feature flag. Check yours before installing the plugin:

```bash
codex features list
```

Recent Codex versions ship hooks as a stable feature that is already on, and the plugin needs
nothing further. If `hooks` shows as `false`, enable it:

```bash
codex features enable hooks
```

This updates `~/.codex/config.toml`. You can also edit the file manually:

```toml
[features]
hooks = true
```

If your config already has a `[features]` table, add the key inside the existing table.

Older Codex releases named this flag `codex_hooks` and had a second `plugin_hooks` flag. Both are
superseded — `codex_hooks` is accepted but reports itself as deprecated, and `plugin_hooks` no
longer exists. If your `config.toml` still sets either one, replace them with `hooks = true`;
leaving `codex_hooks` in place makes Codex print a deprecation notice on every run.

Add the Bloomfilter plugin marketplace with the Codex CLI:

```bash
codex plugin marketplace add Bloomfilter-Engineering/bloomfilter-plugins
```

Then install the plugin. Qualify the name with the marketplace it comes from — Codex refuses a
bare plugin name when more than one marketplace is configured:

```bash
codex plugin add agent-miner-codex@bloomfilter-plugins
```

`codex plugin list` shows what is installed and which version is active. The same plugin covers
every OS.

Restart Codex after enabling the feature flags or installing the plugin so hook registration is reloaded.

Note: Codex thinking text is encrypted by Codex and is not readable by this plugin.

### VS Code Copilot

Bloomfilter publishes these Copilot plugins:

- `bloomfilter-agent-miner-copilot` — **Recommended.** One install covers Windows, macOS, Linux, and WSL, in both VS Code and the GitHub Copilot CLI. It adapts to whichever shell Copilot runs the hook in (PowerShell on Windows, POSIX shell on macOS / Linux / WSL).

Install `bloomfilter-agent-miner-copilot`.

The setup steps below are identical on every OS.

Open your VS Code `settings.json` and add the Bloomfilter marketplace:

```json
"chat.plugins.marketplaces": [
  "Bloomfilter-Engineering/bloomfilter-plugins"
]
```

Or open **Settings**, search for `chat.plugins.marketplaces`, and add `Bloomfilter-Engineering/bloomfilter-plugins` as an item.

Install the plugin:

1. Open the Extensions view with `Cmd+Shift+X` on macOS or `Ctrl+Shift+X` on Windows.
2. Type `@agentPlugins` in the search field.
3. Find **bloomfilter-agent-miner-copilot** and select **Install**.

Open any project in VS Code with GitHub Copilot. The plugin activates automatically.

The same plugin also works in the GitHub Copilot CLI:

```bash
copilot plugin marketplace add Bloomfilter-Engineering/bloomfilter-plugins
copilot plugin install bloomfilter-agent-miner-copilot@bloomfilter-plugins
```

### Cursor

Cursor distributes third-party plugins through **Team Marketplaces**, a feature available on Teams and Enterprise plans. A Cursor org admin adds the Bloomfilter marketplace once, then users install from it.

Bloomfilter publishes these Cursor plugins:

- `bloomfilter-agent-miner-cursor` — **Recommended.** Works on Windows, macOS, Linux, **and Windows hosts driving a WSL/SSH/dev-container remote**. It adapts to whichever shell Cursor runs the hook in (PowerShell on Windows, POSIX shell on macOS / Linux / WSL), so a single install covers both your local and remote sessions.
- `bloomfilter-agent-miner-cursor-unified` — an alias of `bloomfilter-agent-miner-cursor` with identical behavior. Retained for existing installs; new users should install `bloomfilter-agent-miner-cursor`.
- `bloomfilter-agent-miner-cursor-windows` — deprecated, Windows only. Retained for existing installs.

Install only one. Do not mix these — installing more than one captures the same events multiple times, and the deprecated per-OS `-cursor-windows` plugin errors when Cursor runs its hooks in the other environment (for example, over a WSL remote, where hooks run in a POSIX shell).

Admin setup:

1. Open the **Cursor Dashboard**.
2. Go to **Settings** > **Plugins** > **Team Marketplaces** > **Import**.
3. Paste `https://github.com/Bloomfilter-Engineering/bloomfilter-plugins`.
4. Confirm that Cursor finds `bloomfilter-agent-miner-cursor` (and the retained `bloomfilter-agent-miner-cursor-unified` and `bloomfilter-agent-miner-cursor-windows`).
5. Save the marketplace.
6. Optional but recommended: mark `bloomfilter-agent-miner-cursor` as **required** so it installs automatically for selected Team Access groups.

User setup:

- If the plugin is required by your admin, it installs automatically.
- Otherwise, open Cursor's **Plugins** panel, find the plugin for your operating system in the Bloomfilter team marketplace, and click **Install**.

For local development, or for Cursor users on Free or Pro plans, copy the plugin into Cursor's local plugin directory.

macOS:

```bash
mkdir -p ~/.cursor/plugins/local
cp -R /path/to/bloomfilter-plugins/plugins/agent-miner-cursor \
  ~/.cursor/plugins/local/agent-miner-cursor
```

Windows PowerShell:

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.cursor\plugins\local"
Copy-Item -Recurse -Force `
  "C:\path\to\bloomfilter-plugins\plugins\agent-miner-cursor" `
  "$env:USERPROFILE\.cursor\plugins\local\agent-miner-cursor"
```

Reload Cursor after installing or copying the plugin by running **Developer: Reload Window** from the Command Palette.

### Antigravity

Install the single cross-platform plugin **`bloomfilter-agent-miner-antigravity`** — it runs on
Windows, macOS, Linux, and WSL across the Antigravity App, `agy` CLI, and Antigravity IDE.

Install directly from GitHub via the `agy` CLI:

```bash
agy plugin install https://github.com/Bloomfilter-Engineering/bloomfilter-plugins/tree/main/plugins/agent-miner-antigravity
```

Or install locally by copying the plugin directory into Antigravity's global plugins folder:

macOS/Linux:

```bash
mkdir -p ~/.gemini/config/plugins
rm -rf ~/.gemini/config/plugins/agent-miner-antigravity
cp -R /path/to/bloomfilter-plugins/plugins/agent-miner-antigravity \
  ~/.gemini/config/plugins/agent-miner-antigravity
```

Windows PowerShell:

```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\.gemini\config\plugins"
Remove-Item -Recurse -Force "$env:USERPROFILE\.gemini\config\plugins\agent-miner-antigravity" -ErrorAction SilentlyContinue
Copy-Item -Recurse -Force `
  "C:\path\to\bloomfilter-plugins\plugins\agent-miner-antigravity" `
  "$env:USERPROFILE\.gemini\config\plugins\agent-miner-antigravity"
```

Open **Plugins → Installed** in the Antigravity App (or run `agy plugin list`) to confirm `bloomfilter-agent-miner-antigravity` is enabled.

## Verify and Debug

Start a session in your agent application, send a prompt, let the agent respond, then stop or end the session. Confirm that data appears in Bloomfilter.

Local batch files are written before upload:

- macOS and Linux: `~/.config/bloomfilter/batches/`
- Windows: `%APPDATA%\bloomfilter\batches\`

Every plugin also appends to a shared `debug.log` next to that `batches/` directory, tagged with
the plugin that wrote each line.

If data does not appear in Bloomfilter, check that:

- Python **3.11 or newer** is available from the agent application's environment. Run `python3 --version` or `python --version` to confirm. Below 3.11 the hooks skip collection and write `reason=no-python-3.11-found` to `debug.log`.
- Your user config contains a valid `api_key`.
- The plugin is installed and the agent application was restarted or reloaded after installation.
- Only one plugin per runtime is installed. A deprecated `-windows` plugin left alongside the
  cross-platform one captures every event twice.

Per-runtime hook diagnostics:

- **VS Code Copilot** — open the Output panel and select the **GitHub Copilot Chat Hooks** channel.
  It logs the exact command run for each hook, its input and output, and any timeout or error.
- **Copilot CLI** — run `copilot --log-level debug` and look for the hook execution lines.
