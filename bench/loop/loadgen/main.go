// loadgen: closed-loop load. C workers, each bound to profile p((w%N)+1) and its own session, send turns
// back to back for DUR seconds. Prints throughput and latency percentiles.
// usage: loadgen BASEPORTS(comma list; profile i goes to ports[(i-1)%len]) NPROFILES C DUR_S [newsession]
package main

import (
	"bytes"
	"fmt"
	"io"
	"net/http"
	"os"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
)

func main() {
	ports := strings.Split(os.Args[1], ",")
	n, _ := strconv.Atoi(os.Args[2])
	c, _ := strconv.Atoi(os.Args[3])
	dur, _ := strconv.Atoi(os.Args[4])
	newSess := len(os.Args) > 5 && os.Args[5] == "newsession"
	cl := &http.Client{Timeout: 600 * time.Second, Transport: &http.Transport{MaxIdleConnsPerHost: 4096, MaxConnsPerHost: 0}}
	var mu sync.Mutex
	var lat []float64
	errs := 0
	deadline := time.Now().Add(time.Duration(dur) * time.Second)
	t0 := time.Now()
	var wg sync.WaitGroup
	for w := 0; w < c; w++ {
		wg.Add(1)
		go func(w int) {
			defer wg.Done()
			p := w%n + 1
			port := ports[(p-1)%len(ports)]
			k := 0
			for time.Now().Before(deadline) {
				k++
				sess := fmt.Sprintf("w%d", w)
				if newSess { sess = fmt.Sprintf("w%d-%d", w, k) }
				body := fmt.Sprintf(`{"model":"hermes-agent","messages":[{"role":"user","content":"oi %d"}]}`, k)
				req, _ := http.NewRequest("POST", fmt.Sprintf("http://127.0.0.1:%s/p/p%d/v1/chat/completions", port, p), bytes.NewBufferString(body))
				req.Header.Set("Authorization", fmt.Sprintf("Bearer key-profile-%03d-xyz", p))
				req.Header.Set("Content-Type", "application/json")
				req.Header.Set("X-Hermes-Session-Id", sess)
				s := time.Now()
				resp, err := cl.Do(req)
				ok := err == nil && resp.StatusCode == 200
				if err == nil { io.Copy(io.Discard, resp.Body); resp.Body.Close() }
				el := time.Since(s).Seconds()
				mu.Lock()
				if ok { lat = append(lat, el) } else { errs++ }
				mu.Unlock()
				if !ok { time.Sleep(200 * time.Millisecond) }
			}
		}(w)
	}
	wg.Wait()
	wall := time.Since(t0).Seconds()
	sort.Float64s(lat)
	q := func(f float64) float64 { if len(lat) == 0 { return 0 }; return lat[int(f*float64(len(lat)-1))] }
	fmt.Printf("c=%d ok=%d err=%d wall_s=%.1f turns_per_s=%.2f p50=%.2f p90=%.2f p99=%.2f max=%.2f\n",
		c, len(lat), errs, wall, float64(len(lat))/wall, q(.5), q(.9), q(.99), q(1))
}
