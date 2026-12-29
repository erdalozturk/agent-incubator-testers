---
name: office
description: Set up, open, check or stop the Incubator pixel-art office when the user asks for their Incubator dashboard or plugin setup.
---

# Incubator office

Use the launcher inside the installed plugin. Its root is two directories above the directory containing this SKILL.md. Resolve that installed path independently of the user's current project. Claude Code provides `${CLAUDE_PLUGIN_ROOT}`.

For first-time setup or an open request, run the appropriate command on the user's desktop. The launcher reuses compatible tools and installs missing Python and Node.js runtimes privately, plus Git on Windows if missing. Tell the user about any required downloads. An open request shows the welcome screen for a new office and reuses an existing instance.

- On Windows, run `powershell.exe -NoProfile -File "<plugin root>\office.ps1" open`.
- On macOS or Linux, run `sh "<plugin root>/office.sh" open`.

Replace `open` with `start` for a link without opening the browser, or `setup` if the user only wants to prepare the prerequisites. Use `status` for a status check and `stop` for a stop request. These two actions never start a server or download tools. Pass only the requested action. Do not reinstall the marketplace from the skill.

Return the launcher's URL as a link or report the status. On first run, let the user choose local session sources, a floor plan and pets. Changes are available from Office settings. Closing the tab leaves the recorder running.

If local execution is unavailable, give the command for the user's desktop. Keep the port private. Opening the office needs no access to dashboard responses, session logs, settings files or local databases from the assistant.
