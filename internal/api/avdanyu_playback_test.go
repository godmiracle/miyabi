package api

import (
	"context"
	"encoding/json"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
)

func avdanyuReadyPlaybackIndex(t *testing.T, root string) (*avdanyuLocalIndex, []avdanyuLocalFile) {
	t.Helper()
	t.Setenv("MIYABI_AVDANYU_MEDIA_DIR", root)
	index := newAvdanyuLocalIndex(nil)
	if err := index.start(context.Background()); err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		status, _, files := index.snapshot(context.Background())
		if status.State == "ready" {
			return index, files
		}
		if status.State == "error" {
			t.Fatalf("scan failed: %+v", status)
		}
		time.Sleep(time.Millisecond)
	}
	t.Fatal("scan timed out")
	return nil, nil
}

func avdanyuPlaybackTestRouter(index *avdanyuLocalIndex) *gin.Engine {
	gin.SetMode(gin.TestMode)
	router := gin.New()
	handler := avdanyuCatalogueHandler(nil, index)
	router.GET("/api/avdanyu/*path", handler)
	router.HEAD("/api/avdanyu/*path", handler)
	return router
}

func TestAvdanyuPlaybackFilesUseMatchedSnapshot(t *testing.T) {
	root := t.TempDir()
	for name := range map[string]bool{"ABC-001.strm": true, "ABC-001-LTX-C.strm": true, "OTHER-002.mp4": true} {
		if err := os.WriteFile(filepath.Join(root, name), []byte("https://media.example/video"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	index, _ := avdanyuReadyPlaybackIndex(t, root)
	workID := "w1_" + strings.Repeat("a", 64)
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/api/avdanyu/works/"+workID+"/files" {
			t.Errorf("unexpected catalogue request: %s %s", r.Method, r.URL.Path)
		}
		if r.Header.Get("Cookie") != "" || r.Header.Get("Authorization") != "" {
			t.Error("browser credentials forwarded to catalogue")
		}
		_, _ = w.Write([]byte(`{"codes":["ABC-001","ABC-001-LTX-C"]}`))
	}))
	defer upstream.Close()
	t.Setenv("MIYABI_AVDANYU_URL", upstream.URL)
	router := avdanyuPlaybackTestRouter(index)
	request := httptest.NewRequest(http.MethodGet, "/api/avdanyu/works/"+workID+"/files", nil)
	request.Header.Set("Cookie", "fixture=secret")
	response := httptest.NewRecorder()
	router.ServeHTTP(response, request)
	var body struct {
		Items []struct { ID, Name, Source, Path string } `json:"items"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil || response.Code != http.StatusOK || len(body.Items) != 2 {
		t.Fatalf("file listing: %d %s (%v)", response.Code, response.Body.String(), err)
	}
	if len(body.Items[0].ID) != 64 || strings.Contains(response.Body.String(), root) || strings.Contains(response.Body.String(), "media.example") {
		t.Fatalf("file listing leaked a root or STRM target: %s", response.Body.String())
	}
}

func TestAvdanyuPlaybackRedirectAndLocalRange(t *testing.T) {
	root := t.TempDir()
	for name, body := range map[string]string{
		"ABC-001.strm": "\nhttps://media.example/video.m3u8?sample=1\n",
		"ABC-002.mp4": "0123456789",
		"ABC-003.strm": "file:///outside/private",
	} {
		if err := os.WriteFile(filepath.Join(root, name), []byte(body), 0600); err != nil {
			t.Fatal(err)
		}
	}
	index, files := avdanyuReadyPlaybackIndex(t, root)
	ids := map[string]string{}
	for _, file := range files {
		ids[file.Path] = file.ID
	}
	router := avdanyuPlaybackTestRouter(index)
	request := func(method, name, suffix, rangeHeader string) *httptest.ResponseRecorder {
		req := httptest.NewRequest(method, "/api/avdanyu/local-play/"+ids[name]+suffix, nil)
		if rangeHeader != "" { req.Header.Set("Range", rangeHeader) }
		res := httptest.NewRecorder()
		router.ServeHTTP(res, req)
		return res
	}
	info := request(http.MethodGet, "ABC-001.strm", "/info", "")
	if info.Code != http.StatusOK || !strings.Contains(info.Body.String(), `"kind":"hls"`) || strings.Contains(info.Body.String(), "media.example") {
		t.Fatalf("play info: %d %s", info.Code, info.Body.String())
	}
	for _, method := range []string{http.MethodGet, http.MethodHead} {
		res := request(method, "ABC-001.strm", "", "")
		if res.Code != http.StatusFound || res.Header().Get("Location") != "https://media.example/video.m3u8?sample=1" {
			t.Fatalf("%s redirect: %d", method, res.Code)
		}
	}
	partial := request(http.MethodGet, "ABC-002.mp4", "", "bytes=2-5")
	if partial.Code != http.StatusPartialContent || partial.Body.String() != "2345" || partial.Header().Get("Content-Range") != "bytes 2-5/10" {
		t.Fatalf("range playback: %d %q", partial.Code, partial.Body.String())
	}
	if res := request(http.MethodGet, "ABC-003.strm", "/info", ""); res.Code != http.StatusUnprocessableEntity || strings.Contains(res.Body.String(), "outside") {
		t.Fatalf("invalid STRM: %d %s", res.Code, res.Body.String())
	}
}

func TestAvdanyuPlaybackFollowsClientRedirectChain(t *testing.T) {
	var resolverHits, mediaHits atomic.Int32
	media := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		mediaHits.Add(1)
		if r.Header.Get("Range") != "bytes=1-3" || r.UserAgent() != "fixture-browser" {
			t.Errorf("media request lost the client Range or User-Agent")
		}
		w.Header().Set("Content-Range", "bytes 1-3/5")
		w.WriteHeader(http.StatusPartialContent)
		_, _ = w.Write([]byte("123"))
	}))
	defer media.Close()
	resolver := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		resolverHits.Add(1)
		if r.UserAgent() != "fixture-browser" { t.Error("resolver did not receive client User-Agent") }
		http.Redirect(w, r, media.URL+"/file.mp4", http.StatusFound)
	}))
	defer resolver.Close()
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, "ABC-001.strm"), []byte(resolver.URL+"/redirect"), 0600); err != nil { t.Fatal(err) }
	index, files := avdanyuReadyPlaybackIndex(t, root)
	router := avdanyuPlaybackTestRouter(index)
	play := "/api/avdanyu/local-play/" + files[0].ID
	info := httptest.NewRecorder()
	router.ServeHTTP(info, httptest.NewRequest(http.MethodGet, play+"/info", nil))
	if info.Code != http.StatusOK || resolverHits.Load() != 0 || mediaHits.Load() != 0 {
		t.Fatalf("preparing playback contacted the upstream")
	}
	server := httptest.NewServer(router)
	defer server.Close()
	req, err := http.NewRequest(http.MethodGet, server.URL+play, nil)
	if err != nil { t.Fatal(err) }
	req.Header.Set("User-Agent", "fixture-browser")
	req.Header.Set("Range", "bytes=1-3")
	res, err := server.Client().Do(req)
	if err != nil { t.Fatal(err) }
	defer res.Body.Close()
	body, err := io.ReadAll(res.Body)
	if err != nil || res.StatusCode != http.StatusPartialContent || string(body) != "123" || resolverHits.Load() != 1 || mediaHits.Load() != 1 {
		t.Fatalf("redirect playback: status=%d, body=%q, resolver=%d, media=%d, err=%v", res.StatusCode, body, resolverHits.Load(), mediaHits.Load(), err)
	}
}

func TestAvdanyuPlaybackRejectsChangedMountAndEscapeLink(t *testing.T) {
	root := t.TempDir()
	path := filepath.Join(root, "ABC-001.mp4")
	if err := os.WriteFile(path, []byte("fixture"), 0600); err != nil { t.Fatal(err) }
	index, files := avdanyuReadyPlaybackIndex(t, root)
	router := avdanyuPlaybackTestRouter(index)
	play := "/api/avdanyu/local-play/" + files[0].ID
	outside := filepath.Join(t.TempDir(), "outside.mp4")
	if err := os.WriteFile(outside, []byte("outside-fixture"), 0600); err != nil { t.Fatal(err) }
	if err := os.Rename(path, filepath.Join(root, "original.mp4")); err != nil { t.Fatal(err) }
	if err := os.Symlink(outside, path); err != nil { t.Fatal(err) }
	res := httptest.NewRecorder()
	router.ServeHTTP(res, httptest.NewRequest(http.MethodGet, play, nil))
	if res.Code != http.StatusNotFound || strings.Contains(res.Body.String(), "outside-fixture") {
		t.Fatalf("link escaped root: %d %s", res.Code, res.Body.String())
	}
	t.Setenv("MIYABI_AVDANYU_MEDIA_DIR", t.TempDir())
	res = httptest.NewRecorder()
	router.ServeHTTP(res, httptest.NewRequest(http.MethodGet, play, nil))
	if res.Code != http.StatusServiceUnavailable { t.Fatalf("changed mount: %d", res.Code) }
}

func TestAvdanyuPlaybackRejectsOldScanIdentifier(t *testing.T) {
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, "ABC-001.mp4"), []byte("fixture"), 0600); err != nil { t.Fatal(err) }
	index, files := avdanyuReadyPlaybackIndex(t, root)
	oldID := files[0].ID
	if err := index.start(context.Background()); err != nil { t.Fatal(err) }
	var current []avdanyuLocalFile
	deadline := time.Now().Add(3 * time.Second)
	for time.Now().Before(deadline) {
		status, _, values := index.snapshot(context.Background())
		if status.State == "ready" && status.Generation > 1 { current = values; break }
		time.Sleep(time.Millisecond)
	}
	if len(current) != 1 || current[0].ID == oldID { t.Fatal("new scan did not replace file identifier") }
	router := avdanyuPlaybackTestRouter(index)
	old := httptest.NewRecorder()
	router.ServeHTTP(old, httptest.NewRequest(http.MethodGet, "/api/avdanyu/local-play/"+oldID, nil))
	if old.Code != http.StatusNotFound { t.Fatalf("old scan identifier returned %d", old.Code) }
	latest := httptest.NewRecorder()
	router.ServeHTTP(latest, httptest.NewRequest(http.MethodGet, "/api/avdanyu/local-play/"+current[0].ID, nil))
	if latest.Code != http.StatusOK || latest.Body.String() != "fixture" { t.Fatalf("new scan file returned %d", latest.Code) }
}

func TestAvdanyuPlaybackRejectsFilesResponseAcrossRescan(t *testing.T) {
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, "ABC-001.mp4"), []byte("fixture"), 0600); err != nil { t.Fatal(err) }
	index, _ := avdanyuReadyPlaybackIndex(t, root)
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if err := index.start(context.Background()); err != nil { t.Error(err); return }
		deadline := time.Now().Add(3 * time.Second)
		for time.Now().Before(deadline) {
			status, _, _ := index.snapshot(context.Background())
			if status.State == "ready" && status.Generation > 1 { break }
			time.Sleep(time.Millisecond)
		}
		_, _ = w.Write([]byte(`{"codes":["ABC-001"]}`))
	}))
	defer upstream.Close()
	t.Setenv("MIYABI_AVDANYU_URL", upstream.URL)
	router := avdanyuPlaybackTestRouter(index)
	res := httptest.NewRecorder()
	router.ServeHTTP(res, httptest.NewRequest(http.MethodGet, "/api/avdanyu/works/1/files", nil))
	if res.Code != http.StatusConflict { t.Fatalf("stale scan file list returned %d", res.Code) }
}

func TestAvdanyuPlaybackRequiresLogin(t *testing.T) {
	gate := NewAccessGateService("fixture-password", "")
	router := NewRouter(Dependencies{Access: gate, Logger: slog.New(slog.NewTextHandler(io.Discard, nil))})
	for _, method := range []string{http.MethodGet, http.MethodHead} {
		res := httptest.NewRecorder()
		router.ServeHTTP(res, httptest.NewRequest(method, "/api/avdanyu/local-play/"+strings.Repeat("a", 64), nil))
		if res.Code != http.StatusUnauthorized { t.Fatalf("%s without session: %d", method, res.Code) }
	}
}
