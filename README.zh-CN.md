# AI Studio CLI

**给终端里的 AI 助手两张参考图，让它生成视频、下载文件，再检查成片。**

[English](README.md) · [快速上手](#快速上手) · [给 Agent 的指令](docs/agents.md) · [隐私与安全](SECURITY.md) · [下载](https://github.com/zhangtt08/aistudio-cli/releases)

![工作流示意图，两张参考图生成一段纸船驶向落日的视频](docs/terminal.svg)

复用你在 Edge 中登录的 Google AI Studio。扩展只创建临时后台标签，命令行返回 JSON，结果直接写到本地。无需配置 API 密钥、导出 Cookie 或额外安装浏览器。

```powershell
aistudio video --ref boat.png --ref sunset.jpg --duration 10 --resolution 1080p --prompt "纸船扬帆，沿着水面上的金色倒影驶向落日。" --out-file boat.mp4
```

- **先看参数再提交**　读取当前账号可见的模型和网页控件。支持文生视频、首帧、多图参考、编辑和续写。
- **断线后找回结果**　点击 Run 之前写入本地任务记录。相同请求优先复用已校验的结果，恢复下载不会再点 Run。
- **自动检查成片**　核对分辨率、时长和帧率，有音轨时核对音画时长差，再由 FFmpeg 完整解码。

## 快速上手

准备 Windows、Python 3.11 或更新版本、允许加载本地扩展的 Edge 120 或更新版本。音视频需要 PATH 中有 `ffmpeg` 和 `ffprobe`。可以运行 `winget install -e --id Gyan.FFmpeg`，安装后重开 PowerShell。

### 第一步　安装

以下步骤适用于 0.2.1 源码。请在包含 pyproject.toml 的目录运行。升级时同步更新 CLI 与扩展。

```powershell
py -3 -m venv "$HOME\.venvs\aistudio"
$env:Path = "$HOME\.venvs\aistudio\Scripts;$env:Path"
python -m pip install .
aistudio setup
```

新开终端后重新执行第二行，或用完整路径 `& "$HOME\.venvs\aistudio\Scripts\aistudio.exe" doctor`。开发者可在源码目录执行 `python -m pip install .`。

### 第二步　连接 Edge，只需配置一次

1. 在打算使用的 Edge 个人资料中登录 [Google AI Studio](https://aistudio.google.com/)，确认目标模型可用且没有选中付费密钥。
2. 打开 `edge://extensions/`，开启「开发人员模式」，点击「加载解压缩的扩展」，选择 `setup` 输出的 `extension` 目录。默认位置为 `%LOCALAPPDATA%\aistudio-cli\extension`。源码目录缺少本机配对密钥，请选安装后生成的目录。
3. 保持此 Edge 个人资料处于打开状态，依次运行以下命令。它们不会点击 Run。

```powershell
aistudio doctor
aistudio models
aistudio inspect video
```

看到 `"connected": true` 即已连上扩展。确认 route 为 `background-tab`。任务之间显示 `not_open` 属于正常状态。首次连接可能要等约 30 秒，点击扩展图标可立即唤醒。

### 第三步　试一条 3 秒视频

```powershell
aistudio video --duration 3 --resolution 720p --prompt "雨停了，一只纸船轻轻漂过水洼。" --dry-run
```

**试运行也会把提示词和附件发到 Google 网页，只在点击 Run 前停下。** 请使用可上传的测试素材。确认要使用账号额度后，去掉 `--dry-run` 提交一次。工具会检查网页上的未选择密钥标识，无法确认时停止。实际权限、费用与额度请以你的 Google 账号为准。

```powershell
$result = aistudio video --duration 3 --resolution 720p --prompt "雨停了，一只纸船轻轻漂过水洼。" | ConvertFrom-Json
if ($result.ok) { Join-Path "$env:LOCALAPPDATA\aistudio-cli\outputs" $result.job.output } else { $result }
```

## 常用命令

| 命令 | 能力 |
| --- | --- |
| `video` | 申请 3–15 秒视频，默认 3 秒、720p、16:9，按 24fps 验收 |
| `image` | 文生图和参考图，保存 PNG |
| `chat` | 对话、文件输入和模型参数，保存 UTF-8 文本 |
| `music`、`tts`、`transcribe` | 实验功能，音频导出依赖网页播放器 |
| `decision`、`agent` | 实验功能，先核对模型和参数 |
| `inspect live`、`inspect build` | 只检查界面，麦克风、摄像头和应用创建由用户操作 |

```powershell
aistudio chat --prompt-file .\brief.txt --out-file draft.txt
aistudio image --prompt "深蓝水面上的折纸船，丝网印刷风格" --aspect 16:9 --out-file boat.png
aistudio video --help
```

模型变动时用 `--model` 指定选择器中的完整 ID。单图默认作为首帧，只参考形象时加 `--task reference`。多图可重复传入 `--ref`。输入路径相对于当前目录，`--out-file` 相对于输出目录，工具拒绝覆盖无关文件。


### 批量生图

把下列示例保存为 UTF-8 的 images.json。逐条执行，遇错即停，已提交的任务只恢复结果。再次执行前先核对计划和任务 ID。同内容需重拍时用不同的 take。输入文件路径相对于清单目录。可选字段有 model、resolution、refs、out_file 和 take。prompt_file 可替代 prompt。只使用可信清单，逐项检查附件。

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

第一行仅在本地生成计划，不上传。第二行允许本次最多提交两条新请求。只恢复或复用时改为 --max-new 0。

## 断线或卡住

默认使用已登录 Edge 中一个临时后台标签。普通窗口须保持打开。扩展不会另开窗口，文件通过本地校验后才请求关闭标签。失败时保留待恢复的页面。切到该标签可能暂停操作，回到其他标签后执行 resume。cleanup=closed 表示已关闭，detached 表示放弃控制并保留用户接手或已变化的标签，pending 表示本地文件已保存但关闭确认失败，此时用原 ID 执行 resume。用错误信息、终端的 `job=` 或 `doctor` 返回的 `pending` 找到任务编号，替换下面的 `JOB_ID`。

```powershell
aistudio status JOB_ID
aistudio resume JOB_ID --timeout 180
```

恢复需要原标签页、已保存的会话或本地下载文件。如果决定放弃，先在网页确认结果，再执行 `aistudio release JOB_ID --confirm` 释放占用。这个命令无法取消云端任务。只更换输出文件名会复用原任务，明确需要重新生成时才使用 `--take 2`。

| 提示 | 处理方法 |
| --- | --- |
| `extension_offline` | 检查个人资料和加载目录，运行 `doctor` 时点击扩展图标。升级后再次执行 `aistudio setup` 并重新加载扩展。 |
| `login_required`、`workspace_changed` | 手动重新登录，保持临时标签在原窗口中。 |
| `billing_unknown`、`permission_denied`、`quota` | 在网页核对密钥选择、权限或额度，条件不满足时停止。 |
| `model_unavailable` 或控件错误 | 运行 `models` 和 `inspect`，网页改版会影响自动化，控件主要适配英文界面。 |
| `foreground_required_render` | 自己切到专用页等结果显示，再切回原标签并执行 `resume`。 |

## 隐私

扩展与命令行通过本机回环地址配对，生成请求发送至 Google。请勿分享 `%LOCALAPPDATA%\aistudio-cli`，其中可能包含配对密钥、任务记录、私有会话链接和生成文件。上传时会替换原文件名，文件内容和内嵌元数据仍会发送。密钥泄露时运行 `aistudio setup --rotate` 并重新加载扩展。详见[隐私与安全](SECURITY.md)。

独立开源项目，与 Google 和 Microsoft 无隶属关系。请在获得许可的范围内使用。

[参与贡献](CONTRIBUTING.md) · [AGPL-3.0](LICENSE) · [许可说明](NOTICE)
