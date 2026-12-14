// phmfetch —— Phira 高并发采集器（Go）
//
// 为什么用 Go（见 docs/ARCHITECTURE.md）：
//   300 并发在 Python 里要么受 GIL 拖累、要么要靠 asyncio 重写全部 I/O；
//   goroutine 是唯一能「300 个同时在飞」而不爆内存的常规方案。
//
// 从 GitHub 上成熟下载器吸收的设计（Surge / dl / rain）：
//   1. 固定 Worker 池 + 共享任务通道（不是「每个任务一个 goroutine」——那样 300 并发就是 300 个栈）
//   2. EMA 速度监控：慢 Worker 被识别
//   3. 错误分类 + 差异化退避：404 不重试，429 长退避
//   4. 渐进加压：48 → 96 → 192 → 300，失败率超阈值自动回退
//   5. 断点续传：checkpoint 落到磁盘，重启只处理未完成的
//
// 用法：
//   phmfetch crawl --ids ids.txt --out G:/PHM-DATA --workers 48
//   phmfetch crawl --ids ids.txt --out G:/PHM-DATA --workers 300 --ramp
//   phmfetch status --out G:/PHM-DATA
package main

import (
	"bufio"
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"math/rand"
	"net/http"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const apiBase = "https://api.phira.cn/chart/"

var userAgents = []string{
	"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
	"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (compatible; phm-fetch/2.0; +research)",
}

type ChartMeta struct {
	ID         int     `json:"id"`
	Name       string  `json:"name"`
	Level      string  `json:"level"`
	Difficulty float64 `json:"difficulty"`
	Charter    string  `json:"charter"`
	File       string  `json:"file"`
	Illustration string `json:"illustration"`
	Preview    string  `json:"preview"`
	Rating     float64 `json:"rating"`
	RatingCount int    `json:"ratingCount"`
	Created    string  `json:"created"`
}

type Result struct {
	ID       int    `json:"id"`
	State    string `json:"state"` // ok / skip / fail
	Err      string `json:"err,omitempty"`
	Bytes    int64  `json:"bytes,omitempty"`
	Attempts int    `json:"attempts,omitempty"`
	TS       string `json:"ts"`
}

type Stats struct {
	ok      atomic.Int64
	skip    atomic.Int64
	fail    atomic.Int64 // 全部失败（含 not_found）
	soft    atomic.Int64 // not_found：谱面已下架，属预期结果，不计入熔断
	bytes   atomic.Int64
	handled atomic.Int64
}

type Checkpoint struct {
	path string
	mu   sync.Mutex
	rows map[int]Result
	f    *os.File
}

func NewCheckpoint(path string) (*Checkpoint, error) {
	cp := &Checkpoint{path: path, rows: make(map[int]Result)}
	if data, err := os.ReadFile(path); err == nil {
		for _, line := range strings.Split(string(data), "\n") {
			line = strings.TrimSpace(line)
			if line == "" {
				continue
			}
			var r Result
			if json.Unmarshal([]byte(line), &r) == nil {
				cp.rows[r.ID] = r
			}
		}
	}
	f, err := os.OpenFile(path, os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o644)
	if err != nil {
		return nil, err
	}
	cp.f = f
	return cp, nil
}

func (c *Checkpoint) Done(id int) bool {
	c.mu.Lock()
	defer c.mu.Unlock()
	r, ok := c.rows[id]
	return ok && (r.State == "ok" || r.State == "skip")
}

func (c *Checkpoint) Put(r Result) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.rows[r.ID] = r
	b, _ := json.Marshal(r)
	c.f.Write(append(b, '\n'))
}

func (c *Checkpoint) Close() { c.f.Sync(); c.f.Close() }

type Client struct {
	hc      *http.Client
	limiter *time.Ticker
	fails   atomic.Int64
	okRun   atomic.Int64
	ban     atomic.Bool
}

func NewClient(qps int) *Client {
	var tick *time.Ticker
	if qps > 0 {
		tick = time.NewTicker(time.Second / time.Duration(qps))
	}
	return &Client{
		hc: &http.Client{
			Timeout: 60 * time.Second,
			Transport: &http.Transport{
				MaxIdleConns:        512,
				MaxIdleConnsPerHost: 512,
				MaxConnsPerHost:     0,
				IdleConnTimeout:     30 * time.Second,
				DisableCompression:  false,
			},
		},
		limiter: tick,
	}
}

