# Incubator · 1.0.0 RC4

Watch your local Codex and Claude Code sessions work in a pixel-art office. Give each coworker a desk, follow a busy afternoon in replay, and see who becomes friends over coffee.

**[Download RC4 for Windows, macOS and Linux](https://github.com/erdalozturk/agent-incubator-testers/releases/download/v1.0.0-rc.4.1/Incubator-1.0.0-RC4-r2.zip)** · [Checksum](https://github.com/erdalozturk/agent-incubator-testers/releases/download/v1.0.0-rc.4.1/Incubator-1.0.0-RC4-r2.zip.sha256) · [Report a problem](https://github.com/erdalozturk/agent-incubator-testers/issues/new)

**Windows launcher fix** — If you saw “office.ps1 is not digitally signed”, download the **r2** ZIP above. Extract it into a new folder and double-click **Start Incubator.cmd**. Your existing RC4 tester profile carries over. Leave your PowerShell settings unchanged.

![A sample Incubator office with fictional coworkers, desks, a cat and a balcony](docs/office.png)

## Start your office

Extract the **whole ZIP** to a folder you can keep. Run the launcher next to **READ ME FIRST.txt**. No GitHub account, plugin installation, build step or API key is required.

| Platform | Start | Stop |
| --- | --- | --- |
| Windows | Double-click **Start Incubator.cmd** | Double-click **Stop Incubator.cmd** |
| macOS or Linux | In Terminal, open the extracted folder and run `sh ./start.sh` | Run `sh ./stop.sh` |

The first launch may take a few minutes. It downloads missing Python and Node.js runtimes and, on Windows, Git. Downloads are checked against pinned SHA-256 hashes. macOS and Linux need curl, tar and sha256sum or shasum for Python setup.

If your browser doesn't open, visit **[127.0.0.1:8774](http://127.0.0.1:8774/)** on the same computer. Closing a tab leaves the recorder running. Use **Stop** to shut it down. After a reboot, use **Start** again.

## A five-minute playtest

1. Name your office and choose **Persistent**. Add a pet. You can leave both session sources off and explore first.
2. If you use Codex or Claude Code, connect a source in Settings and try a small task in a sample project. Watch a desk come to life.
3. Open **Workforce** and decorate a desk. Try **Office replay**. Stop and reopen Incubator to check your choices survived.

## Privacy and feedback

Each tester gets a separate local office profile. Connecting a source allows Incubator to read real session metadata, parts of logs and Git history. The office can store task titles, project names, activity and replays. Manager can start work and Janitor can change files with your approval. Use a test project and keep the local address private.

[Open an issue](https://github.com/erdalozturk/agent-incubator-testers/issues/new) with your operating system, browser, steps, expected result and what happened. **Issues are public.** Redact sensitive information from screenshots. Keep logs, backups and personal session data off GitHub.

## About this build

This is the fourth release candidate. The dashboard displays 1.0.0. Windows x64 and Ubuntu x64 under WSL2 passed local installation tests. Feedback from macOS and ARM64 testers is especially helpful. This standalone build has automatic update and price checks turned off. Use the top-level launchers for the tester profile. The bundled app also contains files for the separate plugin distribution.

Incubator is available under the [MIT license](LICENSE). Bundled dependencies retain their [own notices](app/THIRD-PARTY-NOTICES.txt), including the [DM Sans font license](app/dist/DM-Sans-license.txt).
