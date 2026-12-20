package api

import (
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func avdanyuSnapshotFixture(t *testing.T) (string, string) {
	t.Helper()
	root, data := t.TempDir(), t.TempDir()
	work := filepath.Join(root, "JAV_output", "ABF", "ABF-001-LTX-C")
	if err := os.MkdirAll(filepath.Join(work, "trailers"), 0700); err != nil { t.Fatal(err) }
	if err := os.WriteFile(filepath.Join(work, "ABF-001-LTX-C.strm"), []byte("https://private.example/fixture"), 0600); err != nil { t.Fatal(err) }
	if err := os.WriteFile(filepath.Join(work, "trailers", "trailer.mp4"), []byte("0123456789"), 0600); err != nil { t.Fatal(err) }
	t.Setenv("MIYABI_AVDANYU_MEDIA_DIR", root)
	return root, data
}

func avdanyuWaitSnapshot(t *testing.T, index *avdanyuLocalIndex, path string) (avdanyuLocalStatus, []avdanyuLocalFile) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	for time.Now().Before(deadline) {
		status, _, files := index.snapshot(context.Background())
		if status.State == "ready" {
			if _, err := os.Stat(path); err == nil { return status, files }
		}
		if status.State == "error" { t.Fatalf("scan failed: %+v", status) }
		time.Sleep(5 * time.Millisecond)
	}
	t.Fatal("snapshot save timed out")
	return avdanyuLocalStatus{}, nil
}

func TestAvdanyuSnapshotRestoresFilesAndLocalTrailer(t *testing.T) {
	_, data := avdanyuSnapshotFixture(t)
	index := newAvdanyuLocalIndex(nil, data)
	if err := index.start(context.Background()); err != nil { t.Fatal(err) }
	path := filepath.Join(data, "av-atlas-local-snapshot.json")
	status, files := avdanyuWaitSnapshot(t, index, path)
	trailers, ok := index.trailersForGeneration(status.Generation)
	if !ok || len(files) != 1 || len(trailers) != 1 || trailers[0].Code != "ABF-001-LTX-C" {
		t.Fatalf("unexpected scan: files=%d trailers=%d", len(files), len(trailers))
	}
	body, err := os.ReadFile(path)
	if err != nil { t.Fatal(err) }
	if strings.Contains(string(body), "private.example") || strings.Contains(string(body), files[0].ID) {
		t.Fatal("snapshot persisted a STRM target or playback ID")
	}
	restored := newAvdanyuLocalIndex(nil, data)
	restoredStatus, codes, restoredFiles := restored.snapshot(context.Background())
	restoredTrailers, valid := restored.trailersForGeneration(restoredStatus.Generation)
	if restoredStatus.State != "ready" || !restoredStatus.Stale || len(codes) != 1 || len(restoredFiles) != 1 || !valid || len(restoredTrailers) != 1 {
		t.Fatalf("snapshot was not restored: %+v", restoredStatus)
	}
	if restoredFiles[0].ID == files[0].ID || restoredTrailers[0].ID == trailers[0].ID { t.Fatal("restored IDs were not renewed") }
	file, _, err := restored.openMedia(context.Background(), restoredTrailers[0].ID)
	if err != nil { t.Fatal(err) }
	content, err := io.ReadAll(file)
	file.Close()
	if err != nil || string(content) != "0123456789" { t.Fatal("restored trailer was not readable") }
	restored.mu.Lock()
	restored.running = true
	restored.mu.Unlock()
	during, _, _ := restored.snapshot(context.Background())
	if during.State != "ready" || !during.Scanning || !during.Stale { t.Fatalf("old snapshot not available during scan: %+v", during) }
	file, _, err = restored.openMedia(context.Background(), restoredFiles[0].ID)
	if err != nil { t.Fatal("existing file must remain available during rescan") }
	file.Close()
	changedRoot := t.TempDir()
	t.Setenv("MIYABI_AVDANYU_MEDIA_DIR", changedRoot)
	if state, _, _ := newAvdanyuLocalIndex(nil, data).snapshot(context.Background()); state.State != "unscanned" {
		t.Fatalf("old snapshot accepted for a different root: %+v", state)
	}
}

func TestAvdanyuSnapshotRejectsEscapingPaths(t *testing.T) {
	root, data := avdanyuSnapshotFixture(t)
	index := newAvdanyuLocalIndex(nil, data)
	_, key, err := index.localRoots(context.Background())
	if err != nil { t.Fatal(err) }
	saved := avdanyuDiskSnapshot{Version: 1, RootsKey: key, ScannedAt: time.Now(), Files: []avdanyuSnapshotFile{{RootID: "avdanyu-media", Path: "../outside.mp4", Code: "ABC-001"}}}
	body, _ := json.Marshal(saved)
	if err := os.WriteFile(filepath.Join(data, "av-atlas-local-snapshot.json"), body, 0600); err != nil { t.Fatal(err) }
	if state, _, _ := index.snapshot(context.Background()); state.State != "unscanned" { t.Fatalf("unsafe snapshot accepted for %s", root) }
}