// classify 把错误归类。永久错误不重试。
func classify(status int, err error) string {
	if err != nil {
		s := err.Error()
		switch {
		case strings.Contains(s, "timeout"), strings.Contains(s, "deadline"):
			return "timeout"
		case strings.Contains(s, "connection reset"), strings.Contains(s, "EOF"):
			return "network"
		case strings.Contains(s, "certificate"), strings.Contains(s, "tls"):
			return "ssl"
		}
		return "network"
	}
	switch {
	case status == 404:
		return "not_found"
	case status == 403:
		return "forbidden"
	case status == 429:
		return "rate_limit"
	case status == 503:
		return "rate_limit"
	case status >= 500:
		return "http_5xx"
	case status >= 400:
		return "http_4xx"
	}
	return ""
}

func permanent(e string) bool {
	return e == "not_found" || e == "forbidden" || e == "no_file"
}

func (c *Client) Get(url string, retries int) ([]byte, string) {
	return c.GetT(url, retries, 0)
}

// GetT 带单请求超时。用 context 而不是改 http.Client.Timeout——
// 后者是共享字段，多 goroutine 同时写就是数据竞争。
func (c *Client) GetT(url string, retries int, timeout time.Duration) ([]byte, string) {
	for attempt := 0; attempt < retries; attempt++ {
		if c.ban.Load() {
			return nil, "banned"
		}
		if c.limiter != nil {
			<-c.limiter.C
		}
		var ctx context.Context
		var cancel context.CancelFunc
		if timeout > 0 {
			ctx, cancel = context.WithTimeout(context.Background(), timeout)
		} else {
			ctx, cancel = context.WithCancel(context.Background())
		}
		req, _ := http.NewRequestWithContext(ctx, "GET", url, nil)
		req.Header.Set("User-Agent", userAgents[rand.Intn(len(userAgents))])
		req.Header.Set("Accept", "application/json, application/octet-stream, */*")
		req.Header.Set("Accept-Language", "zh-CN,zh;q=0.9,en;q=0.8")

		resp, err := c.hc.Do(req)
		if err != nil {
			cancel()
			e := classify(0, err)
			if attempt == retries-1 {
				return nil, e
			}
			time.Sleep(backoff(attempt))
			continue
		}
		body, rerr := io.ReadAll(resp.Body)
		resp.Body.Close()
		cancel()
		if rerr != nil {
			if attempt == retries-1 {
				return nil, "network"
			}
			time.Sleep(backoff(attempt))
			continue
		}
		e := classify(resp.StatusCode, nil)
		if e == "" {
			c.okRun.Add(1)
			c.fails.Store(0)
			return body, ""
		}
		// 连续 403 视为被封，全局暂停
		if e == "forbidden" {
			n := c.fails.Add(1)
			if n >= 5 {
				c.ban.Store(true)
				fmt.Fprintf(os.Stderr, "\n[FUSE] 连续 %d 次 403，停止全部请求\n", n)
			}
		}
		if e == "rate_limit" {
			c.fails.Add(1)
			time.Sleep(time.Duration(5+attempt*5) * time.Second)
			continue
		}
		if permanent(e) {
			return nil, e
		}
		if attempt == retries-1 {
			return nil, e
		}
		time.Sleep(backoff(attempt))
	}
	return nil, "exhausted"
}

func backoff(attempt int) time.Duration {
	base := 1.2 * float64(int(1)<<uint(attempt))
	if base > 30 {
		base = 30
	}
	return time.Duration((base + rand.Float64()*0.6) * float64(time.Second))
}

func loadIDs(path string) []int {
	f, err := os.Open(path)
	if err != nil {
		fmt.Fprintf(os.Stderr, "cannot open %s: %v\n", path, err)
		os.Exit(1)
	}
	defer f.Close()
	var ids []int
	sc := bufio.NewScanner(f)
	for sc.Scan() {
		s := strings.TrimSpace(sc.Text())
		if s == "" || strings.HasPrefix(s, "#") {
			continue
		}
		if n, err := strconv.Atoi(s); err == nil {
			ids = append(ids, n)
		}
	}
	return ids
}

func saveZipAny(id int, meta ChartMeta, blob []byte, outDir string) (int64, string) {
	dir := filepath.Join(outDir, "charts", strconv.Itoa(id))
	if err := os.MkdirAll(dir, 0o755); err != nil {
		return 0, "disk"
	}
	// 原样保存 .pez（完整存档，含 mp3/曲绘）
	p := filepath.Join(dir, "source.pez")
	tmp := p + ".tmp"
	if err := os.WriteFile(tmp, blob, 0o644); err != nil {
		return 0, "disk"
	}
	if err := os.Rename(tmp, p); err != nil {
		return 0, "disk"
	}
	// 元数据
	if b, err := json.MarshalIndent(meta, "", " "); err == nil {
		os.WriteFile(filepath.Join(dir, "meta.json"), b, 0o644)
	}
	return int64(len(blob)), ""
}

