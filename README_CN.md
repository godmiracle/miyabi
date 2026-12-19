# Miyabi

一站式 Jav 管理平台。

Miyabi 支持直接对接 115、光鸭、PikPak 和本地影片进行刮削、订阅，也可作为底层服务为 Emby / Jellyfin 提供支持。

本 Fork 增加了基于 avdanyu SQLite 数据的本地作品海报墙，适合部署在 NAS。此数据源的播放对接和自动更新尚未实现。

[Telegram Channel](https://t.me/miyabi_cn) | [English](README.md)

> [!IMPORTANT]
> 强烈建议您使用 AI 部署本项目，国内可使用 [https://docker.1ms.run](https://docker.1ms.run) 进行镜像加速。

## 项目预览

![影片](./screenshots/ScreenShot_2026-09-19_131853_357.png)

![演员](./screenshots/ScreenShot_2026-12-04_155917_922.png)

## 快速开始

当前发布的镜像适用于 `linux/amd64`，包括 Intel N100 群晖。先在 NAS 准备数据目录，放入同一份快照的 `avdanyu.db`、`avdanyu-index.db`，以及可选的 `translations.json`。导出前请停止原数据更新；安全导出方法见[本地作品部署说明](README_AVDANYU.md)。

创建 `docker-compose.yml` 文件：

```yaml
services:
  miyabi:
    image: "ghcr.io/godmiracle/miyabi-avdanyu:${MIYABI_IMAGE_TAG:-latest}"
    restart: unless-stopped
    ports:
      - "${MIYABI_PORT:-8080}:8080"
    environment:
      MIYABI_ACCESS_PASSWORD: "${MIYABI_ACCESS_PASSWORD:?请在 .env 中设置访问密码}"
      MIYABI_AVDANYU_URL: http://avdanyu:8090
      MIYABI_AVDANYU_COVER_HOSTS: "${MIYABI_AVDANYU_COVER_HOSTS:-}"
    volumes:
      - miyabi-data:/app/data
    depends_on:
      - avdanyu

  avdanyu:
    image: "ghcr.io/godmiracle/miyabi-avdanyu-catalogue:${MIYABI_IMAGE_TAG:-latest}"
    restart: unless-stopped
    user: "${AVDANYU_UID:-65534}:${AVDANYU_GID:-65534}"
    volumes:
      - type: bind
        source: "${AVDANYU_DATA_DIR:?请在 .env 中设置数据目录的绝对路径}"
        target: /data
        read_only: true

volumes:
  miyabi-data:
```

在同一目录创建 `.env`，将数据目录改为你的实际路径，**将密码替换为自己设置的强密码**：

```dotenv
AVDANYU_DATA_DIR=/volume1/docker/miyabi/avdanyu-data
MIYABI_ACCESS_PASSWORD=请替换成自己的强密码
```

不要分享或上传 `.env`。数据服务需要有权读取 NAS 数据目录；如果权限不足，可在 `.env` 中设置有读取权限的 `AVDANYU_UID` 和 `AVDANYU_GID`。

拉取镜像并启动：

```bash
docker compose pull && docker compose up -d
```

启动后访问 `http://<NAS-IP>:8080`，登录后进入「探索」。作品数据目录只读挂载；Miyabi 的配置与图片缓存保存在 `miyabi-data` 数据卷中，数据服务不会单独暴露端口。

后续 GitHub Actions 构建成功后，可执行相同命令更新：

```bash
docker compose pull && docker compose up -d
```

仓库不包含你的作品数据库；仓库代码更新后，已运行的容器也不会自动更新。异地访问建议使用 VPN 或 HTTPS 反向代理，并保留访问密码。

## 启动配置

所有配置通过环境变量设置，未设置时使用默认值；监听地址和数据目录不能显式设为空。

> [!IMPORTANT]
> `MIYABI_ACCESS_PASSWORD` 留空会关闭门禁。**强烈建议您开启门禁**，尤其是在公网访问时。

| 环境变量                 | 用途                                                   | 默认值                                  |
| ------------------------ | ------------------------------------------------------ | --------------------------------------- |
| `MIYABI_ACCESS_PASSWORD` | Web 入口访问密码                                       | 空，关闭门禁                            |
| `MIYABI_TRUSTED_PROXIES` | 可信代理 IP 或 CIDR，用于识别客户端 IP，多个用逗号分隔 | 空，不信任任何代理                      |
| `MIYABI_LOG_LEVEL`       | 日志级别，可选 `debug`、`info`、`warn`、`error`        | `info`                                  |
| `MIYABI_LISTEN`          | HTTP 监听地址                                          | `:8080`                                 |
| `MIYABI_DATA_DIR`        | SQLite 与图片缓存目录                                  | 容器内为 `/app/data`，二进制为 `./data` |
| `MIYABI_EMBY_DIR`        | STRM 与媒体导出目录（Emby / Jellyfin 共用）            | `$MIYABI_DATA_DIR/emby`                 |

部署在 nginx 等反向代理后面时，需将反向代理连接 Miyabi 时使用的 IP 填入 `MIYABI_TRUSTED_PROXIES`，以便正确识别客户端 IP。

> [!NOTE]
> Emby 与 Jellyfin 相关配置（STRM/元数据输出目录、服务器地址、API Key、媒体库路径等）及「Miyabi 对外服务地址」均在服务启动后通过 Web 界面「设置」→「输出目标」配置；对外服务地址留空时默认根据监听端口和局域网 IP 自动推导。默认输出目录为 `/app/data/emby`（宿主机 `/path/to/data/emby`），可同时挂载至 Emby 与 Jellyfin 容器作为媒体库。

## 常见问题

1. **在线播放时黑屏，但有声音或有进度**

   在线播放器不支持当前视频源。请切换画质，或改用本地 MPV 播放器解决。

2. **离线下载提交失败后会重试吗？为什么有时无法立即取消？**

   磁力格式无效时不会创建任务。网盘明确拒绝且没有待确认的提交时，任务会显示失败，可立即取消。遇到临时故障，Miyabi 对同一条磁力最多再试 5 次，默认间隔为 1、2、4、8、16 分钟。网盘限流时可能需要等得更久，重启不会重置次数。

   如果提交超时，网盘可能已经接收了任务。Miyabi 会先核对网盘列表。若自动重试已停止但结果仍未确认，请先在网盘客户端核对任务，再点击「取消」。若网盘列表中始终找不到该任务，从首次点击「取消」起等满 10 分钟后，再次点击即可强制结束本地记录。

3. **播放光鸭影片失败，或 SenPlayer 提示「获取播放流失败」？**

   光鸭不支持转码（`/api/play/qualities` 返回 502 属正常），且会按来源 IP 对取链和下载限速：服务器场景需为取链配置代理并让 Emby / Jellyfin 等拉流流量走代理，或通过 302 反代（如 fntv-proxy）让客户端直接下载直链。

4. **演员图集不显示，或日志出现 `resolved to private/loopback IP 198.18.0.x`？**

   服务器上的 Clash / mihomo 开启 TUN 且 DNS 为 `fake-ip` 模式时，来源站域名（如 `av-league.com`、`minnano-av.com` 等）会被解析到 `198.18.0.0/15` 的 Fake-IP。Miyabi 的 SSRF 防护会拒绝访问私有/回环地址，导致演员图集接口返回 500，头像、刮削和演员资料补全也可能失败。将 mihomo 的 `dns.enhanced-mode` 改为 `redir-host`（或在 `fake-ip-filter` 中排除相关域名），使域名解析为真实公网 IP，重载 mihomo 后刷新页面即可。

## NSFW 警告

本软件可能存在裸露、暴力、色情或冒犯等不适宜公众场合的内容，请勿在公共场合使用本软件，避免不必要的纷争。

## 致谢

感谢 [莫愁](https://github.com/zk020106) 的 token，感谢 [老罗](https://github.com/luoqiz) 的 115 账号。

本项目参考了 [javdb-cli](https://github.com/FlanChanXwO/javdb-cli) 的部分实现，同时感谢社区 [LinuxDO](https://linux.do) 的帮助。

## 免责声明

本项目仅供学习、研究和技术交流使用。项目作者与任何第三方服务、原始应用或内容提供方无关。
使用者应自行遵守当地法律法规及相关服务条款。因使用本项目产生的任何法律、版权、账号、数据或财务风险均由使用者自行承担。

## License

[GNU GPL v3](./LICENSE)
