# AV Atlas

一站式 Jav 管理平台。

Miyabi 支持直接对接 115、光鸭、PikPak 和本地影片进行刮削、订阅，也可作为底层服务为 Emby / Jellyfin 提供支持。

本 Fork 增加了基于 avdanyu SQLite 数据的本地作品海报墙，适合部署在 NAS，并支持播放匹配到的本地视频和 STRM；可手动抓取月份增量和同步公共 LTX 池，不自动更新。

[Telegram Channel](https://t.me/miyabi_cn) | [English](README.md)

> [!IMPORTANT]
> 强烈建议您使用 AI 部署本项目，国内可使用 [https://docker.1ms.run](https://docker.1ms.run) 进行镜像加速。

## 项目预览

![影片](./screenshots/ScreenShot_2026-09-19_131853_357.png)

![演员](./screenshots/ScreenShot_2026-12-04_155917_922.png)

## 快速开始

当前发布的镜像适用于 `linux/amd64`，包括 Intel N100 的绿联 DXP4800。以下示例使用 UGOS Pro 的 Docker 项目界面；其他 NAS 也可参考 Compose 配置。

### 1. 准备作品数据

在 NAS 上准备一个数据目录，放入同一份快照的 `avdanyu.db`、`avdanyu-index.db`，以及可选的 `translations.json`。导出前请停止原数据更新；安全导出方法见[本地作品部署说明](README_AVDANYU.md)。数据库不包含在镜像或仓库中。

### 2. 创建 Docker 项目

在绿联应用中心打开 **Docker → 项目 → 创建**，填写项目名称，然后将下面配置粘贴到 Compose 编辑框：

```yaml
services:
  miyabi:
    image: ghcr.io/godmiracle/miyabi-avdanyu:single
    restart: unless-stopped
    stop_grace_period: 30s
    ports:
      - "18080:8080"
    environment:
      MIYABI_ACCESS_PASSWORD: "REPLACE_WITH_A_STRONG_PASSWORD"
      # 按需改成可读写作品数据的 NAS 用户和用户组数字 ID
      AVDANYU_UID: "65534"
      AVDANYU_GID: "65534"
      # 旧数据服务使用 group_add 时，按需填写数字组 ID，例如 "100,101"
      # AVDANYU_GROUPS: "100,101"
    volumes:
      - miyabi-data:/app/data
      - type: bind
        source: "/volume1/docker/miyabi/avdanyu-data"
        target: /data
        read_only: false

volumes:
  miyabi-data:
```

部署前请修改：

- 将 `REPLACE_WITH_A_STRONG_PASSWORD` 换成自己的强密码；不要分享包含真实密码的配置或截图。密码中的 `$` 需在 Compose 中写成 `$$`。
- 将 `source` 的示例路径换成绿联文件管理器中**实际存在的数据目录路径**，不要直接照搬 `/volume1`。
- `18080` 是 NAS 访问端口；如已被占用，可修改左侧端口。容器内数据服务默认使用 `65534:65534`；手动更新需要读写权限，若出现权限错误，请将 `AVDANYU_UID` / `AVDANYU_GID` 改为有读写权限的数字 ID 或在文件管理器调整目录权限。不要将旧数据服务的 `user:` 原样放到整个容器上。

点击「立即部署」，等待一份镜像下载完成，并在 Docker 的「容器」页面确认 `miyabi` 运行且健康。浏览器访问 `http://<NAS-IP>:18080`，输入密码后直接进入本地作品墙；其他功能从顶部「工具箱」进入。为支持手动更新，作品数据目录以读写方式挂载；Miyabi 配置与图片缓存保存在 `miyabi-data` 数据卷中，容器内数据服务只监听本机，不单独暴露端口。界面名称可能随 UGOS Pro 版本不同，详见[绿联官方指南](https://support.ugnas.com/knowledgecenter/detail/article/zh-CN/411)。

**从旧双容器迁移：**先备份现有 Compose 配置，停止旧项目，在原项目中更新 Compose 并重新部署；保留原有端口、密码、`miyabi-data:/app/data` 数据卷、作品数据 `source` 路径，以及原有媒体挂载。你的媒体目录如果原来是 `/volume1/A1/115:/mnt/media`，请在新 `miyabi` 的 `volumes` 中原样保留这一行；如已有 `MIYABI_AVDANYU_MEDIA_DIR`，也保留原值。确认旧 `avdanyu` 容器已停止，不要勾选删除数据卷或删除原数据库；保留旧配置与镜像可用于回滚。更详细的迁移步骤见[单容器迁移说明](README_AVDANYU.md#从旧双容器迁移)。

### 3. 更新与数据说明

GitHub Actions 构建成功后，在绿联 Docker 中拉取 `:single` 镜像并重新部署项目；已运行的容器不会随着仓库更新而自动更新。旧双容器使用的 `:latest` 不会被单容器版本覆盖。作品墙「工具箱 → 数据更新」可手动抓取月份新增作品和获取公共 LTX 池；需作品数据目录可写并预留空间，源站网络或人机验证可能影响抓取。备份、限制和回滚见[数据更新说明](README_AVDANYU.md#手动更新与回滚)。异地访问建议使用 VPN 或 HTTPS 反向代理，并保留访问密码。

如需使用「只看本地」和网页播放，还需把 NAS 的 STRM／视频目录只读挂载到 `miyabi` 容器，并设置 `MIYABI_AVDANYU_MEDIA_DIR`；完整 Compose 片段及扫描说明见[本地筛选配置](README_AVDANYU.md#配置只看本地)。不需要给容器启用 `privileged`，也不需要复制媒体文件。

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
