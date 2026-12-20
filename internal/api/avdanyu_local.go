package api

import (
	"context"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"sort"
	"strings"
	"sync"
	"time"

	"github.com/ppxb/miyabi/internal/codeid"
	"github.com/ppxb/miyabi/internal/domain"
	"github.com/ppxb/miyabi/internal/nfo"
	"github.com/ppxb/miyabi/internal/source"
)

type avdanyuLocalRoot struct {
	ID   string `json:"id"`
	Name string `json:"name"`
	Path string `json:"path"`
}

type avdanyuLocalFile struct {
	Source    string `json:"source"`
	Path      string `json:"path"`
	Code      string `json:"code,omitempty"`
	ScanIssue string `json:"-"`
	ID        string `json:"-"`
	RootID    string `json:"-"`
	RootPath  string `json:"-"`
}

var avdanyuCompoundCode = regexp.MustCompile(`(?i)[A-Z0-9]*[A-Z][A-Z0-9]*[-_.][0-9]+[A-Z]?[-_.][A-Z0-9]*[A-Z][A-Z0-9]*[-_.][0-9]+`)
var avdanyuKnownPart = regexp.MustCompile(`(?i)(?:[-_.](?:CD|DISC|PART)[0-9]+|[-_.](?:HD|FHD|UHD|HDR|HEVC|AVC)[0-9]*)+$`)

type avdanyuLocalStatus struct {
	State        string `json:"state"`
	Files        int    `json:"files"`
	Unidentified int    `json:"unidentified"`
	SkippedLinks int    `json:"skipped_links"`
	ScannedAt    string `json:"scanned_at,omitempty"`
	Generation   uint64 `json:"generation"`
	Message      string `json:"message,omitempty"`
	Stale        bool   `json:"stale,omitempty"`
	Scanning     bool   `json:"scanning,omitempty"`
	ScanError    bool   `json:"scan_error,omitempty"`
	CacheError   bool   `json:"cache_error,omitempty"`
}

// avdanyuLocalIndex is separate from the media library: it never opens STRM
// contents or writes to the source, and a failed scan never publishes a partial result.
type avdanyuLocalIndex struct {
	sources      SourceManager
	mu           sync.RWMutex
	rootsKey     string
	running      bool
	ready        bool
	failed       bool
	files        []avdanyuLocalFile
	trailers     []avdanyuLocalFile
	codes        []string
	rootInfos    []os.FileInfo
	skippedLinks int
	scannedAt    time.Time
	generation   uint64
	stale        bool
	cacheError   bool
	cachePath    string
	restoreOnce  sync.Once
	persistMu    sync.Mutex
}

func newAvdanyuLocalIndex(sources SourceManager, dataDirs ...string) *avdanyuLocalIndex {
	index := &avdanyuLocalIndex{sources: sources}
	if len(dataDirs) > 0 && strings.TrimSpace(dataDirs[0]) != "" {
		index.cachePath = filepath.Join(dataDirs[0], "av-atlas-local-snapshot.json")
	}
	return index
}

func (index *avdanyuLocalIndex) localRoots(ctx context.Context) ([]avdanyuLocalRoot, string, error) {
	if index == nil {
		return nil, "", nil
	}
	// A dedicated bind mount avoids changing source settings or queuing cloud scans.
	if path := strings.TrimSpace(os.Getenv("MIYABI_AVDANYU_MEDIA_DIR")); path != "" {
		if !filepath.IsAbs(path) || filepath.Clean(path) == string(filepath.Separator) {
			return nil, "", errors.New("local media path must be an absolute directory")
		}
		roots := []avdanyuLocalRoot{{ID: "avdanyu-media", Name: "本地媒体", Path: filepath.Clean(path)}}
		key, err := json.Marshal(roots)
		return roots, string(key), err
	}
	if index.sources == nil {
		return nil, "", nil
	}
	sources, err := index.sources.List(ctx)
	if err != nil {
		return nil, "", err
	}
	var roots []avdanyuLocalRoot
	for _, item := range sources {
		if item.Kind == source.KindLocal && item.Enabled && strings.TrimSpace(item.Config["path"]) != "" {
			roots = append(roots, avdanyuLocalRoot{ID: item.ID, Name: item.Name, Path: strings.TrimSpace(item.Config["path"])})
		}
	}
	sort.Slice(roots, func(i, j int) bool { return roots[i].ID < roots[j].ID })
	key, err := json.Marshal(roots)
	return roots, string(key), err
}

