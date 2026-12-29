# Privacy and security

## Before connecting

Use a trusted Windows account and a single Edge profile. Anyone who can run commands as you can ask the browser to submit jobs using your account. Only grant this access to agents you trust. The CLI includes no analytics or hosted proxy. Internet access is required for Google AI Studio.

## Data flow

| Boundary | What happens |
| --- | --- |
| PowerShell → Python | Prompts typed on the command line can appear in process listings and shell history. Prefer `--prompt-file` for private text. Review every attachment before use. |
| Python ↔ Edge | A temporary HTTP listener binds to `127.0.0.1:31947` during browser commands. The extension polls locally, verifies an HMAC challenge and authenticates the job. Traffic is local HTTP. Pairing does not protect against malware or other programs with access to your files. |
| Edge → Google | The website sees prompts, settings, account activity and attachments, **including during a dry run**. Generic upload names replace local filenames. Bytes, embedded metadata and visible identifying details remain intact. The website may retain drafts and history. |
| Edge → local disk | Responses, media and partial files go to the outputs directory. Local receipts can contain a private conversation URL, hashes, settings, timestamps and absolute output paths. There is no automatic expiration or encryption by the CLI. |

## Extension permissions

- `scripting` and host access to `https://aistudio.google.com/*` allow interaction with the dedicated tab. A layout helper temporarily handles visibility callbacks for chat turns in a background tab. Audio export can temporarily intercept a download click in that tab.
- `storage` keeps workspace identifiers in extension session storage. `alarms` wakes the worker to poll for local commands.
- The loopback host permission covers `http://127.0.0.1/*`. Extension-page network policy limits connections to the bridge port. No cookie permission, profile export, remote debugging or broad access to all websites is required.

## Protect the data directory

Keep `%LOCALAPPDATA%\aistudio-cli` out of repos and shared folders. If you set `AISTUDIO_CLI_HOME`, choose a private absolute directory before setup and keep using it. Restrict it to your Windows user. Treat `extension\pair.js` like a password. Never share the unpacked folder.

- If a pairing key leaks, disable the extension, run `aistudio setup --rotate`, reload the extension and verify the loaded path. Check recent account activity.
- Before sharing diagnostics, remove paths, job IDs, email, account images, prompt text, conversation links and media. Never attach HAR files, cookies, browser profiles, debug traces or job receipts to issues.
- To uninstall, finish pending work, remove the extension in Edge and uninstall `aistudio-cli` from its Python environment. Back up any outputs you want to keep, then remove the private data directory manually. Manage Google history separately.

## Report privately

Use [GitHub private vulnerability reporting](https://github.com/zhangtt08/aistudio-cli/security/advisories/new). Include the version, the affected command and a reproduction with synthetic inputs. Keep security details out of public issues.
