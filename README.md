# local-mail-cli

`local-mail-cli` is a standalone Python CLI for reading, managing, and sending email over IMAP and SMTP. It is designed for local command-line use and AI-assisted mail workflows that prefer structured JSON output.

This repository also includes an optional Codex skill at `skills/local-mail-cli/SKILL.md`. The skill documents safe agent behavior for using the CLI as a local mail backend, including source-mode commands, hidden password prompts, draft-first sending, and JSON output handling.

It talks directly to mail servers and does not require a separate web application.

## Features

- Configure one or more local IMAP/SMTP accounts.
- Search mail by folder, unread state, date, sender, and subject.
- Show messages as Markdown, plain text, HTML, or raw EML.
- List, download, and size-check attachments.
- Compose, reply to, forward, and send draft messages.
- Mark mail read/unread, flag/unflag, archive, move, or delete to trash.
- Emit JSON for automation and AI agents.
- Include a Codex skill for agent-assisted local mail workflows.

## Requirements

- Python 3.10 or newer
- An IMAP/SMTP mailbox

Runtime dependencies are declared in `pyproject.toml` and are installed by `pip install -e .`.

## Install

From the repository root:

```powershell
pip install -e .
local-mail-cli --help
```

## Run from Source

You can run the CLI directly from the repository without installing a console command:

```powershell
python -m local_mail --help
```

## Configure an Account

Add an account:

```powershell
local-mail-cli account add --name work --default
```

The command prompts for email address, IMAP host, IMAP username, IMAP password, SMTP host, SMTP username, and SMTP password. Default ports are IMAP `993` and SMTP `465`.

Test the account:

```powershell
local-mail-cli account test --account work
```

List configured accounts:

```powershell
local-mail-cli account list
```

Show account settings with passwords redacted:

```powershell
local-mail-cli account show --account work
```

## Security Notes

Configuration is stored in plaintext:

```text
%USERPROFILE%\.local-mail-cli\config.json
```

On Linux and macOS this resolves to:

```text
~/.local-mail-cli/config.json
```

Do not commit this file. Prefer an app-specific mailbox password when your email provider supports one.

Attachment downloads default to `./mail-attachments` under the current working directory. Logs, local config, and downloaded attachments are ignored by this repository's `.gitignore`.

## Common Workflows

Search unread mail from today:

```powershell
local-mail-cli mail search --unread --since today --json
```

Show the first message from the last search result:

```powershell
local-mail-cli mail show --last-result 1 --json
```

List and download attachments from that message:

```powershell
local-mail-cli attachment list --last-message 1 --json
local-mail-cli attachment download --last-message 1 --index 1 --json
```

Create a draft:

```powershell
local-mail-cli mail compose --to a@example.com --subject "Hello" --body "Hi" --json
```

Send the draft after reviewing it:

```powershell
local-mail-cli draft show --draft <id> --json
local-mail-cli mail send-draft --draft <id> --yes --json
```

Reply with Markdown from a file:

```powershell
local-mail-cli mail reply --last-result 1 --body-file reply.md --format md --json
```

Forward a message, optionally including the original attachments:

```powershell
local-mail-cli mail forward --last-result 1 --to a@example.com --body "FYI" --include-original-attachments --json
```

Delete a message to trash:

```powershell
local-mail-cli mail delete --last-result 1 --yes --json
```

## Command Reference

### Accounts

```powershell
local-mail-cli account add --name work --default
local-mail-cli account list --json
local-mail-cli account show --account work --json
local-mail-cli account remove --account work --json
local-mail-cli account test --account work --json
```

`account show` redacts passwords by default. Use `--reveal-password` only on a trusted local terminal.

### Folders

```powershell
local-mail-cli folder list --account work --json
local-mail-cli folder detect --account work --json
local-mail-cli folder set --account work --role sent --folder Sent --json
```

Folder roles include `inbox`, `sent`, `trash`, and `archive`.

### Mail

```powershell
local-mail-cli mail search --account work --folder INBOX --unread --since today --limit 20 --json
local-mail-cli mail list --account work --json
local-mail-cli mail show --last-result 1 --format md --json
local-mail-cli mail export --last-result 1 --out message.eml --json
local-mail-cli mail compose --to a@example.com --subject "Subject" --body-file body.md --format md --json
local-mail-cli mail reply --last-result 1 --body-file reply.md --format md --json
local-mail-cli mail forward --last-result 1 --to a@example.com --body "FYI" --include-original-attachments --json
local-mail-cli draft list --json
local-mail-cli draft show --draft <id> --json
local-mail-cli mail send-draft --draft <id> --yes --json
local-mail-cli mail mark-read --last-result 1 --json
local-mail-cli mail mark-unread --last-result 1 --json
local-mail-cli mail flag --last-result 1 --json
local-mail-cli mail unflag --last-result 1 --json
local-mail-cli mail archive --last-result 1 --json
local-mail-cli mail move --last-result 1 --folder Archive --json
local-mail-cli mail delete --last-result 1 --yes --json
local-mail-cli mail delete --last-result 1 --permanent --yes --json
```

`mail search` stores a local last-result map. Commands such as `mail show`, `mail reply`, and `attachment download` use the user-visible `--last-result` index from that map.

`mail compose`, `mail reply`, and `mail forward` create drafts only. Use `draft show` to review a draft before sending. `mail send-draft` requires `--yes`.

### Attachments

```powershell
local-mail-cli attachment list --last-message 1 --json
local-mail-cli attachment download --last-message 1 --index 1 --out-dir downloads --json
local-mail-cli attachment download --last-message 1 --all --json
```

## AI And Codex Skill

Use `--json` for AI-driven workflows.

Print the built-in AI workflow guide:

```powershell
local-mail-cli ai guide
local-mail-cli ai guide --json
```

The repository includes `skills/local-mail-cli/SKILL.md`, a Codex-facing operating guide for using this CLI as a local mail backend.

The skill is optional. The CLI works without Codex, and the skill works from the repository without installing the package by preferring:

```powershell
python -m local_mail
```

The skill tells agents to avoid asking users to paste mailbox passwords into chat, use hidden local prompts for setup, prefer JSON output, and create drafts before sending mail.

## Testing

Install test dependencies:

```powershell
pip install -e ".[test]"
```

Run tests:

```powershell
python -m pytest local_mail/tests -q
```

The automated tests use fake IMAP and SMTP backends. They do not connect to a real mailbox.

## Project Documents

- `CONTRIBUTING.md` explains how to set up development, run tests, and prepare pull requests.
- `SECURITY.md` explains how to report security issues and avoid sharing mailbox secrets.
- `.github/workflows/tests.yml` runs the test suite on GitHub Actions for supported Python versions.

## License

This project is licensed under the MIT License. See `LICENSE` for details.
