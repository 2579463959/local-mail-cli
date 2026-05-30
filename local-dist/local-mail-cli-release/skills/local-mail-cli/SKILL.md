---
name: local-mail-cli
description: Use when Codex needs to read, search, summarize, triage, download attachments from, compose, reply to, forward, or send email through the local-mail-cli IMAP/SMTP CLI. Trigger for requests about checking the inbox, unread mail, latest mail, mail attachments, drafting replies, or sending mail from a configured IMAP/SMTP account.
---

# local-mail-cli

Use the local mail CLI as the backend. When running from this repository, prefer source mode:

```powershell
python -m local_mail
```

If the package has already been installed, `local-mail-cli` is equivalent. This skill uses `python -m local_mail` in examples so it works from the repository without installing anything.

## Preconditions

- Run commands from the user's current project directory when possible. Attachment downloads default to `./mail-attachments` under that directory.
- Use `--json` for machine-readable commands.
- If `python -m local_mail --help` fails, report that the local CLI source is unavailable. Do not install packages unless the user explicitly asks.
- Do not print passwords or config secrets. The CLI stores local config in `%USERPROFILE%\.local-mail-cli\config.json`.
- If no account is configured, run the first-use setup flow before attempting mail operations.
- Omit `--account` to use the configured default account. Use `--account <name>` only when the user names a specific account.

## First Use Setup

Check account state first:

```powershell
python -m local_mail account list --json
```

If no account exists, tell the user the configuration will be saved in plaintext on this computer. Do not ask the user to paste mailbox passwords into chat. Ask them to run setup locally in their terminal so password prompts stay hidden.

Collect only non-secret fields needed to prepare the command:

```text
Account name, default to default:
Email address:
IMAP host:
IMAP port, default 993:
IMAP username, usually the full email:
SMTP host:
SMTP port, default 465:
SMTP username, usually the full email:
Set as default account? yes/no:
```

If the user names a provider and does not know server details, provide a provider-specific template when known. For Zoho China use:

```text
IMAP host: imap.zoho.com.cn
IMAP port: 993
SMTP host: smtp.zoho.com.cn
SMTP port: 465
Username: full email address
```

After collecting non-secret fields, provide this command and tell the user to complete the hidden password prompts in their terminal:

```powershell
python -m local_mail account add --name <name> --email <email> --imap-host <imap_host> --imap-port <imap_port> --imap-username <imap_username> --smtp-host <smtp_host> --smtp-port <smtp_port> --smtp-username <smtp_username> --default --json
```

Then verify and detect folders:

```powershell
python -m local_mail account test --account <name> --json
python -m local_mail folder detect --account <name> --json
```

If folder detection returns sent/trash/archive/drafts, use `folder set` to persist the detected values when they differ from defaults. If detection is incomplete, ask the user for the missing folder names or list folders with:

```powershell
python -m local_mail folder list --account <name> --json
```

## Read Mail

Search first, then show the selected message. These commands use the configured default account:

```powershell
python -m local_mail mail search --folder INBOX --limit 5 --json
python -m local_mail mail show --last-result 1 --json
```

For today's unread mail:

```powershell
python -m local_mail mail search --folder INBOX --unread --since today --json
```

Summarize mail in natural language. Refer to messages by sender, subject, date, and user-visible order. Do not expose IMAP UIDs, UIDVALIDITY, raw folder encodings, or other internal references unless debugging.

## Attachments

List metadata before downloading:

```powershell
python -m local_mail attachment list --last-message 1 --json
```

Download only when the user asks or the task clearly requires it:

```powershell
python -m local_mail attachment download --last-message 1 --index 1 --json
python -m local_mail attachment download --last-message 1 --all --json
```

When `--out-dir` is omitted, downloads go to `./mail-attachments` in the current project directory. Report the saved file paths in natural language.

## Draft And Send

Never send directly from an initial user request. First create a draft:

```powershell
python -m local_mail mail compose --to user@example.com --subject "Subject" --body-file body.md --format md --json
python -m local_mail mail reply --last-result 1 --body-file reply.md --format md --json
python -m local_mail mail forward --last-result 1 --to user@example.com --body-file forward.md --format md --json
python -m local_mail mail forward --last-result 1 --to user@example.com --body-file forward.md --format md --include-original-attachments --json
```

Show the recipient, subject, body summary, and attachments to the user. Only after explicit approval, send with:

```powershell
python -m local_mail draft show --draft <draft_id> --json
python -m local_mail mail send-draft --draft <draft_id> --yes --json
```

If approval is absent or ambiguous, do not send.

## Mail Management

- Ask before mutating mail state.
- `delete` moves to trash and requires `--yes`; do not permanently delete mail.
- Archive, read/unread, and flag/unflag actions should be described to the user before running.

## Output Style

- Answer in natural language for the user.
- Keep CLI JSON details internal unless the user asks for raw output.
- Mention attachments by filename and saved path.
- If a provider returns encoded folder names, use user-friendly folder names in the response.
