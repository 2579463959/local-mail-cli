# AI Usage Guide

Use `--json` for all AI-driven workflows.

## Check Today's Unread Mail

```powershell
local-mail-cli mail search --unread --since today --json
```

Then inspect relevant messages:

```powershell
local-mail-cli mail show --last-result 1 --json
```

## Attachments

List attachment metadata:

```powershell
local-mail-cli attachment list --last-message 1 --json
```

Download only when the user asks or the task requires it:

```powershell
local-mail-cli attachment download --last-message 1 --index 1 --json
```

If `--out-dir` is omitted, files go to `./mail-attachments` in the current project directory.

## Reply or Send

Create a draft first:

```powershell
local-mail-cli mail reply --last-result 1 --body-file reply.md --format md --json
```

Show the draft details to the user. Only after explicit user approval:

```powershell
local-mail-cli draft show --draft <id> --json
local-mail-cli mail send-draft --draft <id> --yes --json
```

Never send without user approval.
