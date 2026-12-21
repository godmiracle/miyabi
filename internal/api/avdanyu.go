package api

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/gin-gonic/gin"
)

var avdanyuDetailPath = regexp.MustCompile(`^/works/([0-9]+|w1_[0-9a-f]{64})$`)
var avdanyuTrailerPath = regexp.MustCompile(`^/works/([0-9]+|w1_[0-9a-f]{64})/trailer(/media|/asset/[0-9a-f]{32})?$`)
var avdanyuCommunityPath = regexp.MustCompile(`^/works/([0-9]+|w1_[0-9a-f]{64})/community$`)

// avdanyuCatalogueHandler exposes only the catalogue's read-only endpoints.
// Authentication remains on Miyabi, and no browser credentials are forwarded.
func avdanyuCatalogueHandler(signer *ImageSigner, local *avdanyuLocalIndex) gin.HandlerFunc {
	base, parseErr := url.Parse(strings.TrimSpace(os.Getenv("MIYABI_AVDANYU_URL")))
	coverHosts := avdanyuCoverHosts()
	client := &http.Client{
		// The catalogue builds its read-only identity lookup on the first request.
		Timeout: 60 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	streamClient := &http.Client{CheckRedirect: client.CheckRedirect}
	return func(c *gin.Context) {
		requestPath := c.Param("path")
		trailer := avdanyuTrailerPath.FindStringSubmatch(requestPath)
		trailerMedia := trailer != nil && trailer[2] != ""
		if match := avdanyuPlayPath.FindStringSubmatch(requestPath); match != nil {
			if c.Request.Method == http.MethodHead && match[2] != "" {
				c.Status(http.StatusMethodNotAllowed)
				return
			}
			avdanyuPlaybackHandler(local, c, match[1], match[2] != "")
			return
		}
		if c.Request.Method == http.MethodHead && !trailerMedia {
			c.Status(http.StatusMethodNotAllowed)
			return
		}
		if requestPath == "/local-status" {
			status, _, _ := local.snapshot(c.Request.Context())
			c.JSON(http.StatusOK, status)
			return
		}
		if parseErr != nil || base == nil || (base.Scheme != "http" && base.Scheme != "https") || base.Host == "" || base.User != nil || base.RawQuery != "" || base.Fragment != "" {
			c.JSON(http.StatusServiceUnavailable, gin.H{"error": "本地作品数据服务未配置。"})
			return
		}
		filesPath := avdanyuFilesPath.MatchString(requestPath)
		if requestPath != "/works" && requestPath != "/local-report" && requestPath != "/update/community" && requestPath != "/update/month" && !filesPath && !avdanyuDetailPath.MatchString(requestPath) && !avdanyuCommunityPath.MatchString(requestPath) && trailer == nil {
			c.JSON(http.StatusNotFound, gin.H{"error": "接口不存在。"})
			return
		}
		target := *base
		target.Path = strings.TrimRight(base.Path, "/") + "/api/avdanyu" + requestPath
		target.RawPath = ""
		if requestPath != "/local-report" {
			target.RawQuery = c.Request.URL.RawQuery
		}
		method := http.MethodGet
		if trailerMedia && c.Request.Method == http.MethodHead {
			method = http.MethodHead
		}
		var requestBody io.Reader
		var files []avdanyuLocalFile
		var localTrailers []avdanyuLocalFile
		var scanGeneration uint64
		onlyLocal := c.Query("only_local") == "1"
		localError := ""
		if (requestPath == "/works" && (onlyLocal || c.Query("include_local") != "0")) || requestPath == "/local-report" || filesPath {
			status, codes, snapshotFiles := local.snapshot(c.Request.Context())
			if status.State != "ready" && (onlyLocal || requestPath == "/local-report" || filesPath) {
				c.JSON(http.StatusServiceUnavailable, gin.H{"error": status.Message})
				return
			}
			if status.State == "ready" {
				scanGeneration = status.Generation
				if filesPath {
					var valid bool
					localTrailers, valid = local.trailersForGeneration(scanGeneration)
					if !valid {
						c.JSON(http.StatusConflict, gin.H{"error": "本地扫描结果已变化，请重新加载作品详情。"})
						return
					}
					merged := append([]string(nil), codes...)
					seen := make(map[string]bool, len(merged))
					for _, code := range merged { seen[code] = true }
					for _, item := range localTrailers {
						if item.Code != "" && !seen[item.Code] { merged = append(merged, item.Code); seen[item.Code] = true }
					}
					codes = merged
				}
				body, err := json.Marshal(gin.H{"local_codes": codes})
				if err != nil || len(body) > 16<<20 || len(codes) > 200_000 {
					if onlyLocal || requestPath == "/local-report" || filesPath {
						c.JSON(http.StatusServiceUnavailable, gin.H{"error": "本地作品数量过多，暂时无法匹配。"})
						return
					}
					localError = "本地作品数量过多，暂时无法匹配。"
				} else {
					method, requestBody, files = http.MethodPost, bytes.NewReader(body), snapshotFiles
				}
			}
		}
		request, err := http.NewRequestWithContext(c.Request.Context(), method, target.String(), requestBody)
		if err != nil {
			c.JSON(http.StatusBadGateway, gin.H{"error": "本地作品数据服务地址无效。"})
			return
		}
		if method == http.MethodPost {
			request.Header.Set("Content-Type", "application/json")
		}
		if trailerMedia {
			if value := c.GetHeader("Range"); value != "" {
				request.Header.Set("Range", value)
			}
		}
		var response *http.Response
		if trailerMedia {
			response, err = streamClient.Do(request)
		} else {
			response, err = client.Do(request)
		}
		if method == http.MethodPost && requestPath == "/works" && !onlyLocal && c.Request.Context().Err() == nil && (err != nil || response.StatusCode >= 400) {
			if response != nil {
				response.Body.Close()
			}
			fallback, fallbackErr := http.NewRequestWithContext(c.Request.Context(), http.MethodGet, target.String(), nil)
			if fallbackErr == nil {
				response, err = client.Do(fallback)
			} else {
				err = fallbackErr
			}
			localError = "本地匹配暂不可用，请检查两份镜像及数据服务。"
		}
		if err != nil {
			c.JSON(http.StatusBadGateway, gin.H{"error": "本地作品数据服务连接失败。"})
			return
		}
		defer response.Body.Close()
		if trailerMedia {
			for _, header := range []string{"Content-Type", "Content-Length", "Content-Range", "Accept-Ranges", "Cache-Control", "X-Content-Type-Options"} {
				if value := response.Header.Get(header); value != "" {
					c.Header(header, value)
				}
			}
			c.Status(response.StatusCode)
			if c.Request.Method != http.MethodHead {
				_, _ = io.Copy(c.Writer, response.Body)
			}
			return
		}
		var payload any
		limit := int64(4 << 20)
		if requestPath == "/local-report" {
			limit = 20 << 20
		}
		if err := json.NewDecoder(io.LimitReader(response.Body, limit)).Decode(&payload); err != nil {
			c.JSON(http.StatusBadGateway, gin.H{"error": "本地作品数据服务返回了无效数据。"})
			return
		}
		if requestPath == "/local-report" && response.StatusCode == http.StatusOK {
			page, err := strconv.Atoi(c.DefaultQuery("page", "1"))
			if err != nil || page < 1 || page > 1_000_000 {
				c.JSON(http.StatusBadRequest, gin.H{"error": "请求参数无效。"})
				return
			}
			report, err := avdanyuLocalReport(payload, files, page)
			if err != nil {
				c.JSON(http.StatusBadGateway, gin.H{"error": "本地匹配报告格式无效。"})
				return
			}
			c.JSON(http.StatusOK, report)
			return
		}
		if filesPath && response.StatusCode == http.StatusOK {
			current, _, _ := local.snapshot(c.Request.Context())
			if current.State != "ready" || current.Generation != scanGeneration {
				c.JSON(http.StatusConflict, gin.H{"error": "本地扫描结果已变化，请重新加载作品详情。"})
				return
			}
			object, ok := payload.(map[string]any)
			if !ok {
				c.JSON(http.StatusBadGateway, gin.H{"error": "本地文件匹配结果无效。"})
				return
			}
			values, ok := object["codes"].([]any)
			if !ok {
				c.JSON(http.StatusBadGateway, gin.H{"error": "本地文件匹配结果无效。"})
				return
			}
			codes := make(map[string]bool, len(values))
			for _, value := range values {
				code, ok := value.(string)
				if !ok {
					c.JSON(http.StatusBadGateway, gin.H{"error": "本地文件匹配结果无效。"})
					return
				}
				codes[code] = true
			}
			type mediaFile struct {
				ID     string `json:"id"`
				Name   string `json:"name"`
				Source string `json:"source"`
				Path   string `json:"path"`
			}
			items := make([]mediaFile, 0)
			for _, file := range files {
				if file.ID != "" && codes[file.Code] && file.ScanIssue == "" {
					items = append(items, mediaFile{ID: file.ID, Name: filepath.Base(filepath.FromSlash(file.Path)), Source: file.Source, Path: file.Path})
				}
			}
			previews := make([]mediaFile, 0)
			for _, file := range localTrailers {
				if file.ID != "" && codes[file.Code] && file.ScanIssue == "" {
					previews = append(previews, mediaFile{ID: file.ID, Name: filepath.Base(filepath.FromSlash(file.Path)), Source: file.Source, Path: file.Path})
				}
			}
			c.JSON(http.StatusOK, gin.H{"items": items, "trailers": previews})
			return
		}
		if localError != "" && response.StatusCode == http.StatusOK {
			if object, ok := payload.(map[string]any); ok {
				object["local_error"] = localError
			}
		}
		signAvdanyuCovers(signer, coverHosts, payload)
		c.JSON(response.StatusCode, payload)
	}
}

func avdanyuLocalScanHandler(local *avdanyuLocalIndex) gin.HandlerFunc {
	return func(c *gin.Context) {
		updatePath := c.Param("path")
		if updatePath == "/update/community" || updatePath == "/update/month" {
			if !strings.HasPrefix(c.GetHeader("Content-Type"), "application/json") {
				c.JSON(http.StatusUnsupportedMediaType, gin.H{"error": "请求格式无效。"})
				return
			}
			base, err := url.Parse(strings.TrimSpace(os.Getenv("MIYABI_AVDANYU_URL")))
			if err != nil || base == nil || (base.Scheme != "http" && base.Scheme != "https") || base.Host == "" || base.User != nil || base.RawQuery != "" || base.Fragment != "" {
				c.JSON(http.StatusServiceUnavailable, gin.H{"error": "本地作品数据服务未配置。"})
				return
			}
			base.Path = strings.TrimRight(base.Path, "/") + "/api/avdanyu" + updatePath
			base.RawPath = ""
			body, err := io.ReadAll(io.LimitReader(c.Request.Body, 1025))
			if err != nil || len(body) > 1024 {
				c.JSON(http.StatusBadRequest, gin.H{"error": "请求参数无效。"})
				return
			}
			request, err := http.NewRequestWithContext(c.Request.Context(), http.MethodPost, base.String(), bytes.NewReader(body))
			if err != nil {
				c.JSON(http.StatusBadGateway, gin.H{"error": "本地作品数据服务地址无效。"})
				return
			}
			request.Header.Set("Content-Type", "application/json")
			client := &http.Client{Timeout: 10 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
			response, err := client.Do(request)
			if err != nil {
				c.JSON(http.StatusBadGateway, gin.H{"error": "本地作品数据服务连接失败。"})
				return
			}
			defer response.Body.Close()
			var payload any
			if json.NewDecoder(io.LimitReader(response.Body, 32<<10)).Decode(&payload) != nil {
				c.JSON(http.StatusBadGateway, gin.H{"error": "本地作品数据服务返回了无效数据。"})
				return
			}
			c.JSON(response.StatusCode, payload)
			return
		}
		if c.Param("path") != "/local-scan" {
			c.JSON(http.StatusNotFound, gin.H{"error": "接口不存在。"})
			return
		}
		if err := local.start(c.Request.Context()); err != nil {
			c.JSON(http.StatusBadRequest, gin.H{"error": err.Error()})
			return
		}
		c.JSON(http.StatusAccepted, gin.H{"status": "scanning"})
	}
}

func avdanyuLocalReport(payload any, files []avdanyuLocalFile, page int) (gin.H, error) {
	object, ok := payload.(map[string]any)
	if !ok {
		return nil, fmt.Errorf("invalid local report")
	}
	missing, ambiguous := make(map[string]bool), make(map[string]bool)
	for _, pair := range []struct {
		key         string
		destination map[string]bool
	}{{"unmatched", missing}, {"ambiguous", ambiguous}} {
		values, ok := object[pair.key].([]any)
		if !ok {
			return nil, fmt.Errorf("invalid local report")
		}
		for _, value := range values {
			code, ok := value.(string)
			if !ok {
				return nil, fmt.Errorf("invalid local report")
			}
			pair.destination[code] = true
		}
	}
	type issue struct {
		avdanyuLocalFile
		Reason string `json:"reason"`
	}
	const pageSize = 50
	start := (page - 1) * pageSize
	items := make([]issue, 0, pageSize)
	total := 0
	for _, file := range files {
		reason := ""
		switch {
		case file.Code == "":
			reason = file.ScanIssue
			if reason == "" {
				reason = "未识别番号"
			}
		case ambiguous[file.Code]:
			reason = "番号存在歧义"
		case missing[file.Code]:
			reason = "作品库中未匹配"
		}
		if reason != "" {
			if total >= start && len(items) < pageSize {
				items = append(items, issue{avdanyuLocalFile: file, Reason: reason})
			}
			total++
		}
	}
	return gin.H{"items": items, "total": total, "page": page, "page_size": pageSize}, nil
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
