# local-mail-cli Local Release

This package installs two local components:

- `local-mail-cli`, the Python CLI that talks to IMAP and SMTP.
- `local-mail-cli`, the Codex skill that tells Codex how to use the CLI safely.

The installer uses `python -m pip` and may install Python dependencies such as `click` and `Markdown`.

## Install

Double-click:

```text
install.bat
```

Or run from PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1
```

After installation, restart Codex or open a new Codex session so the skill list refreshes.

## First Use

Configure a mailbox locally:

```powershell
local-mail-cli account add --name work --default
local-mail-cli account test --account work
```

Credentials are not included in this package. Each user configures their own account on their own machine.
