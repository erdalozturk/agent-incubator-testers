# Incubator · 1.0.0 RC6

Watch your local Codex and Claude Code sessions work in a pixel-art office. Give each coworker a desk, follow a busy afternoon in replay, and see who becomes friends over coffee.

**[Download RC6 for Windows, macOS and Linux](https://github.com/erdalozturk/agent-incubator-testers/releases/download/v1.0.0-rc.6/Incubator-1.0.0-RC6.zip)** · [Checksum](https://github.com/erdalozturk/agent-incubator-testers/releases/download/v1.0.0-rc.6/Incubator-1.0.0-RC6.zip.sha256) · [Report a problem](https://github.com/erdalozturk/agent-incubator-testers/issues/new)

**Already using RC4 or RC5?** Stop the old office first using **Stop Incubator.cmd** on Windows or `sh ./stop.sh` on macOS and Linux. Closing the browser leaves the old version running. Extract RC6 into a new folder, start it there and refresh the office tab. Your tester profile carries over automatically. If the old launcher failed to close, restart the computer once before starting RC6.

![A sample Incubator office with fictional coworkers, desks, a cat and a balcony](docs/office.png)

## Start your office

Extract the **whole ZIP** to a folder you can keep. Run the launcher next to **READ ME FIRST.txt**. No GitHub account, plugin installation, build step or API key is required.

| Platform | Start | Stop |
| --- | --- | --- |
| Windows | Double-click **Start Incubator.cmd** | Double-click **Stop Incubator.cmd** |
| macOS or Linux | In Terminal, open the extracted folder and run `sh ./start.sh` | Run `sh ./stop.sh` |

The first launch may take a few minutes. It downloads missing Python and Node.js runtimes and, on Windows, Git. Downloads are checked against pinned SHA-256 hashes. macOS and Linux need curl, tar and sha256sum or shasum for Python setup.

If your browser doesn't open, visit **[127.0.0.1:8774](http://127.0.0.1:8774/)** on the same computer. To shut down from the web interface, click the **power button** beside the local feed and confirm **Stop Incubator**. The office and recorder stop for all tabs. Codex and Claude continue running. Closing the tab alone leaves the recorder running. After a reboot, use **Start** again.

## If startup fails

RC6 waits up to 30 seconds for a previous office to release the profile. It keeps the same local address and saved data. If startup still fails, check the message in the launcher.

- **Profile is locked** means another copy may still be closing. Restart the computer, then start only the new copy.
- **Cannot listen on port 8774** means the local address is unavailable. Check whether another application uses that port.
- **Office database or file error** means Incubator could not open the saved office. Keep your profile and backups intact. Check free space and folder permissions.
- **Startup is taking longer than expected** means the office may still be opening. Wait a minute and run Start again.

If it still fails, report the error line and your operating system. Remove any personal details. Never share the contents of server.json or your office data.

## A five-minute playtest

1. Name your office and choose **Persistent**. Add a pet. You can leave both session sources off and explore first.
2. If you use Codex or Claude Code, connect a source in Settings and try a small task in a sample project. Watch a desk come to life.
3. Open **Workforce** and decorate a desk. Try **Office replay**. Stop and reopen Incubator to check your choices survived.

## Testing Codex

Start a local Codex task before opening Incubator. Under **Office settings → Sessions**, select **Codex** and save. **Detected** means Incubator found the local database. Reopen Sessions to see primary thread counts and any unavailable logs. Search the roster for **Codex** with **All projects** selected.

Recent work appears as **Working**. Primary sessions keep a desk in both Persistent and Flex after a turn ends. They go **Idle** immediately on completion or after five quiet minutes. New work returns them to **Working**. They move to **History** 30 minutes after the last work or turn end. Idle time adds no worked hours. Interns still leave after their assignments.

Incubator checks recent logs and open desktop threads before filling 12 primary slots. Active turns get priority, including older threads with fresh work. Other primary threads come from the last 72 hours. It infers activity from local turn logs. A thread can appear in History if its log is unavailable or lacks recent turn events.

## Privacy and feedback

Each tester gets a separate local office profile. Connecting a source allows Incubator to read real session metadata, parts of logs and Git history. The office can store task titles, project names, activity and replays. Manager can start work and Janitor can change files with your approval. Use a test project and keep the local address private.

[Open an issue](https://github.com/erdalozturk/agent-incubator-testers/issues/new) with your operating system, browser, steps, expected result and what happened. **Issues are public.** Redact sensitive information from screenshots. Keep logs, backups and personal session data off GitHub.

## About this build

This is the sixth release candidate. The dashboard displays 1.0.0. Feedback from macOS and ARM64 testers is especially helpful. This standalone build has automatic update and price checks turned off. Use the top-level launchers for the tester profile. The bundled app also contains files for the separate plugin distribution.

Incubator is available under the [MIT license](LICENSE). Bundled dependencies retain their [own notices](app/THIRD-PARTY-NOTICES.txt), including the [DM Sans font license](app/dist/DM-Sans-license.txt).
