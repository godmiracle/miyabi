package api

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"strings"

	"github.com/gin-gonic/gin"
)

var avdanyuPlayPath = regexp.MustCompile(`^/local-play/([0-9a-f]{64})(/info)?$`)
var avdanyuFilesPath = regexp.MustCompile(`^/works/(?:[0-9]+|w1_[0-9a-f]{64})/files$`)

var (
	errAvdanyuMediaUnavailable = errors.New("本地目录尚未就绪，请检查挂载或重新扫描。")
	errAvdanyuMediaNotFound    = errors.New("本地文件不存在或已变化，请重新扫描。")
	errAvdanyuInvalidSTRM      = errors.New("STRM 文件中没有有效的 HTTP/HTTPS 播放地址。")
)

// openMedia only opens a file in the current successful scan and configured
// root. os.Root prevents links within a source from escaping that root.
func (index *avdanyuLocalIndex) openMedia(ctx context.Context, id string) (*os.File, avdanyuLocalFile, error) {
	status, _, files := index.snapshot(ctx)
	if status.State != "ready" {
		return nil, avdanyuLocalFile{}, errAvdanyuMediaUnavailable
	}
	roots, key, err := index.localRoots(ctx)
	if err != nil {
		return nil, avdanyuLocalFile{}, errAvdanyuMediaUnavailable
	}
	var selected avdanyuLocalFile
	for _, file := range files {
		if file.ID == id && file.Code != "" && file.ScanIssue == "" {
			selected = file
			break
		}
	}
	if selected.ID == "" {
		trailers, valid := index.trailersForGeneration(status.Generation)
		if !valid { return nil, avdanyuLocalFile{}, errAvdanyuMediaUnavailable }
		for _, file := range trailers {
			if file.ID == id && file.Code != "" && file.ScanIssue == "" { selected = file; break }
		}
	}
	if selected.ID == "" || !filepath.IsLocal(filepath.FromSlash(selected.Path)) {
		return nil, avdanyuLocalFile{}, errAvdanyuMediaNotFound
	}
	index.mu.RLock()
	if !index.ready || index.rootsKey != key || index.generation != status.Generation || len(roots) != len(index.rootInfos) {
		index.mu.RUnlock()
		return nil, avdanyuLocalFile{}, errAvdanyuMediaUnavailable
	}
	var expected os.FileInfo
	for i, root := range roots {
		if root.ID == selected.RootID && root.Path == selected.RootPath {
			expected = index.rootInfos[i]
			break
		}
	}
	index.mu.RUnlock()
	if expected == nil {
		return nil, avdanyuLocalFile{}, errAvdanyuMediaUnavailable
	}
	root, err := os.OpenRoot(selected.RootPath)
	if err != nil {
		return nil, avdanyuLocalFile{}, errAvdanyuMediaUnavailable
	}
	defer root.Close()
	current, err := root.Stat(".")
	if err != nil || !os.SameFile(current, expected) {
		return nil, avdanyuLocalFile{}, errAvdanyuMediaUnavailable
	}
	file, err := root.Open(filepath.FromSlash(selected.Path))
	if err != nil {
		return nil, avdanyuLocalFile{}, errAvdanyuMediaNotFound
	}
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() {
		file.Close()
		return nil, avdanyuLocalFile{}, errAvdanyuMediaNotFound
	}
	return file, selected, nil
}

// A STRM is read only when the user starts playback. Never fetch its URL on
// the server: the browser must make the 115lite request with its own headers.
func avdanyuMediaTarget(file *os.File, name string) (string, string, error) {
	if !strings.EqualFold(filepath.Ext(name), ".strm") {
		if strings.EqualFold(filepath.Ext(name), ".m3u8") || strings.EqualFold(filepath.Ext(name), ".m3u") {
			return "", "hls", nil
		}
		return "", "video", nil
	}
	body, err := io.ReadAll(io.LimitReader(file, (64<<10)+1))
	if err != nil || len(body) > 64<<10 {
		return "", "", errAvdanyuInvalidSTRM
	}
	var target string
	for _, line := range strings.Split(string(body), "\n") {
		line = strings.TrimSpace(strings.TrimPrefix(strings.TrimSpace(line), "\ufeff"))
		if line != "" {
			target = line
			break
		}
	}
	parsed, err := url.Parse(target)
	if err != nil || parsed == nil || (parsed.Scheme != "http" && parsed.Scheme != "https") || parsed.Hostname() == "" || parsed.User != nil {
		return "", "", errAvdanyuInvalidSTRM
	}
	if strings.EqualFold(filepath.Ext(parsed.Path), ".m3u8") || strings.EqualFold(filepath.Ext(parsed.Path), ".m3u") {
		return target, "hls", nil
	}
	return target, "video", nil
}

func avdanyuPlaybackHandler(local *avdanyuLocalIndex, c *gin.Context, id string, infoOnly bool) {
	file, selected, err := local.openMedia(c.Request.Context(), id)
	if err != nil {
		status := http.StatusServiceUnavailable
		if errors.Is(err, errAvdanyuMediaNotFound) {
			status = http.StatusNotFound
		}
		c.JSON(status, gin.H{"error": err.Error()})
		return
	}
	defer file.Close()
	target, kind, err := avdanyuMediaTarget(file, selected.Path)
	if err != nil {
		c.JSON(http.StatusUnprocessableEntity, gin.H{"error": errAvdanyuInvalidSTRM.Error()})
		return
	}
	if infoOnly {
		c.JSON(http.StatusOK, gin.H{"kind": kind})
		return
	}
	if target != "" {
		c.Redirect(http.StatusFound, target)
		return
	}
	info, err := file.Stat()
	if err != nil {
		c.JSON(http.StatusNotFound, gin.H{"error": errAvdanyuMediaNotFound.Error()})
		return
	}
	http.ServeContent(c.Writer, c.Request, filepath.Base(selected.Path), info.ModTime(), file)
}
