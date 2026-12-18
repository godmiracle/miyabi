# Miyabi 本地作品展示

本目录基于 Miyabi，增加了读取 avdanyu 本地 SQLite 数据的探索页面。页面支持作品海报、中文标题、搜索、按收录年份筛选、分页和详情；右上角可切换回原有的 JavDB 探索功能。

本阶段只做展示，不扫描 STRM，不播放视频，不自动更新作品数据。作品封面主要使用数据库中的在线地址，需要容器能够访问图片来源；没有封面或图片访问失败时显示占位图。

封面由 NAS 向图片来源请求，图片站点会看到 NAS 的出口地址和被请求的图片地址。

为保护 NAS 内网，封面代理默认只接受当前数据中使用的 DMM、MGStage 和 Web Archive 域名。将来数据使用新图片域名时，可在 `.env` 的 `MIYABI_AVDANYU_COVER_HOSTS` 中填写经确认可信的完整域名，多个域名用英文逗号分隔；未列入的域名会显示占位图。

## 需要的数据

准备一个放在 NAS 本地磁盘上的目录，包含：

```text
作品数据目录/
├── avdanyu.db
├── avdanyu-index.db
└── translations.json       # 可选，用于显示和搜索中文标题
```

`avdanyu.db` 和 `avdanyu-index.db` 必须来自同一版本。复制前先停止正在修改这两份数据库的服务，再使用下面的工具通过 SQLite 备份机制导出副本，避免遗漏 WAL 中尚未合并的数据。**两个数据库分别备份，因此必须先停止更新，保证它们属于同一版本。** 数据目录会以只读方式挂载，展示服务不会更新源数据库。更新数据副本或翻译后，请重启数据服务。

在本机停止 avdanyu 数据更新后，可用系统 Python 执行：

```bash
python3 avdanyu_catalogue/export_snapshot.py /原始/avdanyu-data /一个尚不存在的副本目录
```

将导出的副本目录复制到 NAS。工具不会覆盖已有目录，也不会修改原始数据库；如果导出中断，请换一个不存在的目录重试。

当前项目的数据位于上一级 `avdanyu-data/`；请复制数据，不要把已有数据库或影片移入容器内部。此阶段不需要挂载 STRM 或预告片目录。

## 群晖 Docker 部署

先将完整的 `miyabi-avdanyu` 项目目录复制到 NAS，再在 NAS 的 Container Manager 或有 Docker Compose 的终端中，使用该目录的 `compose.avdanyu.yml`。构建需要访问 Docker 镜像与项目依赖源。

在本目录创建 `.env`，填写实际路径和自行设置的密码，例如：

```dotenv
AVDANYU_DATA_DIR=/NAS/作品数据目录
MIYABI_ACCESS_PASSWORD=自行设置的访问密码
# 可选，默认为 8080
MIYABI_PORT=8080
# 可选：设置能够读取数据目录的 NAS 用户和用户组数字 ID
# AVDANYU_UID=1026
# AVDANYU_GID=100
```

不要分享 `.env` 或其中的密码。若数据服务提示权限不足，请检查挂载目录及文件的读取权限，并按需填写该用户的 UID、GID。

在本目录执行：

```bash
docker compose -f compose.avdanyu.yml up --build -d
```

打开 `http://NAS地址:8080`，登录后进入“探索”。Miyabi 的配置与图片缓存保存在 Docker 的 `miyabi-data` 卷中；两个 SQLite 文件与翻译文件仍保存在 NAS 的挂载目录。数据服务不单独暴露端口。

远程使用时，应通过 VPN 或配置 HTTPS 的反向代理访问，并保留 Miyabi 访问密码。不要把数据服务单独暴露到外网。

## 数据服务本地检查

只检查本地数据接口，无需安装 Python 第三方包：

```bash
cd avdanyu_catalogue
python3 -m unittest -v test_server.py
python3 server.py --data-dir /数据目录 --host 127.0.0.1 --port 8090
```

服务仅提供作品列表和详情接口，本身没有登录功能；单独运行时仅监听本机，请勿直接暴露到外网。

前端和 Miyabi 服务的构建、测试方式沿用上游项目。构建前按上游要求准备 Go、Node.js 和 pnpm，或使用 Docker 构建。
