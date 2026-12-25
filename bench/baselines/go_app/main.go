// Go net/http 단일 워커(GOMAXPROCS=1) 비교군 벤치마크 서버.
// pump의 S1-S4 시나리오 및 신뢰 경계(RequestId, SecurityHeaders, Cors, BodyLimit,
// 상수 시간 Bearer 401, 주체별 토큰 버킷 RateLimit, RFC 9457 422)와 동등한 경로를 수행한다.
package main

import (
	"crypto/subtle"
	"encoding/json"
	"errors"
	"io"
	"log"
	"net/http"
	"os"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
	"unicode/utf8"
)

const (
	defaultPort   = "18084"
	benchToken    = "pump-bench-bearer-token-2026"
	allowedOrigin = "https://app.example"
	maxBodyBytes  = 1 << 20
	maxBenchTasks = 1024
	ratePerSec    = 1_000_000.0
	rateBurst     = 1_000_000.0
)

var (
	benchTokenBytes = []byte(benchToken)
	reqSeq          atomic.Uint64
)

type task struct {
	ID       uint64 `json:"id"`
	Title    string `json:"title"`
	Priority int    `json:"priority"`
}

type taskInput struct {
	Title    string `json:"title"`
	Priority *int   `json:"priority"`
}

type validationItem struct {
	Field   string `json:"field"`
	Code    string `json:"code"`
	Message string `json:"message"`
}

type bucketEntry struct {
	tokens float64
	last   time.Time
}

type tokenBucket struct {
	mu      sync.Mutex
	buckets map[string]bucketEntry
}

func newTokenBucket() *tokenBucket {
	return &tokenBucket{buckets: make(map[string]bucketEntry, 8)}
}

func (b *tokenBucket) allow(key string) bool {
	now := time.Now()
	b.mu.Lock()
	defer b.mu.Unlock()
	ent, ok := b.buckets[key]
	if !ok {
		ent = bucketEntry{tokens: rateBurst, last: now}
	}
	elapsed := now.Sub(ent.last).Seconds()
	if elapsed > 0 {
		ent.tokens += elapsed * ratePerSec
		if ent.tokens > rateBurst {
			ent.tokens = rateBurst
		}
	}
	ent.last = now
	if ent.tokens < 1.0 {
		b.buckets[key] = ent
		return false
	}
	ent.tokens -= 1.0
	b.buckets[key] = ent
	return true
}

type taskStore struct {
	mu     sync.Mutex
	tasks  []task
	nextID uint64
}

func newTaskStore() *taskStore {
	tasks := make([]task, 1, maxBenchTasks)
	tasks[0] = task{ID: 1, Title: "alpha", Priority: 2}
	return &taskStore{
		tasks:  tasks,
		nextID: 2,
	}
}

func (s *taskStore) get(id uint64) (task, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for i := range s.tasks {
		if s.tasks[i].ID == id {
			return s.tasks[i], true
		}
	}
	return task{}, false
}

func (s *taskStore) saveBounded(title string, priority int) task {
	s.mu.Lock()
	defer s.mu.Unlock()
	id := s.nextID
	next := id + 1
	if next < 2 {
		next = 2
	}
	s.nextID = next
	offset := uint64(0)
	if id >= 2 {
		offset = (id - 2) % (maxBenchTasks - 1)
	}
	slot := int(1 + offset)
	made := task{ID: id, Title: title, Priority: priority}
	if slot < len(s.tasks) {
		s.tasks[slot] = made
	} else if len(s.tasks) < maxBenchTasks {
		s.tasks = append(s.tasks, made)
	}
	return made
}

