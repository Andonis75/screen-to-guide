# Docker 实战手册节选

这份手册根据技术爬爬虾的[《40分钟的Docker实战攻略，一期视频精通Docker》](https://www.bilibili.com/video/BV1THKyzBER6/)整理，原课时长 39 分 28 秒。

下面节选了知行册生成的第 4、7、9 章。截图、命令和代码均来自这份手册。点击时间可以在哔哩哔哩回看对应片段。使用本地手册时，视频会在章末自动暂停。

[运行 nginx](#在浏览器里打开-nginx-欢迎页) · [恢复容器](#重新启动已经停止的容器) · [制作镜像](#把-fastapi-程序做成镜像) · [全部 12 章](#课程目录)

## 在浏览器里打开 nginx 欢迎页

第 4 章先在 Ubuntu 上启动容器，再切到 Windows 演示端口映射。用 Windows 的读者可以直接从下面这一步开始。

![第 4 章的 Windows 操作步骤，包含 PowerShell 命令、访问地址和原片时间](docker-port.png)

**Windows PowerShell · [12:52](https://www.bilibili.com/video/BV1THKyzBER6/?t=772)**

启动 Docker Desktop，确认使用的是 Linux 容器，电脑的 80 端口也空闲。下面是视频里的命令。

```powershell
docker run -p 80:80 nginx
```

左边的 `80` 是电脑上用来接收请求的端口，右边的 `80` 是容器里 nginx 监听的端口。保持 PowerShell 窗口打开，在同一台电脑的浏览器里访问 `http://localhost:80`。原课 [12:58](https://www.bilibili.com/video/BV1THKyzBER6/?t=778) 显示了 **Welcome to nginx!**。

**只在本机练习时**，可以把 `-p 80:80` 改成 `-p 127.0.0.1:8080:80`，再访问 `http://127.0.0.1:8080`。这样也能避开被占用的 80 端口，前提是 8080 空闲。原课的写法默认会向其他设备开放端口，详见 [Docker 端口映射说明](https://docs.docker.com/engine/network/port-publishing/)。

<details>
<summary>Ubuntu 上查看正在运行的容器</summary>

在已经启动 Docker Engine 的 Ubuntu 电脑上打开 Bash。原课 [09:54](https://www.bilibili.com/video/BV1THKyzBER6/?t=594) 在前台启动了 nginx。

```bash
sudo docker run nginx
```

当前窗口会持续显示日志。另开一个终端，像 [10:12](https://www.bilibili.com/video/BV1THKyzBER6/?t=612) 那样查看正在运行的容器。

```bash
sudo docker ps
```

找到 `IMAGE` 为 `nginx` 的那一行。记下它的 `CONTAINER ID`，后面可以用它查找同一个容器。

</details>

## 重新启动已经停止的容器

第 7 章里，老师停掉一个容器后，再用 `docker ps` 就找不到它了。加上 `-a`，就能看到已经停止的容器。

![第 7 章中，查看容器可以直接复制命令，启动容器要先替换模板里的 CONTAINER_ID](docker-start.png)

**Ubuntu Bash · [20:18](https://www.bilibili.com/video/BV1THKyzBER6/?t=1218)**

```bash
sudo docker ps -a
```

找到要恢复的那一行，确认状态是 `Exited`，复制第一列的容器 ID。

**Ubuntu Bash · [20:30](https://www.bilibili.com/video/BV1THKyzBER6/?t=1230)**

下面是模板。先把 `CONTAINER_ID` 换成刚复制的 ID，再执行。

```bash
sudo docker start CONTAINER_ID
```

再运行一次 `sudo docker ps -a`。如果同一个 ID 的状态变成了 `Up`，原来的容器就恢复运行了。用 `docker run` 会另外创建一个容器。详见 [Docker 的 start 命令](https://docs.docker.com/reference/cli/docker/container/start/)。

## 把 FastAPI 程序做成镜像

第 9 章把一个 Python 程序打包成 Docker 镜像。先新建一个空文件夹，把下面三个文件都保存在里面。

![第 9 章把 Dockerfile 文件内容和在 PowerShell 里运行的构建命令分开列出](docker-build.png)

**1. 保存三个文件**

`main.py` 定义一个简单的网页接口。原课 [25:12](https://www.bilibili.com/video/BV1THKyzBER6/?t=1512)。

```python
from fastapi import FastAPI
import uvicorn

app = FastAPI()

@app.get("/")
def read_root():
    return {"Hello": "World"}

if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)
```

`requirements.txt` 列出程序需要的两个 Python 包。原课 [25:16](https://www.bilibili.com/video/BV1THKyzBER6/?t=1516)。

```text
fastapi
uvicorn
```

`Dockerfile` 告诉 Docker 用哪个 Python 版本、怎样安装依赖、启动时运行哪个文件。文件名没有扩展名。原课 [26:58](https://www.bilibili.com/video/BV1THKyzBER6/?t=1618) 和 [27:16](https://www.bilibili.com/video/BV1THKyzBER6/?t=1636)。

```dockerfile
FROM python:3.13-slim
WORKDIR /app
COPY . .
RUN pip install -r requirements.txt
EXPOSE 8000
CMD ["python3", "main.py"]
```

**2. 构建镜像 · [27:40](https://www.bilibili.com/video/BV1THKyzBER6/?t=1660)**

在放这三个文件的文件夹里打开 Windows PowerShell，确认 Docker Desktop 已启动并使用 Linux 容器。

```powershell
docker build -t docker_test .
```

最后的 `.` 不能漏。它告诉 Docker 在[当前文件夹](https://docs.docker.com/build/concepts/context/)里找构建所需的文件。构建完成后，镜像名为 `docker_test`。

**3. 启动程序 · [27:57](https://www.bilibili.com/video/BV1THKyzBER6/?t=1677)**

确认本机 8000 端口空闲。下面是视频里的命令。只在本机练习时，可以把端口参数改成 `-p 127.0.0.1:8000:8000`。

```powershell
docker run -d -p 8000:8000 docker_test
```

在浏览器打开 `http://127.0.0.1:8000`，看到 `{"Hello":"World"}` 就说明请求已经到达容器里的程序。

## 课程目录

| 章节 | 回看原课 | 主要内容 |
| ---: | --- | --- |
| 1 | [00:00](https://www.bilibili.com/video/BV1THKyzBER6/?t=0) | 区分镜像、容器和镜像仓库 |
| 2 | [01:20](https://www.bilibili.com/video/BV1THKyzBER6/?t=80) | 在 Ubuntu、Windows 或 macOS 上安装 Docker |
| 3 | [04:09](https://www.bilibili.com/video/BV1THKyzBER6/?t=249) | 拉取 nginx 镜像，检查版本和处理器架构 |
| 4 | [09:34](https://www.bilibili.com/video/BV1THKyzBER6/?t=574) | [运行 nginx，在浏览器里打开欢迎页](#在浏览器里打开-nginx-欢迎页) |
| 5 | [13:02](https://www.bilibili.com/video/BV1THKyzBER6/?t=782) | 把网页文件保存在电脑的目录或 Docker 卷里 |
| 6 | [16:55](https://www.bilibili.com/video/BV1THKyzBER6/?t=1015) | 设置环境变量、容器名和重启策略 |
| 7 | [19:35](https://www.bilibili.com/video/BV1THKyzBER6/?t=1175) | [找到并重新启动已经停止的容器](#重新启动已经停止的容器) |
| 8 | [22:04](https://www.bilibili.com/video/BV1THKyzBER6/?t=1324) | 进入运行中的容器，修改 nginx 网页 |
| 9 | [24:45](https://www.bilibili.com/video/BV1THKyzBER6/?t=1485) | [把 FastAPI 程序做成镜像](#把-fastapi-程序做成镜像) |
| 10 | [29:17](https://www.bilibili.com/video/BV1THKyzBER6/?t=1757) | 让同一网络中的容器通过名称互相访问 |
| 11 | [33:32](https://www.bilibili.com/video/BV1THKyzBER6/?t=2012) | 用 Compose 一起启动和管理多个服务 |
| 12 | [38:33](https://www.bilibili.com/video/BV1THKyzBER6/?t=2313) | 回顾从拉取镜像、启动容器到排查故障的过程 |

[返回知行册首页](../../README.md) · [用自己的视频生成手册](../../README.md#快速开始)