func TestAvdanyuSnapshotRejectsReplacedRoot(t *testing.T) {
	parent, data := t.TempDir(), t.TempDir()
	root := filepath.Join(parent, "media")
	if err := os.Mkdir(root, 0700); err != nil { t.Fatal(err) }
	if err := os.WriteFile(filepath.Join(root, "ABC-001.mp4"), []byte("original"), 0600); err != nil { t.Fatal(err) }
	t.Setenv("MIYABI_AVDANYU_MEDIA_DIR", root)
	index := newAvdanyuLocalIndex(nil, data)
	if err := index.start(context.Background()); err != nil { t.Fatal(err) }
	avdanyuWaitSnapshot(t, index, filepath.Join(data, "av-atlas-local-snapshot.json"))
	if err := os.Rename(root, filepath.Join(parent, "old-media")); err != nil { t.Fatal(err) }
	if err := os.Mkdir(root, 0700); err != nil { t.Fatal(err) }
	if err := os.WriteFile(filepath.Join(root, "ABC-001.mp4"), []byte("replacement"), 0600); err != nil { t.Fatal(err) }
	status, _, files := newAvdanyuLocalIndex(nil, data).snapshot(context.Background())
	if status.State != "unscanned" || len(files) != 0 { t.Fatalf("replaced root accepted: %+v", status) }
}

func TestAvdanyuTrailerOnlyDoesNotCountAsLocalMain(t *testing.T) {
	root := t.TempDir()
	dir := filepath.Join(root, "ABF-001-LTX-C", "trailers")
	if err := os.MkdirAll(dir, 0700); err != nil { t.Fatal(err) }
	if err := os.WriteFile(filepath.Join(dir, "trailer.mp4"), []byte("preview"), 0600); err != nil { t.Fatal(err) }
	var previews []avdanyuLocalFile
	files, codes, _, err := scanAvdanyuLocalRoots([]avdanyuLocalRoot{{ID: "1", Name: "NAS", Path: root}}, &previews)
	if err != nil || len(files) != 0 || len(codes) != 0 || len(previews) != 1 || previews[0].Code != "ABF-001-LTX-C" {
		t.Fatalf("preview was treated as main media: files=%d codes=%d previews=%d err=%v", len(files), len(codes), len(previews), err)
	}
}

func TestAvdanyuWorkFilesIncludeLocalTrailerAndServeRange(t *testing.T) {
	root, _ := avdanyuSnapshotFixture(t)
	index, _ := avdanyuReadyPlaybackIndex(t, root)
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"codes":["ABF-001-LTX-C"]}`))
	}))
	defer upstream.Close()
	t.Setenv("MIYABI_AVDANYU_URL", upstream.URL)
	router := avdanyuPlaybackTestRouter(index)
	result := httptest.NewRecorder()
	router.ServeHTTP(result, httptest.NewRequest(http.MethodGet, "/api/avdanyu/works/1/files", nil))
	var body struct {
		Items []struct{ ID string } `json:"items"`
		Trailers []struct{ ID string } `json:"trailers"`
	}
	if err := json.Unmarshal(result.Body.Bytes(), &body); err != nil || result.Code != http.StatusOK || len(body.Items) != 1 || len(body.Trailers) != 1 {
		t.Fatalf("work files response: %d %s", result.Code, result.Body.String())
	}
	if strings.Contains(result.Body.String(), root) || strings.Contains(result.Body.String(), "private.example") { t.Fatal("response leaked source path or STRM target") }
	req := httptest.NewRequest(http.MethodGet, "/api/avdanyu/local-play/"+body.Trailers[0].ID, nil)
	req.Header.Set("Range", "bytes=2-5")
	res := httptest.NewRecorder()
	router.ServeHTTP(res, req)
	if res.Code != http.StatusPartialContent || res.Body.String() != "2345" { t.Fatalf("trailer range: %d %q", res.Code, res.Body.String()) }
}

func TestAvdanyuAllWorksDoesNotWaitForLocalScan(t *testing.T) {
	root := t.TempDir()
	t.Setenv("MIYABI_AVDANYU_MEDIA_DIR", root)
	index := newAvdanyuLocalIndex(nil)
	index.running = true
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodGet { t.Errorf("all-works request unexpectedly included local data") }
		_, _ = w.Write([]byte(`{"items":[],"total":0}`))
	}))
	defer upstream.Close()
	t.Setenv("MIYABI_AVDANYU_URL", upstream.URL)
	router := avdanyuPlaybackTestRouter(index)
	all := httptest.NewRecorder()
	router.ServeHTTP(all, httptest.NewRequest(http.MethodGet, "/api/avdanyu/works?include_local=0", nil))
	if all.Code != http.StatusOK { t.Fatalf("all works blocked during scan: %d %s", all.Code, all.Body.String()) }
	local := httptest.NewRecorder()
	router.ServeHTTP(local, httptest.NewRequest(http.MethodGet, "/api/avdanyu/works?only_local=1&include_local=0", nil))
	if local.Code != http.StatusServiceUnavailable { t.Fatalf("only-local bypassed scan: %d", local.Code) }
}
