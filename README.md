# 知行册 Screen to Guide

**把教学视频变成一份可以跟着操作的图文手册。**

看完 40 分钟的 Docker 教程，轮到自己动手时，才发现电脑的 80 端口已经被占用了。你记得命令里有个 `-p 80:80`，却想不起该改哪一个 `80`。为了确认一个参数，又得来回拖进度条。

知行册是一个 Agent Skill。装好后，把视频文件或支持的公开链接发给智能体，它会按章节整理讲解、操作步骤和关键截图。你可以复制核对过的命令，也可以点时间回看当时的操作。视频播到章末会自动暂停，方便你切回自己的窗口接着做。

手册可以离线阅读，适合做课程笔记、软件培训和工作交接。分析软件录屏时，知行册支持在本机运行 [Qwen3.5 和 Qwen3.8](#选择本地模型)。

[查看 Docker 教程](examples/docker-guide/README.md) · [下载安装包](https://github.com/Andonis75/screen-to-guide/releases/latest) · [快速开始](#快速开始)

## 用知行册跟着学 Docker

技术爬爬虾的 [Docker 实战教程](https://www.bilibili.com/video/BV1THKyzBER6/)长 39 分 28 秒。知行册整理出 12 章，收录了 56 段命令、代码和配置。

![知行册生成的 Docker 手册第 4 章，左侧是章节目录，右侧有播放本章、操作步骤、复制命令和回看入口](examples/docker-guide/docker-chapter.png)

翻到第 4 章就能找到 `-p 80:80` 的用法。冒号左边是电脑上的端口，右边是容器里的端口。电脑上的 80 被占用时，**只改左边的数字**。比如 8080 空闲，就写成 `-p 8080:80`，再打开 `http://localhost:8080`。

在手册的 Windows 操作步骤里点 **回看 00:12:52**，就能看到老师输入命令的画面。视频播到 **13:02** 停下。点 **重播本章**，就会从 **09:34** 开始播放。

[查看 12 章目录和操作示例](examples/docker-guide/README.md) · [回到原课 12:52](https://www.bilibili.com/video/BV1THKyzBER6/?t=772)

## 快速开始

在[下载页](https://github.com/Andonis75/screen-to-guide/releases/latest)选择文件名以 `screen-to-guide-v` 开头的 ZIP，解压到空间充足的磁盘。

想先体验章节回放和查看原图，可以用浏览器打开 `examples\synthetic-guide\guide.html`。这是一个独立的 9 秒演示，无需安装 Python 或下载模型。

### 1. 在 Windows 上安装知行册

安装 [Python 3.11](https://www.python.org/downloads/windows/) 和 [FFmpeg](https://ffmpeg.org/download.html)。确保能在 PowerShell 里运行 `python`、`ffmpeg` 和 `ffprobe`。也可以把 `ffmpeg.exe` 和 `ffprobe.exe` 放进项目的 `.runtime\bin\`。

在包含 `SKILL.md` 的 `screen-to-guide` 文件夹里打开 PowerShell，运行下面两条命令。

```powershell
.\scripts\run.ps1 --setup
.\scripts\run.ps1 --doctor
```

第一条命令安装依赖，第二条检查环境。确认 `ok` 为 `true`，再根据[视频类型](#选择本地模型)准备需要的模型。Python 环境、模型和缓存都保存在项目的 `.runtime\` 目录里。

### 2. 把知行册添加到 Codex

首次安装时，在同一个 PowerShell 窗口运行以下命令。这样 Codex 就能找到知行册，模型也能留在原来的磁盘上。

```powershell
$skillSource = (Get-Location).Path
$skillTarget = Join-Path $env:USERPROFILE '.codex\skills\screen-to-guide'
New-Item -ItemType Directory -Force -Path (Split-Path $skillTarget) | Out-Null
New-Item -ItemType Junction -Path $skillTarget -Target $skillSource
```

这个链接指向当前文件夹，请保留它的位置。已安装过知行册的用户可以直接更新原目录，保留 `.runtime\`。其他支持 Agent Skills 的工具，请按各自的安装方式导入整个 `screen-to-guide` 文件夹。

### 3. 生成第一份手册

在 Codex 里打开一个新会话，把下面的路径换成自己的视频文件和输出目录。

> 用 `$screen-to-guide` 把 `D:\视频\Docker.mp4` 整理成图文手册，保存到 `D:\手册\Docker`。按章节讲清楚每一步在哪儿操作、输入什么、做完会看到什么。保留关键截图和可以复制的命令。

完成后，用浏览器打开 `D:\手册\Docker\guide.html`，从左侧目录选一章开始跟做。

也可以发公开视频链接。首次使用前，先[安装 yt-dlp 下载组件](references/usage.md#可选公开链接获取)。知行册会下载视频和可用字幕，再在本机处理。下载时会选择平台允许的最高清晰度，最高 1080p。如果链接只能下载预览片段，请改用完整的视频文件。

单个视频最长 **2 小时**，最大 **8 GiB**。处理长视频时，给音频、截图和回放视频留出磁盘空间。任务中断后，可以让智能体[从上次停下的地方继续提取素材](references/usage.md#教学材料字幕优先与恢复处理)。

## 选择本地模型

**整理教学视频不需要下载 Qwen。** 同一文件夹里有完整的 `Docker.srt` 或 `Docker.zh.vtt` 时，知行册会优先读取它们来整理 `Docker.mp4`。如果只有画面上的字幕，或者字幕文件不完整，就需要用 Whisper 在本机转写讲解。第一次用 Whisper 时运行下面的命令。

```powershell
.\scripts\run.ps1 --prepare-model --kind asr
```

**软件录屏支持 Qwen3.5 和 Qwen3.8。** 两款视觉模型都通过 Intel OpenVINO 在本机运行，负责识别画面里的弹窗、按钮和选项状态。智能体根据这些信息和操作顺序编写手册。只需下载其中一款。

| 模型 | 首次下载 | 适用场景 |
| --- | ---: | --- |
| Qwen3.5-4B INT4 | 约 3.58 GB | 默认使用。日常整理录屏或电脑内存有限时选它。 |
| Qwen3.8-27B INT4 | 约 15.97 GB | 需要复查相似弹窗里的选项，且电脑内存充足时选它。 |

选择默认的 Qwen3.5 时，运行下面的命令。

```powershell
.\scripts\run.ps1 --prepare-model --model-id qwen3.5
```

<details>
<summary>用 Qwen3.8 复查录屏中的一张截图</summary>

即使只看一张图，Qwen3.8 也需要加载完整模型。先运行下面的命令，查看 `models.vlm.windows_memory.warning`。如果提示内存不足，建议用 Qwen3.5。

```powershell
.\scripts\run.ps1 --doctor --model-id qwen3.8
```

内存充足时，下载模型，再用安装包里 9 秒演示的第 3 张截图试跑。

```powershell
.\scripts\run.ps1 --prepare-model --model-id qwen3.8
.\scripts\run.ps1 ".\examples\synthetic-guide\source.mp4" --model-id qwen3.8 --low-memory --max-frames 3 --only-frame 3
```

在输出目录打开 `guide.html`，对照截图里的文件名 `星河示例项目.pdf` 和“已生成”状态。`steps.json` 中的 `processing.model` 会记录实际使用的模型。处理自己的录屏时，也要向智能体说明使用 Qwen3.8，或在分析命令里加上 `--model-id qwen3.8`。

[模型选择与内存说明](references/usage.md#选择软件录屏的视觉模型) · [本地运行记录](docs/validation.md)

</details>

## 阅读、编辑和分享手册

| 用途 | 文件 |
| --- | --- |
| 边看边做，查看原图、回放或打印成 PDF | 用浏览器打开 `guide.html` |
| 修改文字或导入知识库 | 打开 `guide.md`，保留它引用的图片 |
| 用程序读取章节、步骤和时间 | 教学视频用 `lesson.json`，软件录屏用 `steps.json` |

分享给同事时，**把整个输出文件夹打包**。对方解压后打开 `guide.html` 就能阅读。只发 HTML 文件，截图和回放视频会加载失败。

截取画面、识别文字和转写语音都在本机完成。写手册时是否调用在线服务，取决于你用的智能体。知行册会保留录屏里的原始内容，分享前请检查账号、密钥和个人信息。

## 使用说明与开发文档

<details>
<summary>用命令行提取教学视频的字幕、截图和画面文字</summary>

在项目目录里运行以下命令。没有可用字幕时，需要先准备上面的 Whisper 模型。

```powershell
.\.runtime\venv\Scripts\python.exe -X utf8 scripts/prepare_lesson.py `
  "D:\视频\Docker.mp4" --output-dir "D:\手册\Docker"
```

这个命令只提取素材。要生成完整手册，还需要智能体整理讲解、核对步骤并生成页面。提取过程如果中断，保留原来的输入文件和输出目录，在同一条命令末尾加上 `--resume` 即可继续。

</details>

- [用命令行处理录屏、指定字幕和排查错误](references/usage.md)
- [把教学视频整理成手册](references/teaching-guide.md) · [核对命令和参数](references/command-evidence.md)
- [Intel OpenVINO 在知行册中的用途](docs/technical-design.md) · [测试记录](docs/validation.md)
- [Skill 使用规则](SKILL.md) · [运行测试和打包](docs/development.md) · [反馈问题](https://github.com/Andonis75/screen-to-guide/issues)

项目代码和文档采用 [MIT 许可证](LICENSE)。第三方代码和模型的许可见[第三方说明](THIRD_PARTY_NOTICES.md)。
