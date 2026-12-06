// floor: throwaway measurement prototype of the event-driven loop described in docs/loop-ideal.md.
// NOT a product: one OpenAI-compatible provider, streaming, SQLite history and event log, one goroutine
// and inbox per conversation, tenant as an explicit immutable value. Exists only to measure the CPU and
// memory floor of a turn against the same mock and load as Hermes.
// usage: floor PORT NPROFILES MOCK_URL DBPATH TOOLS_BYTES
package main

import (
	"bufio"
	"bytes"
	"context"
	"database/sql"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"time"

	_ "modernc.org/sqlite"
)

type Tenant struct { // immutable once built
	ID     string
	Key    string
	Prefix []byte // serialized system message + "," : stable per conversation
}

type Msg struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

type turnReq struct {
	text  string
	reply chan string
}

type Conversation struct {
	tenant *Tenant
	id     string
	inbox  chan turnReq
	hist   []Msg
	loaded bool
}

var (
	db        *sql.DB
	mockURL   string
	toolsJSON []byte
	client    = &http.Client{Transport: &http.Transport{MaxIdleConnsPerHost: 4096, ForceAttemptHTTP2: true}}
	tenants   sync.Map // id -> *Tenant
	convs     sync.Map // tenant/session -> *Conversation
)

func tenant(id string) (*Tenant, error) {
	if t, ok := tenants.Load(id); ok {
		return t.(*Tenant), nil
	}
	var key, soul string
	if err := db.QueryRow(`SELECT key, soul FROM tenants WHERE id=?`, id).Scan(&key, &soul); err != nil {
		return nil, err
	}
	sys, _ := json.Marshal(Msg{"system", "Diretrizes gerais do deploy.\n" + soul})
	t := &Tenant{ID: id, Key: key, Prefix: append(sys, ',')}
	tenants.Store(id, t)
	return t, nil
}

func (c *Conversation) run() {
	for r := range c.inbox {
		r.reply <- c.turn(r.text)
	}
}

// turn: Preparing -> Requesting -> Streaming -> Deciding -> Finalizing (no tool calls from the mock).
func (c *Conversation) turn(text string) string {
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Minute)
	defer cancel()
	if !c.loaded { // Preparing: cold history read
		rows, err := db.Query(`SELECT role, content FROM messages WHERE conv=? ORDER BY seq`, c.id)
		if err == nil {
			for rows.Next() {
				var m Msg
				rows.Scan(&m.Role, &m.Content)
				c.hist = append(c.hist, m)
			}
			rows.Close()
		}
		c.loaded = true
	}
	user := Msg{"user", text}
	// Requesting: prefix bytes reused, only the tail serialized.
	var b bytes.Buffer
	b.WriteString(`{"model":"mock-model","stream":true,"tools":`)
	b.Write(toolsJSON)
	b.WriteString(`,"messages":[`)
	b.Write(c.tenant.Prefix)
	for _, m := range c.hist {
		mb, _ := json.Marshal(m)
		b.Write(mb)
		b.WriteByte(',')
	}
	ub, _ := json.Marshal(user)
	b.Write(ub)
	b.WriteString(`]}`)
	req, _ := http.NewRequestWithContext(ctx, "POST", mockURL, &b)
	req.Header.Set("Content-Type", "application/json")
	resp, err := client.Do(req)
	if err != nil {
		return ""
	}
	defer resp.Body.Close()
	// Streaming: parse every SSE chunk.
	var out strings.Builder
	sc := bufio.NewScanner(resp.Body)
	sc.Buffer(make([]byte, 64*1024), 1<<20)
	var chunk struct {
		Choices []struct {
			Delta struct {
				Content   string          `json:"content"`
				ToolCalls json.RawMessage `json:"tool_calls"`
			} `json:"delta"`
			Finish *string `json:"finish_reason"`
		} `json:"choices"`
		Usage json.RawMessage `json:"usage"`
	}
	for sc.Scan() {
		line := sc.Bytes()
		if !bytes.HasPrefix(line, []byte("data: ")) {
			continue
		}
		data := line[6:]
		if bytes.Equal(data, []byte("[DONE]")) {
			break
		}
		chunk.Choices = chunk.Choices[:0]
		if json.Unmarshal(data, &chunk) == nil && len(chunk.Choices) > 0 {
			out.WriteString(chunk.Choices[0].Delta.Content)
		}
	}
	io.Copy(io.Discard, resp.Body)
	asst := Msg{"assistant", out.String()}
	// Deciding: no tool calls, natural stop. Token estimate kept incrementally.
	_ = (len(user.Content) + len(asst.Content)) / 4
	// Finalizing: persist both rows and one event, in one transaction.
	seq := len(c.hist)
	tx, err := db.Begin()
	if err == nil {
		tx.Exec(`INSERT INTO messages(conv, seq, role, content) VALUES(?,?,?,?),(?,?,?,?)`,
			c.id, seq, user.Role, user.Content, c.id, seq+1, asst.Role, asst.Content)
		tx.Exec(`INSERT INTO events(conv, kind, at) VALUES(?, 'turn_done', ?)`, c.id, time.Now().UnixNano())
		tx.Commit()
	}
	c.hist = append(c.hist, user, asst)
	return asst.Content
}

