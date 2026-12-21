package api

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/gin-gonic/gin"
)

func TestAvdanyuUpdateGateway(t *testing.T) {
	gin.SetMode(gin.TestMode)
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Cookie") != "" || r.Header.Get("Authorization") != "" {
			t.Error("browser credentials forwarded")
		}
		if r.URL.Path != "/api/avdanyu/update/month" && r.URL.Path != "/api/avdanyu/update/community" && r.URL.Path != "/api/avdanyu/works/1/community" {
			t.Errorf("unexpected path %q", r.URL.Path)
		}
		if r.Method == http.MethodPost && r.URL.Path == "/api/avdanyu/update/month" {
			body, _ := io.ReadAll(r.Body)
			if string(body) != `{"month":"2025-02"}` {
				t.Errorf("unexpected request body %q", string(body))
			}
		}
		w.Header().Set("Content-Type", "application/json")
		if r.Method == http.MethodPost {
			w.WriteHeader(http.StatusAccepted)
		}
		_, _ = w.Write([]byte(`{"running":false}`))
	}))
	defer upstream.Close()
	t.Setenv("MIYABI_AVDANYU_URL", upstream.URL)
	router := gin.New()
	router.GET("/api/avdanyu/*path", avdanyuCatalogueHandler(nil, nil))
	router.POST("/api/avdanyu/*path", avdanyuLocalScanHandler(nil))
	for _, tc := range []struct {
		method, path, body, contentType string
		want int
	}{
		{http.MethodGet, "/api/avdanyu/update/month", "", "", 200},
		{http.MethodGet, "/api/avdanyu/update/community", "", "", 200},
		{http.MethodGet, "/api/avdanyu/works/1/community", "", "", 200},
		{http.MethodPost, "/api/avdanyu/update/month", `{"month":"2025-02"}`, "application/json", 202},
		{http.MethodPost, "/api/avdanyu/update/community", `{}`, "application/json", 202},
		{http.MethodPost, "/api/avdanyu/update/month", `{}`, "text/plain", 415},
		{http.MethodPost, "/api/avdanyu/update/month", strings.Repeat("x", 1025), "application/json", 400},
		{http.MethodPost, "/api/avdanyu/update/other", `{}`, "application/json", 404},
	} {
		t.Run(tc.method+tc.path+tc.contentType, func(t *testing.T) {
			req := httptest.NewRequest(tc.method, tc.path, strings.NewReader(tc.body))
			req.Header.Set("Content-Type", tc.contentType)
			req.Header.Set("Cookie", "test=value")
			req.Header.Set("Authorization", "Bearer test")
			response := httptest.NewRecorder()
			router.ServeHTTP(response, req)
			if response.Code != tc.want {
				t.Fatalf("status = %d, want %d", response.Code, tc.want)
			}
		})
	}
}
