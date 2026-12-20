package api

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/gin-gonic/gin"
	"github.com/ppxb/miyabi/internal/source"
)

type avdanyuSourceStub struct { sources []source.Source }

func (s *avdanyuSourceStub) List(context.Context) ([]source.Source, error) { return s.sources, nil }
func (s *avdanyuSourceStub) Replace(_ context.Context, values []source.Source) ([]source.Source, error) { return values, nil }

func avdanyuTestSource(root string) source.Source {
	return source.Source{ID: "local-1", Name: "NAS", Kind: source.KindLocal, Enabled: true, Config: map[string]string{"path": root}}
}

func TestAvdanyuLocalScanRecognizesOnlyLocalMedia(t *testing.T) {
	root := t.TempDir()
	for name, body := range map[string]string{
		"ABC-001.strm": "not a URL; contents are not needed",
		"DEF-002.mp4": "small video fixture",
		"unknown.mkv": "unrecognized fixture",
		"trailer.mp4": "preview fixture",
		"ABC-001-trailer.mkv": "preview fixture",
		"ABC-001.nfo": "not media",
	} {
		if err := os.WriteFile(filepath.Join(root, name), []byte(body), 0600); err != nil {
			t.Fatal(err)
		}
	}
	files, codes, skipped, err := scanAvdanyuLocalRoots([]avdanyuLocalRoot{{ID: "1", Name: "NAS", Path: root}})
	if err != nil {
		t.Fatal(err)
	}
	if len(files) != 3 || len(codes) != 2 || codes[0] != "ABC-001" || codes[1] != "DEF-002" || skipped != 0 {
		t.Fatalf("unexpected scan result: files=%d codes=%v skipped=%d", len(files), codes, skipped)
	}
	if files[2].Code != "" || files[2].Path != "unknown.mkv" {
		t.Fatalf("unidentified file missing: %+v", files)
	}
}

func TestAvdanyuLocalScanPreservesReleaseMarkers(t *testing.T) {
	root := t.TempDir()
	want := []string{"ABF-029-LTX", "ABF-030-LTX-C", "ABF-034-C", "ABF-038-C-LTX", "ABF-039-CD1-LTX-C", "ABF-040-HD1080-LTX-C"}
	for _, code := range want {
		dir := filepath.Join(root, "JAV_output", "ABF", code)
		if err := os.MkdirAll(dir, 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(filepath.Join(dir, code+".strm"), nil, 0600); err != nil {
			t.Fatal(err)
		}
	}
	files, codes, _, err := scanAvdanyuLocalRoots([]avdanyuLocalRoot{{Name: "NAS", Path: root}})
	if err != nil {
		t.Fatal(err)
	}
	if len(files) != len(want) || strings.Join(codes, ",") != strings.Join(want, ",") {
		t.Fatalf("release-marker scan returned files=%+v codes=%v", files, codes)
	}
}

func TestAvdanyuLocalNFOIdentifiesUnnamedVideo(t *testing.T) {
	root := t.TempDir()
	dir := filepath.Join(root, "untitled")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "movie.mp4"), []byte("fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "Movie.Nfo"), []byte(`<movie><num>ABP-777</num></movie>`), 0600); err != nil {
		t.Fatal(err)
	}
	files, codes, _, err := scanAvdanyuLocalRoots([]avdanyuLocalRoot{{Name: "NAS", Path: root}})
	if err != nil {
		t.Fatal(err)
	}
	if len(files) != 1 || len(codes) != 1 || codes[0] != "ABP-777" {
		t.Fatalf("NFO identity not found: %+v", files)
	}
}

func TestAvdanyuDedicatedMountOverridesSourceSettings(t *testing.T) {
	root := t.TempDir()
	t.Setenv("MIYABI_AVDANYU_MEDIA_DIR", root)
	sources := &avdanyuSourceStub{sources: []source.Source{avdanyuTestSource("/another-root")}}
	roots, _, err := newAvdanyuLocalIndex(sources).localRoots(context.Background())
	if err != nil || len(roots) != 1 || roots[0].Path != root {
		t.Fatalf("dedicated root not selected: %+v, %v", roots, err)
	}
}

