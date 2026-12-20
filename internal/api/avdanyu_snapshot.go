package api

import (
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strings"
	"time"

	"github.com/ppxb/miyabi/internal/domain"
)

// The snapshot contains paths and numbers only, never STRM contents or playback IDs.
type avdanyuSnapshotFile struct {
	RootID string `json:"root_id"`
	Path   string `json:"path"`
	Code   string `json:"code,omitempty"`
	Issue  string `json:"issue,omitempty"`
}

type avdanyuDiskSnapshot struct {
	Version      int                   `json:"version"`
	RootsKey     string                `json:"roots_key"`
	RootIdentity []string              `json:"root_identity"`
	Files        []avdanyuSnapshotFile `json:"files"`
	Trailers     []avdanyuSnapshotFile `json:"trailers"`
	SkippedLinks int                   `json:"skipped_links"`
	ScannedAt    time.Time             `json:"scanned_at"`
}

// Unix filesystems expose device/inode through Stat_t; unsupported platforms
// conservatively rebuild the snapshot instead of trusting a changed mount.
func avdanyuRootIdentity(info os.FileInfo) string {
	value := reflect.ValueOf(info.Sys())
	if !value.IsValid() { return "" }
	if value.Kind() == reflect.Ptr {
		if value.IsNil() { return "" }
		value = value.Elem()
	}
	if value.Kind() != reflect.Struct { return "" }
	device, inode := value.FieldByName("Dev"), value.FieldByName("Ino")
	if !device.IsValid() || !inode.IsValid() || !device.CanInterface() || !inode.CanInterface() { return "" }
	return fmt.Sprintf("%v:%v", device.Interface(), inode.Interface())
}

func avdanyuSnapshotFiles(files []avdanyuLocalFile) []avdanyuSnapshotFile {
	items := make([]avdanyuSnapshotFile, 0, len(files))
	for _, file := range files {
		items = append(items, avdanyuSnapshotFile{RootID: file.RootID, Path: file.Path, Code: file.Code, Issue: file.ScanIssue})
	}
	return items
}

func avdanyuRestoreFiles(items []avdanyuSnapshotFile, roots []avdanyuLocalRoot, preview bool) ([]avdanyuLocalFile, bool) {
	byID := make(map[string]avdanyuLocalRoot, len(roots))
	for _, root := range roots {
		if _, exists := byID[root.ID]; exists { return nil, false }
		byID[root.ID] = root
	}
	files := make([]avdanyuLocalFile, 0, len(items))
	for _, item := range items {
		root, ok := byID[item.RootID]
		path := filepath.FromSlash(item.Path)
		if !ok || !filepath.IsLocal(path) || len(item.Code) > 120 { return nil, false }
		if !domain.IsMedia(filepath.Base(path)) || (!preview && avdanyuIsPreview(filepath.Base(path))) { return nil, false }
		if preview {
			parent := filepath.Base(filepath.Dir(filepath.Dir(path)))
			if !strings.EqualFold(filepath.Base(path), "trailer.mp4") || !strings.EqualFold(filepath.Base(filepath.Dir(path)), "trailers") || item.Code == "" || avdanyuPresenceCode(parent) != item.Code {
				return nil, false
			}
		}
		files = append(files, avdanyuLocalFile{Source: root.Name, Path: item.Path, Code: item.Code, ScanIssue: item.Issue, RootID: root.ID, RootPath: root.Path})
	}
	return files, true
}

func (index *avdanyuLocalIndex) restoreSnapshot(roots []avdanyuLocalRoot, key string) {
	if index.cachePath == "" { return }
	file, err := os.Open(index.cachePath)
	if err != nil { return }
	defer file.Close()
	var saved avdanyuDiskSnapshot
	if json.NewDecoder(io.LimitReader(file, 128<<20)).Decode(&saved) != nil || saved.Version != 1 || saved.RootsKey != key || saved.ScannedAt.IsZero() || saved.SkippedLinks < 0 {
		return
	}
	files, ok := avdanyuRestoreFiles(saved.Files, roots, false)
	if !ok { return }
	trailers, ok := avdanyuRestoreFiles(saved.Trailers, roots, true)
	if !ok { return }
	infos, err := avdanyuRootInfos(roots)
	if err != nil || avdanyuAssignFileIDs(files, trailers) != nil { return }
	if len(saved.RootIdentity) != len(infos) { return }
	for i, info := range infos {
		identity := avdanyuRootIdentity(info)
		if identity == "" || saved.RootIdentity[i] != identity { return }
	}
	set := make(map[string]bool)
	for _, item := range files { if item.Code != "" { set[item.Code] = true } }
	codes := make([]string, 0, len(set))
	for code := range set { codes = append(codes, code) }
	sort.Strings(codes)
	index.mu.Lock()
	defer index.mu.Unlock()
	index.rootsKey, index.files, index.trailers, index.codes = key, files, trailers, codes
	index.rootInfos, index.skippedLinks, index.scannedAt = infos, saved.SkippedLinks, saved.ScannedAt
	index.ready, index.stale, index.generation = true, true, 1
}

func (index *avdanyuLocalIndex) persistSnapshot() {
	if index.cachePath == "" { return }
	index.persistMu.Lock()
	defer index.persistMu.Unlock()
	index.mu.RLock()
	if !index.ready { index.mu.RUnlock(); return }
	saved := avdanyuDiskSnapshot{Version: 1, RootsKey: index.rootsKey, Files: avdanyuSnapshotFiles(index.files),
		Trailers: avdanyuSnapshotFiles(index.trailers), SkippedLinks: index.skippedLinks, ScannedAt: index.scannedAt}
	for _, info := range index.rootInfos { saved.RootIdentity = append(saved.RootIdentity, avdanyuRootIdentity(info)) }
	index.mu.RUnlock()
	data, err := json.Marshal(saved)
	for _, identity := range saved.RootIdentity { if identity == "" { err = fmt.Errorf("root identity unavailable"); break } }
	if err == nil { err = os.MkdirAll(filepath.Dir(index.cachePath), 0700) }
	var file *os.File
	if err == nil { file, err = os.CreateTemp(filepath.Dir(index.cachePath), ".av-atlas-snapshot-*") }
	if err == nil {
		_, err = file.Write(data)
		if err == nil { err = file.Sync() }
		closeErr := file.Close()
		if err == nil { err = closeErr }
		if err == nil { err = os.Rename(file.Name(), index.cachePath) }
	}
	index.mu.Lock()
	index.cacheError = err != nil
	index.mu.Unlock()
}
