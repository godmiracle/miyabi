package api

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"
)

func TestAvdanyuCatalogueHandler(t *testing.T) {
	gin.SetMode(gin.TestMode)
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/avdanyu/works" || r.URL.RawQuery != "page=2" {
			t.Errorf("unexpected upstream request: %s", r.URL.String())
		}
		if r.Header.Get("Cookie") != "" || r.Header.Get("Authorization") != "" {
			t.Error("browser credentials were forwarded")
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"items":[{"cover":"https://example.org/poster.jpg"}],"total":1}`))
	}))
	defer upstream.Close()
	t.Setenv("MIYABI_AVDANYU_URL", upstream.URL)
	t.Setenv("MIYABI_AVDANYU_COVER_HOSTS", "example.org")
	signer, err := NewImageSigner([]byte(strings.Repeat("x", 32)))
	if err != nil {
		t.Fatal(err)
	}
	router := gin.New()
	router.GET("/api/avdanyu/*path", avdanyuCatalogueHandler(signer, nil))
	request := httptest.NewRequest(http.MethodGet, "/api/avdanyu/works?page=2", nil)
	request.Header.Set("Cookie", "example=value")
	request.Header.Set("Authorization", "Bearer example")
	response := httptest.NewRecorder()
	router.ServeHTTP(response, request)
	if response.Code != http.StatusOK {
		t.Fatalf("status = %d, body = %s", response.Code, response.Body.String())
	}
	var body struct {
		Items []struct{ Cover string `json:"cover"` } `json:"items"`
	}
	if err := json.Unmarshal(response.Body.Bytes(), &body); err != nil || len(body.Items) != 1 || !strings.HasPrefix(body.Items[0].Cover, "/api/image?t=") {
		t.Fatalf("cover not signed: %s", response.Body.String())
	}
}

func TestAvdanyuCoverHosts(t *testing.T) {
	t.Setenv("MIYABI_AVDANYU_COVER_HOSTS", "")
	signer, err := NewImageSigner([]byte(strings.Repeat("x", 32)))
	if err != nil {
		t.Fatal(err)
	}
	payload := map[string]any{"items": []any{
		map[string]any{"cover": "http://pics.dmm.co.jp/cover.jpg"},
		map[string]any{"cover": "https://untrusted.example/cover.jpg"},
	}}
	signAvdanyuCovers(signer, avdanyuCoverHosts(), payload)
	items := payload["items"].([]any)
	first := items[0].(map[string]any)["cover"].(string)
	if !strings.HasPrefix(first, "/api/image?t=") || items[1].(map[string]any)["cover"] != "" {
		t.Fatalf("unexpected signed covers: %#v", items)
	}
}

func TestAvdanyuCatalogueRejectsOtherPaths(t *testing.T) {
	gin.SetMode(gin.TestMode)
	t.Setenv("MIYABI_AVDANYU_URL", "http://127.0.0.1:1")
	router := gin.New()
	router.GET("/api/avdanyu/*path", avdanyuCatalogueHandler(nil, nil))
	response := httptest.NewRecorder()
	router.ServeHTTP(response, httptest.NewRequest(http.MethodGet, "/api/avdanyu/other", nil))
	if response.Code != http.StatusNotFound {
		t.Fatalf("status = %d", response.Code)
	}
}

func TestAvdanyuDetailPaths(t *testing.T) {
	for _, tc := range []struct {
		path string
		want bool
	}{
		{"/works/1", true},
		{"/works/w1_" + strings.Repeat("a", 64), true},
		{"/works/w1_" + strings.Repeat("a", 63), false},
		{"/works/w1_" + strings.Repeat("z", 64), false},
		{"/works/w1_" + strings.Repeat("a", 64) + "/other", false},
	} {
		if got := avdanyuDetailPath.MatchString(tc.path); got != tc.want {
			t.Errorf("path %q matched %t, want %t", tc.path, got, tc.want)
		}
	}
}
