package api

import (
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

func TestAvdanyuTrailerPath(t *testing.T) {
	for _, tc := range []struct {
		path string
		want bool
	}{
		{"/works/1/trailer", true},
		{"/works/w1_" + strings.Repeat("a", 64) + "/trailer/media", true},
		{"/works/1/trailer/other", false},
		{"/works/../trailer/media", false},
	} {
		if got := avdanyuTrailerPath.MatchString(tc.path); got != tc.want {
			t.Errorf("path %q matched %t, want %t", tc.path, got, tc.want)
		}
	}
}
