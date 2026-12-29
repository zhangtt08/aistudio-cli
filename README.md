# AI Studio CLI

**Turn reference images into video from PowerShell. Give your AI agent the same command.**

[简体中文](README.zh-CN.md) · [Install](#quick-start) · [Agent guide](docs/agents.md) · [Privacy](SECURITY.md) · [Releases](https://github.com/zhangtt08/aistudio-cli/releases)

![Illustration of a terminal request turning two reference images into a video of a paper boat at sunset](docs/terminal.svg)

Script Google AI Studio through your signed-in Microsoft Edge profile. A local extension drives one temporary background tab. The CLI returns JSON and saves the result to disk. No API key setup, cookie export or separate browser download.

```powershell
aistudio video --ref boat.png --ref sunset.jpg --duration 10 --resolution 1080p --prompt "The paper boat catches the wind and sails into the sunset." --out-file boat.mp4
```

- **Inspect before you spend quota.** Read model choices and controls from the live page. Check a prompt with `--dry-run` before clicking Run.
- **Resume a download without a second generation.** A local receipt records the job before Run. Identical completed requests reuse the verified file.
- **Know what landed.** Video checks include resolution, duration, frame rate, audio drift when audio is present, and a full FFmpeg decode.

## Quick start

Use **Windows, Python 3.11+ and Microsoft Edge 120+**. You need permission to load an unpacked extension. For audio and video, put `ffmpeg` and `ffprobe` on PATH first. With WinGet, run `winget install -e --id Gyan.FFmpeg` and reopen PowerShell.

### 1. Install this checkout in an isolated environment

Run from the source directory containing `pyproject.toml`. These steps target 0.2.1. Upgrade the CLI and extension together.

```powershell
py -3 -m venv "$HOME\.venvs\aistudio"
$env:Path = "$HOME\.venvs\aistudio\Scripts;$env:Path"
python -m pip install .
aistudio setup
```

In a new terminal repeat the `$env:Path` line or call `& "$HOME\.venvs\aistudio\Scripts\aistudio.exe" doctor`. Run `aistudio setup` after upgrades and reload the extension in Edge.

### 2. Connect Edge once

1. In the Edge profile you want to use, sign in to [Google AI Studio](https://aistudio.google.com/). Check that your intended model is available without a paid key.
2. Open `edge://extensions/`, enable **Developer mode**, select **Load unpacked**, and select the **extension** folder printed by setup. The default is `%LOCALAPPDATA%\aistudio-cli\extension`. Keep it private and in place. The source folder lacks your pairing key.
3. Keep that profile open. Run these checks in order. They do not click Run.

```powershell
aistudio doctor
aistudio models
aistudio inspect video
```

Look for `"connected": true`. The `background-tab` route should be present. `not_open` is normal between jobs. The first connection can take about 30 seconds. Click the extension icon to wake it sooner.

### 3. Try a short clip

```powershell
aistudio video --duration 3 --resolution 720p --prompt "A paper boat floats across a puddle." --dry-run
```

**Dry run still sends your prompt and any attachments to the website.** It stops before Run. Use non-sensitive inputs. To submit once, remove `--dry-run`. Generation uses your account's access and quota. The CLI checks for the no-key indicator and stops if it cannot confirm it. The check cannot guarantee price or availability.

```powershell
$result = aistudio video --duration 3 --resolution 720p --prompt "A paper boat floats across a puddle." | ConvertFrom-Json
if ($result.ok) { Join-Path "$env:LOCALAPPDATA\aistudio-cli\outputs" $result.job.output } else { $result }
```

## What you can script

| Command | What to try |
| --- | --- |
| `video` | Text, first frame, multiple references, edit or extend. Request 3–15 seconds. Validation expects 24 fps. |
| `image` | Prompt or references to PNG. Check aspect ratio and size with `inspect image`. |
| `chat` | Prompt, files and optional settings to a UTF-8 text file. |
| `music`, `tts`, `transcribe` | Experimental audio workflows. WAV export depends on the player. |
| `decision`, `agent` | Experimental text workflows. Check the model and controls first. |
| `inspect live`, `inspect build` | Inspection only. Camera, microphone and app creation stay manual. |

```powershell
aistudio chat --prompt-file .\brief.txt --out-file draft.txt
aistudio image --prompt "A folded paper boat on cobalt water, screen print" --aspect 16:9 --out-file boat.png
aistudio video --help
```

Use `--model` with an exact picker ID if a default changes. One image defaults to a first frame. Set `--task reference` for a single identity reference. Repeat `--ref` for several images. Inputs are local paths. Output names are relative to the outputs folder. The CLI refuses to overwrite unrelated files.

## Image batches

Save this example as `images.json`. Review paths before trusting any manifest. Relative input paths resolve from the manifest directory. Optional fields include `refs`, `resolution`, `model`, `out_file` and `take`. Use `prompt_file` instead of `prompt` for a local file.

~~~json
[
  {"prompt":"A red paper boat in the rain","aspect":"1:1"},
  {"prompt":"A green paper boat at dawn","aspect":"1:1"}
]
~~~

~~~powershell
aistudio batch images.json
aistudio batch images.json --execute --max-new 2
~~~

The first command plans locally without sending data. The second serializes requests, verifies existing files, collects interrupted jobs and stops on the first error. Check the plan before continuing. The cap counts new requests per invocation. For recovery only, use `--execute --max-new 0`.

## Interrupted job?

Keep a normal Edge window open. The extension creates an inactive temporary tab and closes it after the file passes local verification. A pending result keeps its tab. If you switch to the tab, return to another tab before resuming. A cleanup value of `detached` means control was relinquished. For `pending`, resume the original job to acknowledge a saved file. Find the job ID in stderr, the error JSON or `doctor` → `pending`. Replace `JOB_ID` below.

```powershell
aistudio status JOB_ID
aistudio resume JOB_ID --timeout 180
```

Resume collects the existing result. Recovery requires the original tab, a saved conversation or local bytes. Use `release JOB_ID --confirm` only after checking the page and deciding to abandon a pending workspace. It cannot cancel a remote generation. Use `--take 2` only for an intentional new generation. Changing just the output name reuses the original job.

## Troubleshooting

| Signal | Next step |
| --- | --- |
| `extension_offline` | Check the loaded folder and Edge profile. Click the extension icon while `doctor` is waiting. After an upgrade, run `aistudio setup` and reload the extension. |
| `login_required` or `workspace_changed` | Sign in manually in the intended profile. Leave the temporary tab in its original window. |
| `billing_unknown`, `permission_denied` or `quota` | Check the website manually. Stop if access is unavailable. |
| `model_unavailable` or a control error | Check `models` and `inspect`. The supported page labels are primarily English. Website changes can break automation. |
| `foreground_required_render` | Show the dedicated tab yourself, let the result render, switch back to your original tab and resume. |

The extension uses the page controls, a paired loopback bridge and a local job journal. No hosted relay. Read [what leaves your machine](SECURITY.md) before connecting an agent. This independent project is unaffiliated with Google or Microsoft. Use it only where permitted.

[Contribute](CONTRIBUTING.md) · [AGPL-3.0](LICENSE) · [Notices](NOTICE)
