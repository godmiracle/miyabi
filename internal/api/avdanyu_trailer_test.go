package api

import (
	"bytes"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"
)

func TestAvdanyuTrailerMediaProxy(t *testing.T) {
	gin.SetMode(gin.TestMode)
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/avdanyu/works/1/trailer/media" || r.Header.Get("Range") != "bytes=2-5" {
			t.Errorf("unexpected trailer request: %s, range %q", r.URL.Path, r.Header.Get("Range"))
		}
		if r.Header.Get("Cookie") != "" || r.Header.Get("Authorization") != "" {
			t.Error("browser credentials were forwarded")
		}
		w.Header().Set("Content-Type", "video/mp4")
		w.Header().Set("Content-Range", "bytes 2-5/10")
		w.Header().Set("Accept-Ranges", "bytes")
		w.WriteHeader(http.StatusPartialContent)
		_, _ = w.Write([]byte("2345"))
	}))
	defer upstream.Close()
	t.Setenv("MIYABI_AVDANYU_URL", upstream.URL)
	router := gin.New()
	router.GET("/api/avdanyu/*path", avdanyuCatalogueHandler(nil, nil))
	request := httptest.NewRequest(http.MethodGet, "/api/avdanyu/works/1/trailer/media", nil)
	request.Header.Set("Range", "bytes=2-5")
	request.Header.Set("Cookie", "example=value")
	request.Header.Set("Authorization", "Bearer example")
	response := httptest.NewRecorder()
	router.ServeHTTP(response, request)
	if response.Code != http.StatusPartialContent || response.Body.String() != "2345" || response.Header().Get("Content-Range") != "bytes 2-5/10" {
		t.Fatalf("unexpected trailer response: %d, %q, %v", response.Code, response.Body.String(), response.Header())
	}
}

func TestAvdanyuTrailerAssetAccessLogs(t *testing.T) {
	var logs bytes.Buffer
	router := gin.New()
	router.Use(requestLoggingMiddleware(slog.New(slog.NewJSONHandler(&logs, nil))))
	router.GET("/api/avdanyu/*path", func(c *gin.Context) {
		if c.Query("fail") == "1" {
			c.Status(http.StatusBadGateway)
			return
		}
		c.Status(http.StatusOK)
	})
	asset := "/api/avdanyu/works/1/trailer/asset/" + strings.Repeat("a", 32)
	for _, tc := range []struct {
		path string
		want int
	}{
		{asset, 0},
		{asset + "?fail=1", 1},
		{"/api/avdanyu/works/1/trailer/media", 1},
		{"/api/avdanyu/works/1/trailer/asset/not-a-token", 1},
	} {
		logs.Reset()
		router.ServeHTTP(httptest.NewRecorder(), httptest.NewRequest(http.MethodGet, tc.path, nil))
		if got := strings.Count(logs.String(), "\n"); got != tc.want {
			t.Errorf("%s: log count = %d, want %d", tc.path, got, tc.want)
		}
	}
}

func TestAvdanyuTrailerPath(t *testing.T) {
	for _, tc := range []struct {
		path string
		want bool
	}{
		{"/works/1/trailer", true},
		{"/works/w1_" + strings.Repeat("a", 64) + "/trailer/media", true},
		{"/works/1/trailer/asset/" + strings.Repeat("a", 32), true},
		{"/works/1/trailer/asset/../../admin", false},
		{"/works/1/trailer/other", false},
		{"/works/../trailer/media", false},
	} {
		if got := avdanyuTrailerPath.MatchString(tc.path); got != tc.want {
			t.Errorf("path %q matched %t, want %t", tc.path, got, tc.want)
		}
	}
}

func TestAvdanyuTrailerAssetProxy(t *testing.T) {
	gin.SetMode(gin.TestMode)
	path := "/api/avdanyu/works/1/trailer/asset/" + strings.Repeat("a", 32)
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != path || r.Header.Get("Range") != "bytes=2-5" {
			t.Errorf("unexpected asset request: %s, range %q", r.URL.Path, r.Header.Get("Range"))
		}
		if r.Header.Get("Cookie") != "" || r.Header.Get("Authorization") != "" {
			t.Error("browser credentials were forwarded")
		}
		w.Header().Set("Content-Type", "video/mp2t")
		w.Header().Set("Content-Range", "bytes 2-5/10")
		w.WriteHeader(http.StatusPartialContent)
		_, _ = w.Write([]byte("2345"))
	}))
	defer upstream.Close()
	t.Setenv("MIYABI_AVDANYU_URL", upstream.URL)
	router := gin.New()
	router.GET("/api/avdanyu/*path", avdanyuCatalogueHandler(nil, nil))
	request := httptest.NewRequest(http.MethodGet, path, nil)
	request.Header.Set("Range", "bytes=2-5")
	request.Header.Set("Cookie", "example=value")
	request.Header.Set("Authorization", "Bearer example")
	response := httptest.NewRecorder()
	router.ServeHTTP(response, request)
	if response.Code != http.StatusPartialContent || response.Body.String() != "2345" || response.Header().Get("Content-Type") != "video/mp2t" || response.Header().Get("Content-Range") != "bytes 2-5/10" {
		t.Fatalf("unexpected asset response: %d, %q, %v", response.Code, response.Body.String(), response.Header())
	}
}