func TestAvdanyuLocalStatusDetectsSourceChangesAndFailedScans(t *testing.T) {
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, "ABC-001.strm"), []byte("fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	sources := &avdanyuSourceStub{sources: []source.Source{
		avdanyuTestSource(root),
		{ID: "cloud", Kind: source.Kind115, Enabled: true, Config: map[string]string{"path": "/not-local"}},
	}}
	index := newAvdanyuLocalIndex(sources)
	status, _, _ := index.snapshot(context.Background())
	if status.State != "unscanned" {
		t.Fatalf("initial state: %+v", status)
	}
	if err := index.start(context.Background()); err != nil {
		t.Fatal(err)
	}
	deadline := time.Now().Add(3 * time.Second)
	for {
		status, _, _ = index.snapshot(context.Background())
		if status.State != "scanning" {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("scan timed out")
		}
		time.Sleep(time.Millisecond)
	}
	if status.State != "ready" || status.Files != 1 {
		t.Fatalf("scan state: %+v", status)
	}
	sources.sources[0] = avdanyuTestSource(filepath.Join(root, "missing"))
	status, _, _ = index.snapshot(context.Background())
	if status.State != "unscanned" {
		t.Fatalf("changed source state: %+v", status)
	}
	if err := index.start(context.Background()); err != nil {
		t.Fatal(err)
	}
	deadline = time.Now().Add(3 * time.Second)
	for {
		status, _, _ = index.snapshot(context.Background())
		if status.State != "scanning" {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("failed scan timed out")
		}
		time.Sleep(time.Millisecond)
	}
	if status.State != "error" {
		t.Fatalf("failed scan must not publish old data: %+v", status)
	}
}

func TestAvdanyuLocalProxyFiltersUsingScannedCodes(t *testing.T) {
	gin.SetMode(gin.TestMode)
	root := t.TempDir()
	sources := &avdanyuSourceStub{sources: []source.Source{avdanyuTestSource(root)}}
	local := newAvdanyuLocalIndex(sources)
	_, local.rootsKey, _ = local.localRoots(context.Background())
	local.ready = true
	local.scannedAt = time.Now()
	local.rootInfos, _ = avdanyuRootInfos([]avdanyuLocalRoot{{ID: "local-1", Name: "NAS", Path: root}})
	local.codes = []string{"ABC-001"}
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Query().Get("only_local") != "1" {
			t.Errorf("unexpected request method or filter")
		}
		if r.Header.Get("Cookie") != "" || r.Header.Get("Authorization") != "" {
			t.Error("browser credentials were forwarded")
		}
		var body struct { Codes []string `json:"local_codes"` }
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil || len(body.Codes) != 1 || body.Codes[0] != "ABC-001" {
			t.Errorf("invalid local code snapshot")
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"items":[{"code":"ABC-001","local":true}],"total":1}`))
	}))
	defer upstream.Close()
	t.Setenv("MIYABI_AVDANYU_URL", upstream.URL)
	router := gin.New()
	router.GET("/api/avdanyu/*path", avdanyuCatalogueHandler(nil, local))
	response := httptest.NewRecorder()
	router.ServeHTTP(response, httptest.NewRequest(http.MethodGet, "/api/avdanyu/works?only_local=1", nil))
	if response.Code != http.StatusOK || !strings.Contains(response.Body.String(), `"local":true`) {
		t.Fatalf("response = %d %s", response.Code, response.Body.String())
	}
}

func TestAvdanyuLocalFailureDoesNotHideAllCatalogueWorks(t *testing.T) {
	gin.SetMode(gin.TestMode)
	root := t.TempDir()
	sources := &avdanyuSourceStub{sources: []source.Source{avdanyuTestSource(root)}}
	local := newAvdanyuLocalIndex(sources)
	_, local.rootsKey, _ = local.localRoots(context.Background())
	local.ready = true
	local.scannedAt = time.Now()
	local.rootInfos, _ = avdanyuRootInfos([]avdanyuLocalRoot{{ID: "local-1", Name: "NAS", Path: root}})
	local.codes = []string{"ABC-001"}
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method == http.MethodPost {
			http.Error(w, "local matching unavailable", http.StatusServiceUnavailable)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"items":[{"code":"ABC-001"}],"total":1}`))
	}))
	defer upstream.Close()
	t.Setenv("MIYABI_AVDANYU_URL", upstream.URL)
	router := gin.New()
	router.GET("/api/avdanyu/*path", avdanyuCatalogueHandler(nil, local))
	response := httptest.NewRecorder()
	router.ServeHTTP(response, httptest.NewRequest(http.MethodGet, "/api/avdanyu/works", nil))
	if response.Code != http.StatusOK || !strings.Contains(response.Body.String(), `"local_error"`) {
		t.Fatalf("response = %d %s", response.Code, response.Body.String())
	}
}

