# Incubator

Open a personal pixel-art office from Codex or Claude Code. Ask the client to **open my Incubator office** or run `/incubator:office` in Claude Code.

With access to the private repository, you can install from inside Claude Code.

```text
/plugin install incubator --marketplace erdalozturk/agent-incubator
```

## Local launcher

Use `.\office.ps1 open` on Windows or `sh ./office.sh open` on macOS or Linux. Use `setup` to prepare tools without launching. Use `status` or `stop` to manage an existing office.

The prebuilt client and recorder require Python 3.11+ and Node.js 22.12+. Setup and first open check your tools and download missing runtimes to a private per-user cache, including MinGit on Windows if needed. The launcher verifies each download against `runtimes.lock`. No global PATH changes or npm install are needed. On macOS and Linux, use system Git for the marketplace and repository features.

`open` reuses the running office and opens your browser. Use `start` to print the URL without opening a browser. If port 8769 is occupied, use `open -Port 8770` on Windows or `open --port 8770` on macOS or Linux.

Choose your local data sources, floor plan and pets during setup. Click the gear by the office name to change them. The two clients use one local profile per OS account. Closing the tab leaves the recorder running. Stop the server before a manual installation or removal.

## Updates

Incubator checks GitHub at startup and every hour while running. Choose **What's new** to review changes before **Update and restart**. Under **Office settings → Office**, you can check again or read the [changelog](CHANGELOG.md) offline. Set `INCUBATOR_NO_UPDATE_CHECK=1` before startup to disable checks.

## Privacy

Manager saves unfinished handovers in this browser. Queuing a Codex handover request can start a turn in your original chat. Check the draft before sending it. Archiving a Codex predecessor after confirmation affects the original chat across offices.

Accounting records observed usage and manual expenses locally. It checks public price pages for the providers in your report. Set `INCUBATOR_NO_PRICE_CHECK=1` before starting for offline rates. Estimates are separate from payments.

Incubator can read local logs, task titles, Git history and project names from your selected sources after setup. It saves sensitive office data outside the plugin directory. Keep the loopback address private. Disconnecting a session source preserves history. GitHub PR tracking and remote LFS checks are separate choices. Inspect every proposed file or Git change before approving cleanup.

The [repository](https://github.com/erdalozturk/agent-incubator) includes the installation steps, office guide and development notes. See [third-party notices](THIRD-PARTY-NOTICES.txt) for the dependencies bundled here.