func handler(w http.ResponseWriter, r *http.Request) {
	// /p/{profile}/v1/chat/completions
	parts := strings.Split(strings.Trim(r.URL.Path, "/"), "/")
	if len(parts) < 2 || parts[0] != "p" {
		http.Error(w, "not found", 404)
		return
	}
	t, err := tenant(parts[1])
	if err != nil {
		http.Error(w, `{"code":"profile_unknown"}`, 404)
		return
	}
	if r.Header.Get("Authorization") != "Bearer "+t.Key {
		http.Error(w, "unauthorized", 401)
		return
	}
	var body struct {
		Messages []Msg `json:"messages"`
	}
	if json.NewDecoder(r.Body).Decode(&body) != nil || len(body.Messages) == 0 {
		http.Error(w, "bad request", 400)
		return
	}
	key := t.ID + "/" + r.Header.Get("X-Hermes-Session-Id")
	cv, ok := convs.Load(key)
	if !ok {
		nc := &Conversation{tenant: t, id: key, inbox: make(chan turnReq, 16)}
		cv, ok = convs.LoadOrStore(key, nc)
		if !ok {
			go nc.run()
		}
	}
	rep := make(chan string, 1)
	cv.(*Conversation).inbox <- turnReq{body.Messages[len(body.Messages)-1].Content, rep}
	text := <-rep
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(map[string]any{"id": "x", "object": "chat.completion", "model": "hermes-agent",
		"choices": []any{map[string]any{"index": 0, "message": Msg{"assistant", text}, "finish_reason": "stop"}}})
}

func main() {
	port := os.Args[1]
	n, _ := strconv.Atoi(os.Args[2])
	mockURL = os.Args[3]
	dbPath := os.Args[4]
	tb, _ := strconv.Atoi(os.Args[5])
	// Synthetic tool schemas of the same size as what Hermes sends (measured at the mock).
	var tools []map[string]any
	for size := 0; size < tb; {
		f := map[string]any{"type": "function", "function": map[string]any{"name": fmt.Sprintf("tool_%d", len(tools)),
			"description": strings.Repeat("Descrição da ferramenta. ", 20),
			"parameters":  map[string]any{"type": "object", "properties": map[string]any{"arg": map[string]any{"type": "string", "description": strings.Repeat("x", 100)}}}}}
		fb, _ := json.Marshal(f)
		size += len(fb) + 1
		tools = append(tools, f)
	}
	toolsJSON, _ = json.Marshal(tools)
	var err error
	db, err = sql.Open("sqlite", dbPath+"?_pragma=journal_mode(WAL)&_pragma=busy_timeout(10000)&_pragma=synchronous(NORMAL)")
	if err != nil {
		panic(err)
	}
	db.SetMaxOpenConns(8)
	db.Exec(`CREATE TABLE IF NOT EXISTS tenants(id TEXT PRIMARY KEY, key TEXT, soul TEXT)`)
	db.Exec(`CREATE TABLE IF NOT EXISTS messages(conv TEXT, seq INT, role TEXT, content TEXT, PRIMARY KEY(conv, seq))`)
	db.Exec(`CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY, conv TEXT, kind TEXT, at INT)`)
	tx, _ := db.Begin()
	for i := 1; i <= n; i++ {
		tx.Exec(`INSERT OR IGNORE INTO tenants VALUES(?,?,?)`, fmt.Sprintf("p%d", i), fmt.Sprintf("key-profile-%03d-xyz", i), fmt.Sprintf("You are agent p%d.", i))
	}
	tx.Commit()
	fmt.Fprintf(os.Stderr, "floor: %d tenants, tools=%d bytes, listening :%s\n", n, len(toolsJSON), port)
	http.HandleFunc("/health", func(w http.ResponseWriter, r *http.Request) { io.WriteString(w, "ok") })
	http.HandleFunc("/", handler)
	http.ListenAndServe(":"+port, nil)
}
