# AV Atlas

A one-stop Jav management platform supporting 115, Guangya, PikPak, and Emby.

Miyabi also supports local media scraping and subscriptions, and can serve as an underlying service for Emby and Jellyfin.

AV Atlas uses an avdanyu-based local catalogue to browse a poster wall from SQLite data on a NAS. It supports matched local videos, STRM playback, local trailers, and manual month and public LTX community updates; updates are not automatic.

[Telegram Channel](https://t.me/miyabi_cn) | [中文](README_CN.md)

> [!IMPORTANT]
> We strongly recommend deploying this project with AI. In mainland China, you can use [https://docker.1ms.run](https://docker.1ms.run) for Docker image acceleration.

## Project Preview

![Movies](./screenshots/ScreenShot_2026-09-19_131853_357.png)

![Actors](./screenshots/ScreenShot_2026-12-04_155917_922.png)

## Quick Start

The single-container image targets `linux/amd64`, including the Intel N100 UGREEN DXP4800. Prepare a NAS directory containing `avdanyu.db`, `avdanyu-index.db`, and optionally `translations.json`. These databases must be from the same snapshot; stop the data updater before exporting them. See the [local catalogue guide](README_AVDANYU.md) for a safe export. The image does not contain your database.

On UGOS Pro, open **Docker → Project → Create** and paste the following Compose configuration:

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
      AVDANYU_UID: "65534"
      AVDANYU_GID: "65534"
      # Optional: supplementary numeric group IDs, e.g. "100,101"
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

Replace `REPLACE_WITH_A_STRONG_PASSWORD` with a strong, unique password and change `source` to the actual existing NAS data directory. Do not share the configured password; escape `$` as `$$` in Compose. Change the left side of `18080:8080` if the NAS port is in use. If access is denied, ensure UID:GID `65534:65534` can read and write the directory, or set `AVDANYU_UID` and `AVDANYU_GID` to authorized numeric values. Do not apply the old catalogue service's `user:` to the whole container.

Deploy the project and confirm the single container is running and healthy. Open `http://<NAS-IP>:18080` and sign in to open the local catalogue. Other features remain available in the viewer's **Toolbox**. Manual data updates require write access to the catalogue directory and free space for retained database snapshots; Miyabi settings and image cache persist in the `miyabi-data` volume. The internal data service is not exposed separately. UGOS interfaces vary by version; see the [UGREEN Compose guide](https://support.ugnas.com/knowledgecenter/detail/article/en-US/411).

When migrating from the previous two-container setup, retain the existing project name, port, password, `miyabi-data` volume, database path and media mounts; keep a copy of the old Compose file for rollback. Do not delete the data volume or the source databases. After a successful GitHub Actions build, pull the `:single` image and redeploy the project to update. The old two-container `:latest` image is not overwritten. Existing containers and catalogue data do not update automatically. For manual updates, backups and rollback, see the [detailed guide](README_AVDANYU.md#手动更新与回滚). For an external connection, use a VPN or HTTPS reverse proxy and keep the access password enabled.

## Configuration

All settings are configured through environment variables. Defaults are used when a variable is unset; the listen address and data directory cannot be explicitly empty.

> [!IMPORTANT]
> Leaving `MIYABI_ACCESS_PASSWORD` empty disables the access gate. **We strongly recommend enabling it**, especially when the service is exposed to the public internet.

| Variable                 | Purpose                                                                 | Default                                               |
| ------------------------ | ----------------------------------------------------------------------- | ----------------------------------------------------- |
| `MIYABI_ACCESS_PASSWORD` | Web access password                                                     | Empty; access gate disabled                           |
| `MIYABI_TRUSTED_PROXIES` | Trusted proxy IPs or CIDRs used to identify client IPs, comma-separated | Empty; trust no proxies                               |
| `MIYABI_LOG_LEVEL`       | Log level: `debug`, `info`, `warn`, or `error`                          | `info`                                                |
| `MIYABI_LISTEN`          | HTTP listen address                                                     | `:8080`                                               |
| `MIYABI_DATA_DIR`        | SQLite and image cache directory                                        | `/app/data` in the container, `./data` for the binary |
| `MIYABI_EMBY_DIR`        | STRM and media export directory shared by Emby and Jellyfin             | `$MIYABI_DATA_DIR/emby`                               |

If deployed behind a reverse proxy such as nginx, set `MIYABI_TRUSTED_PROXIES` to the IP used by the proxy to connect to Miyabi so client IPs are identified correctly.

> [!NOTE]
> Emby and Jellyfin settings (STRM/metadata output directory, server address, API key, library path, etc.) and the Miyabi external service address are configured in the Web UI under Settings → Output Targets after startup; when the external address is left empty it is inferred from the listen port and LAN IP. The default output directory is `/app/data/emby` (host: `/path/to/data/emby`); mount it into the Emby and Jellyfin containers as a media library.

## FAQ

1. **Online playback goes black while audio or progress continues**

   The online player does not support the current video source. Switch the quality or use the local MPV player instead.

2. **Will Miyabi retry a failed offline download submission? Why can't I always cancel immediately?**

   An invalid magnet link creates no task. If the cloud drive rejects a submission and no earlier attempt is pending, the task shows as failed and you can cancel it immediately. For temporary errors, Miyabi retries each magnet up to five times, normally after intervals of 1, 2, 4, 8, and 16 minutes. The drive may require a longer wait when rate limiting applies. Restarting Miyabi preserves the retry count.

   A timed-out request may have reached the drive. Miyabi checks the drive's task list before trying again. If retries stop while the outcome is still unknown, check the task in the drive's app before selecting **Cancel**. If the task still doesn't appear, select **Cancel** again at least 10 minutes after your first cancellation request to close the local record.

3. **Playing a Guangya movie fails, or SenPlayer reports it cannot get the playback stream?**

   Guangya does not support transcoding (HTTP 502 from `/api/play/qualities` is expected) and rate-limits URL generation and downloads by source IP. On a server, proxy the URL-generation API and Emby/Jellyfin media fetching, or use a 302 redirect proxy (e.g. fntv-proxy) so the client downloads the direct link.

4. **Actor gallery images do not load, or logs show `resolved to private/loopback IP 198.18.0.x`?**

   When Clash / mihomo on the server runs TUN with DNS in `fake-ip` mode, source domains (such as `av-league.com` and `minnano-av.com`) resolve to Fake-IP addresses in `198.18.0.0/15`. Miyabi's SSRF protection rejects private/loopback addresses, so the actor gallery endpoint returns 500; avatars, scraping, and actor enrichment may also fail. Change mihomo's `dns.enhanced-mode` to `redir-host` (or exclude the affected domains in `fake-ip-filter`) so domains resolve to real public IPs, then reload mihomo and refresh the page.

## NSFW Warning

This software may contain nudity, violence, sexual content, or other offensive material. Do not use it in public places to avoid unnecessary conflict.

## Acknowledgements

Thanks to [莫愁](https://github.com/zk020106) for the token and [老罗](https://github.com/luoqiz) for the 115 account.

This project references parts of [javdb-cli](https://github.com/FlanChanXwO/javdb-cli). Thanks also to the [LinuxDO](https://linux.do) community for its support.

## Disclaimer

This project is intended for learning, research, and technical exchange only. The project author is not affiliated with any third-party service, application, or content provider.
Users are responsible for complying with local laws and regulations and applicable terms of service. Any legal, copyright, account, data, or financial risks arising from the use of this project are borne solely by the user.

## License

[GNU GPL v3](./LICENSE)