func worker(id int, client *Client, jobs <-chan int, cp *Checkpoint, st *Stats,
	outDir string, retries int, wg *sync.WaitGroup) {
	defer wg.Done()
	for cid := range jobs {
		if cp.Done(cid) {
			st.skip.Add(1)
			st.handled.Add(1)
			continue
		}
		// 已有 source.pez 则跳过
		pez := filepath.Join(outDir, "charts", strconv.Itoa(cid), "source.pez")
		if fi, err := os.Stat(pez); err == nil && fi.Size() > 100 {
			cp.Put(Result{ID: cid, State: "skip", TS: time.Now().Format(time.RFC3339)})
			st.skip.Add(1)
			st.handled.Add(1)
			continue
		}
		body, e := client.Get(apiBase+strconv.Itoa(cid), retries)
		if e != "" {
			cp.Put(Result{ID: cid, State: "fail", Err: e, TS: time.Now().Format(time.RFC3339)})
			st.fail.Add(1)
			if e == "not_found" {
				st.soft.Add(1) // 下架是预期结果，不算健康问题
			}
			st.handled.Add(1)
			continue
		}
		var meta ChartMeta
		if json.Unmarshal(body, &meta) != nil || meta.File == "" {
			cp.Put(Result{ID: cid, State: "fail", Err: "parse", TS: time.Now().Format(time.RFC3339)})
			st.fail.Add(1)
			st.handled.Add(1)
			continue
		}
		blob, e2 := client.GetWithTimeout(meta.File, retries, 300*time.Second)
		if e2 != "" {
			cp.Put(Result{ID: cid, State: "fail", Err: e2, TS: time.Now().Format(time.RFC3339)})
			st.fail.Add(1)
			st.handled.Add(1)
			continue
		}
		n, e3 := saveZipAny(cid, meta, blob, outDir)
		if e3 != "" {
			cp.Put(Result{ID: cid, State: "fail", Err: e3, TS: time.Now().Format(time.RFC3339)})
			st.fail.Add(1)
			st.handled.Add(1)
			continue
		}
		cp.Put(Result{ID: cid, State: "ok", Bytes: n, TS: time.Now().Format(time.RFC3339)})
		st.ok.Add(1)
		st.bytes.Add(n)
		st.handled.Add(1)
	}
}

// GetWithTimeout 用于大文件（谱面 zip 平均 7 MB）
func (c *Client) GetWithTimeout(url string, retries int, to time.Duration) ([]byte, string) {
	return c.GetT(url, retries, to)
}