func TestAvdanyuLocalPresenceCodePreservesAmbiguousSuffix(t *testing.T) {
	for _, test := range []struct{ name, want string }{
		{"ABC-001.strm", "ABC-001"},
		{"ABC-001C.strm", "ABC-001C"},
		{"ABC-001C.avi", "ABC-001C"},
		{"ABC-001CH.webm", "ABC-001CH"},
		{"ABC-001-LTX.mp4", "ABC-001-LTX"},
		{"ABC-001-LTX.ts", "ABC-001-LTX"},
		{"ABF-029-LTX.strm", "ABF-029-LTX"},
		{"ABF-030-LTX-C.strm", "ABF-030-LTX-C"},
		{"ABF-030-C-LTX.strm", "ABF-030-C-LTX"},
		{"ABF-030-C.strm", "ABF-030-C"},
		{"ABC-001-CD1.mp4", "ABC-001"},
	} {
		if got := avdanyuPresenceCode(test.name); got != test.want {
			t.Errorf("%q: got %q, want %q", test.name, got, test.want)
		}
	}
}

func TestAvdanyuLocalNamesWithMultipleCodesAreNotAssigned(t *testing.T) {
	for _, test := range []struct { name string; want bool }{
		{"ABC-001 DEF-002.mp4", true},
		{"123ABC-001 456ABC-001.mp4", true},
		{"ABC-001 060326-001.mp4", true},
		{"ABC-001 T28-001.mp4", true},
		{"ABC-001 HD-002.mp4", true},
		{"ABC-001-DEF-002.mp4", true},
		{"ABC-001_DEF_002.mp4", true},
		{"ABC-001-HD1080.mp4", false},
		{"ABC-001-CD01.mp4", false},
	} {
		if got := avdanyuHasMultipleCodes(test.name); got != test.want {
			t.Errorf("%q: got %t, want %t", test.name, got, test.want)
		}
	}
	root := t.TempDir()
	dir := filepath.Join(root, "ABC-001 DEF-002")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "movie.mp4"), []byte("fixture"), 0600); err != nil {
		t.Fatal(err)
	}
	files, codes, _, err := scanAvdanyuLocalRoots([]avdanyuLocalRoot{{Name: "NAS", Path: root}})
	if err != nil {
		t.Fatal(err)
	}
	if len(codes) != 0 || len(files) != 1 || files[0].ScanIssue != "目录名包含多个番号" {
		t.Fatalf("ambiguous filename was assigned: %+v", files)
	}
}

func TestAvdanyuLocalReportKeepsUnidentifiedAndAmbiguousFiles(t *testing.T) {
	payload := map[string]any{"unmatched": []any{"MISS-001"}, "ambiguous": []any{"DUP-001"}}
	files := []avdanyuLocalFile{{Source: "NAS", Path: "unknown.mkv"}, {Source: "NAS", Path: "missing.strm", Code: "MISS-001"}, {Source: "NAS", Path: "duplicate.strm", Code: "DUP-001"}}
	result, err := avdanyuLocalReport(payload, files, 1)
	if err != nil {
		t.Fatal(err)
	}
	if result["total"] != 3 {
		t.Fatalf("missing local issues: %+v", result)
	}
	if _, err := avdanyuLocalReport(map[string]any{}, files, 1); err == nil { t.Fatal("invalid report was accepted") }
}
