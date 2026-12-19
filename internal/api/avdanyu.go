package api

import (
	"encoding/json"
	"io"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"strings"
	"time"

	"github.com/gin-gonic/gin"
)

var avdanyuDetailPath = regexp.MustCompile(`^/works/([0-9]+|w1_[0-9a-f]{64})$`)

// avdanyuCatalogueHandler exposes only the catalogue's read-only endpoints.
// Authentication remains on Miyabi, and no browser credentials are forwarded.
func avdanyuCatalogueHandler(signer *ImageSigner) gin.HandlerFunc {
	base, parseErr := url.Parse(strings.TrimSpace(os.Getenv("MIYABI_AVDANYU_URL")))
	coverHosts := avdanyuCoverHosts()
	client := &http.Client{
		// The catalogue builds its read-only identity lookup on the first request.
		Timeout: 60 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	return func(c *gin.Context) {
		if parseErr != nil || base == nil || (base.Scheme != "http" && base.Scheme != "https") || base.Host == "" || base.User != nil || base.RawQuery != "" || base.Fragment != "" {
			c.JSON(http.StatusServiceUnavailable, gin.H{"error": "本地作品数据服务未配置。"})
			return
		}
		requestPath := c.Param("path")
		if requestPath != "/works" && !avdanyuDetailPath.MatchString(requestPath) {
			c.JSON(http.StatusNotFound, gin.H{"error": "接口不存在。"})
			return
		}
		target := *base
		target.Path = strings.TrimRight(base.Path, "/") + "/api/avdanyu" + requestPath
		target.RawPath = ""
		target.RawQuery = c.Request.URL.RawQuery
		request, err := http.NewRequestWithContext(c.Request.Context(), http.MethodGet, target.String(), nil)
		if err != nil {
			c.JSON(http.StatusBadGateway, gin.H{"error": "本地作品数据服务地址无效。"})
			return
		}
		response, err := client.Do(request)
		if err != nil {
			c.JSON(http.StatusBadGateway, gin.H{"error": "本地作品数据服务连接失败。"})
			return
		}
		defer response.Body.Close()
		var payload any
		if err := json.NewDecoder(io.LimitReader(response.Body, 4<<20)).Decode(&payload); err != nil {
			c.JSON(http.StatusBadGateway, gin.H{"error": "本地作品数据服务返回了无效数据。"})
			return
		}
		signAvdanyuCovers(signer, coverHosts, payload)
		c.JSON(response.StatusCode, payload)
	}
}

func avdanyuCoverHosts() map[string]bool {
	hosts := map[string]bool{
		"pics.dmm.co.jp":         true,
		"image.mgstage.com":      true,
		"web.archive.org":        true,
		"awsimgsrc.dmm.co.jp":    true,
		"ebook-assets.dmm.co.jp": true,
		"www.dmm.co.jp":          true,
	}
	for _, host := range strings.Split(os.Getenv("MIYABI_AVDANYU_COVER_HOSTS"), ",") {
		host = strings.ToLower(strings.TrimSpace(host))
		if host != "" {
			hosts[host] = true
		}
	}
	return hosts
}

func signAvdanyuCovers(signer *ImageSigner, allowedHosts map[string]bool, payload any) {
	object, ok := payload.(map[string]any)
	if !ok {
		return
	}
	sign := func(item any) {
		work, ok := item.(map[string]any)
		if !ok {
			return
		}
		if cover, ok := work["cover"].(string); ok {
			parsed, err := url.Parse(cover)
			if err != nil || parsed.User != nil || parsed.Port() != "" || !allowedHosts[strings.ToLower(parsed.Hostname())] || (parsed.Scheme != "http" && parsed.Scheme != "https") {
				work["cover"] = ""
				return
			}
			// The existing images support HTTPS, which also avoids mixed content.
			parsed.Scheme = "https"
			work["cover"] = signer.SignedURL(parsed.String())
		}
	}
	if items, ok := object["items"].([]any); ok {
		for _, item := range items {
			sign(item)
		}
	}
	sign(object["item"])
}