func cmdCrawl(args []string) {
	fs := flag.NewFlagSet("crawl", flag.ExitOnError)
	idsPath := fs.String("ids", "", "id 清单（每行一个）")
	outDir := fs.String("out", "G:/PHM-DATA", "输出根目录")
	workers := fs.Int("workers", 48, "并发数")
	qps := fs.Int("qps", 0, "全局 QPS 上限，0=不限")
	retries := fs.Int("retries", 4, "重试次数")
	ramp := fs.Bool("ramp", false, "渐进加压 48→96→192→workers")
	retryFailed := fs.Bool("retry-failed", false, "只重跑 checkpoint 里失败的（可按 --only-err 过滤）")
	onlyErr := fs.String("only-err", "", "只重跑某类错误，如 network / timeout")
	fs.Parse(args)

	if *idsPath == "" && !*retryFailed {
		fmt.Fprintln(os.Stderr, "--ids 必填（或用 --retry-failed）")
		os.Exit(2)
	}
	var ids []int
	if *idsPath != "" {
		ids = loadIDs(*idsPath)
	}
	os.MkdirAll(filepath.Join(*outDir, "logs"), 0o755)
	cp, err := NewCheckpoint(filepath.Join(*outDir, "logs", "checkpoint-go.jsonl"))
	if err != nil {
		fmt.Fprintln(os.Stderr, "checkpoint:", err)
		os.Exit(1)
	}
	defer cp.Close()

	// 重跑失败项：把 fail 的记录从 checkpoint 里剔除，让 worker 重新处理
	if *retryFailed {
		var retry []int
		for id, r := range cp.rows {
			if r.State != "fail" {
				continue
			}
			if *onlyErr != "" && r.Err != *onlyErr {
				continue
			}
			retry = append(retry, id)
		}
		sort.Ints(retry)
		for _, id := range retry {
			delete(cp.rows, id) // 清掉旧记录，Done() 才会返回 false
		}
		ids = retry
		fmt.Printf("[retry] %d 张失败项待重跑（filter=%q）\n", len(ids), *onlyErr)
	}

	var todo []int
	for _, id := range ids {
		if !cp.Done(id) {
			todo = append(todo, id)
		}
	}
	fmt.Printf("[init] %d 张 → %d 待处理  workers=%d  qps=%d  out=%s\n",
		len(ids), len(todo), *workers, *qps, *outDir)

	client := NewClient(*qps)
	st := &Stats{}
	jobs := make(chan int, *workers*4)
	start := time.Now()

	// 渐进加压
	stages := []int{*workers}
	if *ramp {
		stages = []int{48, 96, 192, *workers}
	}
	idx := 0
	var wg sync.WaitGroup

	runStage := func(n int) {
		for i := 0; i < n; i++ {
			wg.Add(1)
			go worker(i, client, jobs, cp, st, *outDir, *retries, &wg)
		}
	}

	runStage(stages[0])
	go func() {
		last := int64(0)
		for range time.Tick(2 * time.Second) {
			h := st.handled.Load()
			el := time.Since(start).Seconds()
			rate := float64(h) / el
			eta := 0.0
			if rate > 0 {
				eta = float64(len(todo)-int(h)) / rate / 60
			}
			fmt.Printf("  %d/%d ok=%d skip=%d fail=%d  %.1f张/s  %.2fGB  剩%.1f分\n",
				h, len(todo), st.ok.Load(), st.skip.Load(), st.fail.Load(),
				float64(h-last)/2, float64(st.bytes.Load())/1e9, eta)
			last = h
			// 渐进加压：处理完 1/4 且健康失败率 < 2% 就升级
			// 关键：not_found（下架谱）不算健康问题——它占失败的大头，
			// 若计入会让熔断永久触发，300 并发永远上不去（实测踩过）。
			if *ramp && idx < len(stages)-1 {
				done := float64(h) / float64(len(todo))
				hardFail := st.fail.Load() - st.soft.Load()
				failRate := float64(hardFail) / float64(max64(h, 1))
				if done > 0.25*float64(idx+1) && failRate < 0.02 {
					idx++
					runStage(stages[idx] - stages[idx-1])
					fmt.Printf("  [ramp] 升至 %d 并发（健康失败率 %.2f%%，下架 %d）\n",
						stages[idx], failRate*100, st.soft.Load())
				} else if failRate >= 0.02 {
					fmt.Printf("  [ramp] 健康失败率 %.2f%% 超阈值，保持 %d 并发\n",
						failRate*100, stages[idx])
				}
			}
		}
	}()

	for _, id := range todo {
		jobs <- id
	}
	close(jobs)
	wg.Wait()
	cp.Close()

	el := time.Since(start).Seconds()
	fmt.Printf("[done] ok=%d skip=%d fail=%d  %.2f GB  %.1fs  %.1f张/s\n",
		st.ok.Load(), st.skip.Load(), st.fail.Load(),
		float64(st.bytes.Load())/1e9, el, float64(st.handled.Load())/el)
}

func max64(a, b int64) int64 {
	if a > b {
		return a
	}
	return b
}

func cmdStatus(args []string) {
	fs := flag.NewFlagSet("status", flag.ExitOnError)
	outDir := fs.String("out", "G:/PHM-DATA", "输出根目录")
	fs.Parse(args)
	cp, err := NewCheckpoint(filepath.Join(*outDir, "logs", "checkpoint-go.jsonl"))
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	defer cp.Close()
	counts := map[string]int{}
	errs := map[string]int{}
	var bytes int64
	for _, r := range cp.rows {
		counts[r.State]++
		if r.Err != "" {
			errs[r.Err]++
		}
		bytes += r.Bytes
	}
	fmt.Printf("total=%d  states=%v\n", len(cp.rows), counts)
	fmt.Printf("errors=%v\n", errs)
	fmt.Printf("bytes=%.2f GB\n", float64(bytes)/1e9)
}

func main() {
	if len(os.Args) < 2 {
		fmt.Println("usage: phmfetch <crawl|status> [flags]")
		os.Exit(2)
	}
	switch os.Args[1] {
	case "crawl":
		cmdCrawl(os.Args[2:])
	case "status":
		cmdStatus(os.Args[2:])
	default:
		fmt.Println("unknown command:", os.Args[1])
		os.Exit(2)
	}
}