func (index *avdanyuLocalIndex) snapshot(ctx context.Context) (avdanyuLocalStatus, []string, []avdanyuLocalFile) {
	roots, key, err := index.localRoots(ctx)
	if err != nil {
		return avdanyuLocalStatus{State: "error", Message: "无法读取本地来源配置。"}, nil, nil
	}
	if len(roots) == 0 {
		return avdanyuLocalStatus{State: "unconfigured", Message: "请先挂载本地媒体目录，或在设置中添加并启用本地来源。"}, nil, nil
	}
	index.restoreOnce.Do(func() { index.restoreSnapshot(roots, key) })
	index.mu.RLock()
	defer index.mu.RUnlock()
	if index.running && !index.ready {
		return avdanyuLocalStatus{State: "scanning", Message: "正在扫描本地文件…"}, nil, nil
	}
	if key != index.rootsKey || (!index.ready && !index.failed) {
		return avdanyuLocalStatus{State: "unscanned", Message: "本地来源尚未扫描或配置已改变。"}, nil, nil
	}
	if index.failed && !index.ready {
		return avdanyuLocalStatus{State: "error", Message: "本地扫描失败，请检查目录挂载和读取权限后重试。"}, nil, nil
	}
	currentInfos, err := avdanyuRootInfos(roots)
	if err != nil || len(currentInfos) != len(index.rootInfos) {
		return avdanyuLocalStatus{State: "error", Message: "本地目录当前不可访问，请检查挂载。"}, nil, nil
	}
	for i := range currentInfos {
		if !os.SameFile(currentInfos[i], index.rootInfos[i]) {
			return avdanyuLocalStatus{State: "unscanned", Message: "本地目录挂载已变化，请重新扫描。"}, nil, nil
		}
	}
	status := avdanyuLocalStatus{
		State: "ready", Files: len(index.files), SkippedLinks: index.skippedLinks,
		ScannedAt: index.scannedAt.Format(time.RFC3339Nano), Generation: index.generation,
		Stale: index.stale || index.running || index.failed, Scanning: index.running,
		ScanError: index.failed, CacheError: index.cacheError,
	}
	for _, item := range index.files {
		if item.Code == "" {
			status.Unidentified++
		}
	}
	return status, index.codes, index.files
}

func (index *avdanyuLocalIndex) start(ctx context.Context) error {
	roots, key, err := index.localRoots(ctx)
	if err != nil {
		return errors.New("无法读取本地来源配置。")
	}
	if len(roots) == 0 {
		return errors.New("请先挂载本地媒体目录，或在设置中添加并启用本地来源。")
	}
	index.restoreOnce.Do(func() { index.restoreSnapshot(roots, key) })
	index.mu.Lock()
	if index.running {
		index.mu.Unlock()
		return nil
	}
	if index.rootsKey != key {
		index.ready = false
	}
	index.running = true
	index.rootsKey = key
	index.mu.Unlock()
	go func() {
		before, scanErr := avdanyuRootInfos(roots)
		var files []avdanyuLocalFile
		var trailers []avdanyuLocalFile
		var codes []string
		var skipped int
		if scanErr == nil {
			files, codes, skipped, scanErr = scanAvdanyuLocalRoots(roots, &trailers)
		}
		var after []os.FileInfo
		if scanErr == nil {
			after, scanErr = avdanyuRootInfos(roots)
		}
		if scanErr == nil {
			for i := range before {
				if !os.SameFile(before[i], after[i]) {
					scanErr = errors.New("source mount changed during scan")
					break
				}
			}
		}
		if scanErr == nil { scanErr = avdanyuAssignFileIDs(files, trailers) }
		index.mu.Lock()
		index.running = false
		index.failed = scanErr != nil
		if scanErr == nil {
			index.files, index.codes, index.trailers, index.skippedLinks, index.rootInfos = files, codes, trailers, skipped, after
			index.scannedAt = time.Now().UTC()
			index.generation++
			index.ready = true
			index.stale = false
		} else if index.ready {
			index.stale = true
		}
		index.mu.Unlock()
		if scanErr == nil { index.persistSnapshot() }
	}()
	return nil
}

