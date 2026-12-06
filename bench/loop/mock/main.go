// mock: OpenAI-compatible fake model. Same output as bench/mockllm.py, in Go so it never is the bottleneck.
// usage: mock PORT DELAY_MS
package main

import (
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
)

var calls, bodyBytes, toolsBytes atomic.Int64

func main() {
	port := os.Args[1]
	d, _ := strconv.Atoi(os.Args[2])
	delay := time.Duration(d) * time.Millisecond
	http.HandleFunc("/stats", func(w http.ResponseWriter, r *http.Request) {
		n := calls.Load()
		if n == 0 { n = 1 }
		fmt.Fprintf(w, "calls=%d avg_body=%d avg_tools=%d\n", calls.Load(), bodyBytes.Load()/n, toolsBytes.Load()/n)
	})
	http.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.Method == "GET" {
			w.Header().Set("Content-Type", "application/json")
			if strings.HasSuffix(strings.TrimRight(r.URL.Path, "/"), "/models") {
				io.WriteString(w, `{"object":"list","data":[{"id":"mock-model","object":"model","owned_by":"me","context_length":128000}]}`)
				return
			}
			io.WriteString(w, `{"ok":true}`)
			return
		}
		b, _ := io.ReadAll(r.Body)
		var body struct {
			Stream   bool              `json:"stream"`
			Messages []json.RawMessage `json:"messages"`
			Tools    json.RawMessage   `json:"tools"`
		}
		json.Unmarshal(b, &body)
		if os.Getenv("MOCKLOG") != "" { fmt.Fprintf(os.Stderr, "body=%d tools=%d msgs=%d stream=%v\n", len(b), len(body.Tools), len(body.Messages), body.Stream) }
		if os.Getenv("MOCKLOG") != "" && len(body.Tools) == 0 { fmt.Fprintf(os.Stderr, "AUX %.300s\n", string(b)) }
		calls.Add(1); bodyBytes.Add(int64(len(b))); toolsBytes.Add(int64(len(body.Tools)))
		reply := strings.Repeat("Resposta simulada. ", 40) + "(eco)"
		time.Sleep(delay)
		usage := map[string]int{"prompt_tokens": 1000, "completion_tokens": 200, "total_tokens": 1200}
		if body.Stream {
			w.Header().Set("Content-Type", "text/event-stream")
			fl := w.(http.Flusher)
			for i := 0; i < len(reply); i += 80 {
				j := i + 80
				if j > len(reply) { j = len(reply) }
				ch := map[string]any{"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "mock-model",
					"choices": []any{map[string]any{"index": 0, "delta": map[string]any{"role": "assistant", "content": reply[i:j]}, "finish_reason": nil}}}
				cb, _ := json.Marshal(ch)
				fmt.Fprintf(w, "data: %s\n\n", cb)
			}
			end := map[string]any{"id": "x", "object": "chat.completion.chunk", "created": 0, "model": "mock-model",
				"choices": []any{map[string]any{"index": 0, "delta": map[string]any{}, "finish_reason": "stop"}}, "usage": usage}
			eb, _ := json.Marshal(end)
			fmt.Fprintf(w, "data: %s\n\ndata: [DONE]\n\n", eb)
			fl.Flush()
			return
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]any{"id": "x", "object": "chat.completion", "created": 0, "model": "mock-model",
			"choices": []any{map[string]any{"index": 0, "message": map[string]any{"role": "assistant", "content": reply}, "finish_reason": "stop"}}, "usage": usage})
	})
	srv := &http.Server{Addr: ":" + port}
	srv.ListenAndServe()
}