func isValidRequestID(s string) bool {
	if len(s) == 0 || len(s) > 128 {
		return false
	}
	for i := 0; i < len(s); i++ {
		c := s[i]
		isAlphaNum := (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9')
		if !isAlphaNum && c != '.' && c != '_' && c != '-' {
			return false
		}
	}
	return true
}

func writeJSON(w http.ResponseWriter, status int, mediaType string, payload any) {
	w.Header().Set("Content-Type", mediaType)
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func writeProblem(w http.ResponseWriter, status int, title, detail string, extraHeaders map[string]string) {
	for k, v := range extraHeaders {
		w.Header().Set(k, v)
	}
	writeJSON(w, status, "application/problem+json", struct {
		Type   string `json:"type"`
		Title  string `json:"title"`
		Status int    `json:"status"`
		Detail string `json:"detail"`
	}{
		Type:   "about:blank",
		Title:  title,
		Status: status,
		Detail: detail,
	})
}

func parseStrictUint64(s string) (uint64, bool) {
	if len(s) == 0 {
		return 0, false
	}
	for i := 0; i < len(s); i++ {
		if s[i] < '0' || s[i] > '9' {
			return 0, false
		}
	}
	v, err := strconv.ParseUint(s, 10, 64)
	if err != nil {
		return 0, false
	}
	return v, true
}

func checkBearer(auth string) bool {
	if len(auth) < 7 || !strings.EqualFold(auth[:7], "bearer ") {
		return false
	}
	cand := []byte(strings.TrimSpace(auth[7:]))
	return subtle.ConstantTimeCompare(cand, benchTokenBytes) == 1
}

func parsePort() string {
	raw := strings.TrimSpace(os.Getenv("PORT"))
	if raw == "" {
		return defaultPort
	}
	p, err := strconv.ParseUint(raw, 10, 16)
	if err != nil || p == 0 {
		return defaultPort
	}
	return strconv.FormatUint(p, 10)
}

func main() {
	store := newTaskStore()
	limiter := newTokenBucket()

	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		writeJSON(w, http.StatusOK, "application/json", map[string]string{"status": "ok"})
	})
	mux.HandleFunc("GET /readyz", func(w http.ResponseWriter, _ *http.Request) {
		w.Header().Set("Cache-Control", "no-store")
		writeJSON(w, http.StatusOK, "application/json", map[string]string{"status": "ready"})
	})
	mux.HandleFunc("GET /v1/tasks/{id}", func(w http.ResponseWriter, r *http.Request) {
		id, ok := parseStrictUint64(r.PathValue("id"))
		if !ok {
			writeProblem(w, http.StatusBadRequest, "Bad Request", "invalid task id", nil)
			return
		}
		item, found := store.get(id)
		if !found {
			writeProblem(w, http.StatusNotFound, "Not Found", "task not found", nil)
			return
		}
		writeJSON(w, http.StatusOK, "application/json", item)
	})
	mux.HandleFunc("POST /v1/tasks", func(w http.ResponseWriter, r *http.Request) {
		r.Body = http.MaxBytesReader(w, r.Body, maxBodyBytes)
		var input taskInput
		dec := json.NewDecoder(r.Body)
		if err := dec.Decode(&input); err != nil {
			var maxErr *http.MaxBytesError
			if errors.As(err, &maxErr) {
				writeProblem(w, http.StatusRequestEntityTooLarge, "Payload Too Large", "request body too large", nil)
				return
			}
			writeProblem(w, http.StatusBadRequest, "Bad Request", "malformed json body", nil)
			return
		}
		// 본문 뒤에 잔여 JSON 토큰이 붙은 입력(과대 본문 포함)도 거부한다.
		if err := dec.Decode(&struct{}{}); err != io.EOF {
			var maxErr *http.MaxBytesError
			if errors.As(err, &maxErr) {
				writeProblem(w, http.StatusRequestEntityTooLarge, "Payload Too Large", "request body too large", nil)
				return
			}
			writeProblem(w, http.StatusBadRequest, "Bad Request", "malformed json body", nil)
			return
		}

		errs := make([]validationItem, 0, 2)
		if strings.TrimSpace(input.Title) == "" {
			errs = append(errs, validationItem{Field: "title", Code: "required", Message: "title must be non-empty"})
		} else if utf8.RuneCountInString(input.Title) > 120 {
			errs = append(errs, validationItem{Field: "title", Code: "max_len", Message: "title must be <= 120 chars"})
		}
		if input.Priority == nil || *input.Priority < 1 || *input.Priority > 5 {
			errs = append(errs, validationItem{Field: "priority", Code: "range", Message: "priority must be in 1..5"})
		}
		if len(errs) > 0 {
			writeJSON(w, http.StatusUnprocessableEntity, "application/problem+json", struct {
				Type      string           `json:"type"`
				Title     string           `json:"title"`
				Status    int              `json:"status"`
				Detail    string           `json:"detail"`
				Errors    []validationItem `json:"errors"`
				Truncated bool             `json:"truncated"`
			}{
				Type:      "https://pump.blood/problems/validation-error",
				Title:     "Validation Failed",
				Status:    http.StatusUnprocessableEntity,
				Detail:    "request validation failed",
				Errors:    errs,
				Truncated: false,
			})
			return
		}
		created := store.saveBounded(input.Title, *input.Priority)
		writeJSON(w, http.StatusCreated, "application/json", created)
	})

	handler := http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		rawID := r.Header.Get("X-Request-Id")
		reqID := rawID
		if !isValidRequestID(rawID) {
			reqID = "go-req-" + strconv.FormatUint(reqSeq.Add(1), 10)
		}
		hdr := w.Header()
		hdr.Set("X-Request-Id", reqID)
		hdr.Set("X-Content-Type-Options", "nosniff")
		hdr.Set("X-Frame-Options", "DENY")
		hdr.Set("Referrer-Policy", "no-referrer")
		hdr.Set("Cross-Origin-Opener-Policy", "same-origin")
		if r.Header.Get("Origin") == allowedOrigin {
			hdr.Set("Access-Control-Allow-Origin", allowedOrigin)
			hdr.Set("Vary", "Origin")
		}

		// GET/HEAD 헬스 프로브만 인증과 레이트리밋을 우회해 pump 401 -> 404/405 순서를 맞춘다.
		isHealth := (r.Method == http.MethodGet || r.Method == http.MethodHead) && (r.URL.Path == "/healthz" || r.URL.Path == "/readyz")
		if !isHealth {
			if !checkBearer(r.Header.Get("Authorization")) {
				writeProblem(w, http.StatusUnauthorized, "Unauthorized", "authentication required", map[string]string{
					"WWW-Authenticate": `Bearer realm="bench"`,
				})
				return
			}
			if !limiter.allow("bench-user") {
				writeProblem(w, http.StatusTooManyRequests, "Too Many Requests", "rate limit exceeded", map[string]string{
					"Retry-After": "1",
				})
				return
			}
		}

		mux.ServeHTTP(w, r)
	})

	srv := &http.Server{
		Addr:              "127.0.0.1:" + parsePort(),
		Handler:           handler,
		ReadHeaderTimeout: 5 * time.Second,
		IdleTimeout:       60 * time.Second,
	}
	if err := srv.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		log.Fatal(err)
	}
}