func avdanyuAssignFileIDs(groups ...[]avdanyuLocalFile) error {
	var nonce [16]byte
	if _, err := rand.Read(nonce[:]); err != nil { return err }
	for _, files := range groups {
		for i := range files {
			id := sha256.Sum256([]byte(string(nonce[:]) + "\x00" + files[i].RootID + "\x00" + files[i].RootPath + "\x00" + files[i].Path))
			files[i].ID = hex.EncodeToString(id[:])
		}
	}
	return nil
}

func (index *avdanyuLocalIndex) trailersForGeneration(generation uint64) ([]avdanyuLocalFile, bool) {
	index.mu.RLock()
	defer index.mu.RUnlock()
	if !index.ready || index.generation != generation { return nil, false }
	return index.trailers, true
}

func avdanyuRootInfos(roots []avdanyuLocalRoot) ([]os.FileInfo, error) {
	infos := make([]os.FileInfo, 0, len(roots))
	for _, root := range roots {
		info, err := os.Stat(root.Path)
		if err != nil {
			return nil, err
		}
		if !info.IsDir() {
			return nil, errors.New("source is not a directory")
		}
		directory, err := os.Open(root.Path)
		if err != nil {
			return nil, err
		}
		_, readErr := directory.Readdirnames(1)
		closeErr := directory.Close()
		if readErr != nil && !errors.Is(readErr, io.EOF) {
			return nil, readErr
		}
		if closeErr != nil {
			return nil, closeErr
		}
		infos = append(infos, info)
	}
	return infos, nil
}

func scanAvdanyuLocalRoots(roots []avdanyuLocalRoot, previews ...*[]avdanyuLocalFile) ([]avdanyuLocalFile, []string, int, error) {
	var files []avdanyuLocalFile
	codes, seen := make(map[string]bool), make(map[string]bool)
	nfoCache := make(map[string]map[string]string)
	skipped := 0
	for _, root := range roots {
		absolute, err := filepath.Abs(root.Path)
		if err != nil {
			return nil, nil, 0, err
		}
		absolute, err = filepath.EvalSymlinks(absolute)
		if err != nil {
			return nil, nil, 0, err
		}
		info, err := os.Stat(absolute)
		if err != nil {
			return nil, nil, 0, err
		}
		if !info.IsDir() {
			return nil, nil, 0, errors.New("source is not a directory")
		}
		err = filepath.WalkDir(absolute, func(path string, entry fs.DirEntry, walkErr error) error {
			if walkErr != nil {
				return walkErr
			}
			if entry.Type()&os.ModeSymlink != 0 {
				skipped++
				return nil
			}
			if entry.IsDir() || !domain.IsMedia(entry.Name()) || seen[path] {
				return nil
			}
			if avdanyuIsPreview(entry.Name()) {
				if len(previews) == 0 || previews[0] == nil || !strings.EqualFold(entry.Name(), "trailer.mp4") || !strings.EqualFold(filepath.Base(filepath.Dir(path)), "trailers") {
					return nil
				}
				workDir := filepath.Base(filepath.Dir(filepath.Dir(path)))
				if avdanyuHasMultipleCodes(workDir) { return nil }
				code := avdanyuPresenceCode(workDir)
				if code == "" || len(code) > 120 { return nil }
				info, err := entry.Info()
				if err != nil { return err }
				if !info.Mode().IsRegular() { return nil }
				relative, err := filepath.Rel(absolute, path)
				if err != nil { return err }
				seen[path] = true
				*previews[0] = append(*previews[0], avdanyuLocalFile{
					Source: root.Name, Path: filepath.ToSlash(relative), Code: code, RootID: root.ID, RootPath: root.Path,
				})
				return nil
			}
			info, err := entry.Info()
			if err != nil {
				return err
			}
			if !info.Mode().IsRegular() {
				return nil
			}
			seen[path] = true
			code, scanIssue := "", ""
			if avdanyuHasMultipleCodes(entry.Name()) {
				scanIssue = "文件名包含多个番号"
			} else {
				code = avdanyuPresenceCode(entry.Name())
				if code == "" {
					parent := filepath.Base(filepath.Dir(path))
					if avdanyuHasMultipleCodes(parent) {
						scanIssue = "目录名包含多个番号"
					} else {
						code = avdanyuPresenceCode(parent)
					}
				}
				if code == "" && scanIssue == "" {
					code = avdanyuLocalNFOCode(path, nfoCache)
				}
			}
			if len(code) > 120 {
				code = ""
			}
			relative, err := filepath.Rel(absolute, path)
			if err != nil {
				return err
			}
			relative = filepath.ToSlash(relative)
			files = append(files, avdanyuLocalFile{
				Source: root.Name, Path: relative, Code: code, ScanIssue: scanIssue,
				RootID: root.ID, RootPath: root.Path,
			})
			if code != "" {
				codes[code] = true
			}
			return nil
		})
		if err != nil {
			return nil, nil, 0, err
		}
	}
	sort.Slice(files, func(i, j int) bool {
		if files[i].Source != files[j].Source {
			return files[i].Source < files[j].Source
		}
		return files[i].Path < files[j].Path
	})
	if len(previews) > 0 && previews[0] != nil {
		sort.Slice(*previews[0], func(i, j int) bool {
			a, b := (*previews[0])[i], (*previews[0])[j]
			if a.Source != b.Source { return a.Source < b.Source }
			return a.Path < b.Path
		})
	}
	list := make([]string, 0, len(codes))
	for code := range codes {
		list = append(list, code)
	}
	sort.Strings(list)
	return files, list, skipped, nil
}

func avdanyuHasMultipleCodes(name string) bool {
	if avdanyuCompoundCode.MatchString(name) {
		return true
	}
	seen := make(map[string]bool)
	for _, token := range codeid.FilenameCandidates(name) {
		seen[token] = true
		if len(seen) > 1 {
			return true
		}
	}
	return false
}

func avdanyuPresenceCode(name string) string {
	parsed, _ := codeid.Parse(name)
	if parsed == "" {
		return ""
	}
	base := name
	if domain.IsMedia(name) {
		base = strings.TrimSuffix(name, filepath.Ext(name))
	}
	layers := codeid.Layers(base)
	if len(layers) > 0 && len(layers[0]) > 0 {
		full := layers[0][0]
		if full != parsed && codeid.Valid(full) && !avdanyuKnownPart.MatchString(full) {
			return full
		}
	}
	return parsed
}

func avdanyuIsPreview(name string) bool {
	stem := strings.ToLower(strings.TrimSuffix(name, filepath.Ext(name)))
	for _, marker := range []string{"trailer", "preview", "sample", "teaser", "预告", "预告片", "样片"} {
		if stem == marker {
			return true
		}
		for _, separator := range []string{"-", "_", ".", " "} {
			if strings.HasSuffix(stem, separator+marker) {
				return true
			}
		}
	}
	return false
}

// Only an NFO with the same filename stem is considered; never guess a match.
func avdanyuLocalNFOCode(path string, cache map[string]map[string]string) string {
	dir, stem := filepath.Dir(path), strings.TrimSuffix(filepath.Base(path), filepath.Ext(path))
	lookup, ok := cache[dir]
	if !ok {
		lookup = make(map[string]string)
		entries, err := os.ReadDir(dir)
		if err != nil {
			return ""
		}
		for _, entry := range entries {
			if !strings.EqualFold(filepath.Ext(entry.Name()), ".nfo") || entry.Type()&os.ModeSymlink != 0 {
				continue
			}
			key := strings.ToLower(entry.Name())
			if _, exists := lookup[key]; exists {
				lookup[key] = ""
			} else {
				lookup[key] = entry.Name()
			}
		}
		cache[dir] = lookup
	}
	name := lookup[strings.ToLower(stem+".nfo")]
	if name == "" {
		return ""
	}
	candidate := filepath.Join(dir, name)
	info, err := os.Lstat(candidate)
	if err != nil || !info.Mode().IsRegular() {
		return ""
	}
	file, err := os.Open(candidate)
	if err != nil {
		return ""
	}
	body, readErr := io.ReadAll(io.LimitReader(file, 1<<20+1))
	closeErr := file.Close()
	if readErr != nil || closeErr != nil || len(body) > 1<<20 {
		return ""
	}
	doc, err := nfo.Decode(body)
	if err != nil {
		return ""
	}
	code := codeid.Normalize(doc.Code)
	if codeid.Valid(code) {
		return code
	}
	return ""
}
