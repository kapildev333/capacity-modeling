package client

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"testing/iotest"
	"time"
)

const scenario = `{"schema":"1.0","model":"worker.v1","arrival_jobs_s":60,"backlog_jobs":6000,"drain_seconds":300,"usable_jobs_s_per_worker":10}`
const worker = `{"schema":"1.0","model":"worker.v1","status":"infeasible","total_units":8,"unit":"worker",
"details":{"required_jobs_s":80,"capacity_jobs_s":80,"drain_seconds":300},
"evidence":null,"evaluated_on":null,"cost_usd":null,"constraints":[{"name":"worker_slots","required":8,"available":7,"state":"fail"}],"trace":["8 workers"],"warnings":["Insufficient slots."],"extra_field":123}`
const pod = `{"schema":"1.0","model":"http.v1","status":"illustrative","total_units":24,"unit":"pod",
"details":{"pods_per_zone":8,"surviving_pods":16,"peak_only_pods":15,"reserve_pods":9,"reserve_cost_usd":262.80,"effective_rps":1200,"usable_rps_per_pod":80,"surviving_capacity_rps":1280,"db_required_qps":1200},
"evidence":"lab","evaluated_on":"2026-01-01","cost_usd":700.8,"constraints":[],"trace":[],"warnings":[]}`

var testKey = func() string {
	var data [32]byte
	if _, err := rand.Read(data[:]); err != nil {
		panic(err)
	}
	return hex.EncodeToString(data[:])
}()

func serve(t *testing.T, handler http.HandlerFunc) *Client {
	t.Helper()
	s := httptest.NewServer(handler)
	t.Cleanup(s.Close)
	c, err := New(s.URL+"/", testKey)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(c.CloseIdleConnections)
	return c
}

func TestSuccessfulPlan(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		if string(body) != scenario || r.URL.Path != "/v1/plans" || r.Method != "POST" ||
			r.Header.Get("Authorization") != "Bearer "+testKey || r.Header.Get("Content-Type") != "application/json" {
			t.Error("unexpected request")
		}
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		io.WriteString(w, worker)
	})
	p, err := c.Plan(context.Background(), []byte(scenario))
	if err != nil {
		t.Fatal(err)
	}
	if string(p.Raw) != worker || p.TotalUnits != 8 || p.Status != "infeasible" || p.Constraints[0].State != "fail" {
		t.Fatal("lost plan data")
	}
	if c.http.Transport.(*http.Transport).Proxy != nil || c.http.Timeout <= 0 {
		t.Fatal("transport settings")
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if _, err := c.Plan(ctx, []byte(scenario)); !errors.Is(err, context.Canceled) {
		t.Fatal("expected cancellation")
	}
}

func TestOriginsAndKeys(t *testing.T) {
	for _, u := range []string{"", "http://localhost", "http://127.0.0.1.example.com", "http://example.com", "http://127.0.0.1@elsewhere", "https://name@host", "https://example.com/path", "https://example.com?q", "https://example.com#fragment", "https://", "https://%"} {
		if _, err := New(u, testKey); err == nil {
			t.Errorf("accepted %q", u)
		}
	}
	for _, key := range []string{"", strings.Repeat("x", 40), testKey + "\n"} {
		if _, err := New("https://example.com", key); err == nil {
			t.Error("invalid key")
		}
	}
	if _, err := New("https://example.com:4443", testKey); err != nil {
		t.Fatal(err)
	}
}

func TestNoRedirectAndSanitizedErrors(t *testing.T) {
	target := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { t.Error("redirect followed") }))
	defer target.Close()
	for _, code := range []int{302, 307, 400, 401, 413, 415, 422, 500} {
		t.Run(fmt.Sprint(code), func(t *testing.T) {
			c := serve(t, func(w http.ResponseWriter, r *http.Request) {
				w.Header().Set("Location", target.URL)
				w.WriteHeader(code)
				io.WriteString(w, testKey)
			})
			_, err := c.Plan(context.Background(), []byte(scenario))
			var status *HTTPError
			if !errors.As(err, &status) || status.StatusCode != code || strings.Contains(err.Error(), testKey) {
				t.Fatal("unsafe HTTP error")
			}
		})
	}
}

func TestStrictContract(t *testing.T) {
	p, err := decodePlan([]byte(pod), "http.v1")
	if err != nil || p.TotalUnits != 24 || *p.CostUSD != 700.8 {
		t.Fatal("lost pod details")
	}
	for _, bad := range []string{
		pod, worker + worker, "null", strings.Replace(worker, `"schema"`, `"schema":"1.0","schema"`, 1),
		strings.Replace(worker, `"status"`, `"Status":"feasible","status"`, 1),
		strings.Replace(worker, `"infeasible"`, `"missing"`, 1),
		strings.Replace(worker, `"total_units":8`, `"total_units":-1`, 1),
		strings.Replace(worker, `"total_units":8`, `"total_units":null`, 1),
		strings.Replace(worker, `"total_units":8,`, "", 1),
		strings.Replace(worker, `"unit":"worker"`, `"unit":"pod"`, 1),
		strings.Replace(worker, `"available":7,`, "", 1),
		strings.Replace(worker, `"required_jobs_s":80,`, "", 1),
		strings.Replace(worker, `"evidence":null,`, "", 1),
		strings.Replace(worker, `"1.0"`, `"1.1"`, 1),
		strings.Replace(worker, `"warnings":["Insufficient slots."]`, `"warnings":[null]`, 1),
	} {
		if _, err := decodePlan([]byte(bad), "worker.v1"); err == nil {
			t.Error("invalid result accepted")
		}
	}
}

func TestBoundaries(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		io.WriteString(w, worker+strings.Repeat(" ", maxPlanBytes))
	})
	for _, s := range []string{scenario + strings.Repeat(" ", MaxScenarioBytes), "{}", "null", scenario} {
		if _, err := c.Plan(context.Background(), []byte(s)); err == nil {
			t.Error("missing error")
		}
	}
	plain := serve(t, func(w http.ResponseWriter, r *http.Request) { io.WriteString(w, worker) })
	if _, err := plain.Plan(context.Background(), []byte(scenario)); err == nil {
		t.Fatal("non-JSON media type")
	}
}

func TestClientFormattingRedactsBothValueAndPointer(t *testing.T) {
	c, err := New("https://example.com", testKey)
	if err != nil {
		t.Fatal(err)
	}
	for _, v := range []any{c, *c} {
		var out strings.Builder
		fmt.Fprint(&out, v)
		for _, text := range []string{out.String(), fmt.Sprint(v), fmt.Sprintf("%v", v), fmt.Sprintf("%+v", v), fmt.Sprintf("%#v", v)} {
			if text != "client.Client{redacted}" {
				t.Fatal("unexpected client diagnostic")
			}
		}
	}
}

func TestNestedClientDiagnostics(t *testing.T) {
	c, err := New("https://example.com", testKey)
	if err != nil {
		t.Fatal(err)
	}
	// Unexported fields and invalid formatting verbs can bypass Format.
	value := struct{ planner Client }{*c}
	pointer := struct{ planner *Client }{c}
	for _, v := range []any{value, pointer, *c, c} {
		for _, format := range []string{"%v", "%+v", "%#v", "%s", "%q", "%p"} {
			out := fmt.Sprintf(format, v)
			if strings.Contains(out, testKey) || strings.Contains(out, "example.com") {
				t.Errorf("client settings visible in %T with verb %s", v, format)
			}
		}
	}
}

type testTransport func(*http.Request) (*http.Response, error)

func (f testTransport) RoundTrip(req *http.Request) (*http.Response, error) { return f(req) }

func TestBodyReadContextErrors(t *testing.T) {
	for _, signal := range []error{context.Canceled, context.DeadlineExceeded} {
		c, err := New("https://example.com", testKey)
		if err != nil {
			t.Fatal(err)
		}
		c.http.Transport = testTransport(func(*http.Request) (*http.Response, error) {
			// Deliver a partial JSON document before the stream fails.
			failure := iotest.ErrReader(fmt.Errorf("%s: %w", testKey, signal))
			return &http.Response{
				StatusCode: 200,
				Header:     http.Header{"Content-Type": {"application/json"}},
				Body:       io.NopCloser(io.MultiReader(strings.NewReader("{"), failure)),
			}, nil
		})
		_, err = c.Plan(context.Background(), []byte(scenario))
		if !errors.Is(err, signal) || strings.Contains(err.Error(), testKey) {
			t.Fatal("lost context error or leaked transport details")
		}
	}
}

func TestHTTPTimeoutDuringBodyRead(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		io.WriteString(w, "{")
		w.(http.Flusher).Flush()
		<-r.Context().Done()
	})
	c.http.Timeout = 250 * time.Millisecond
	_, err := c.Plan(context.Background(), []byte(scenario))
	if !errors.Is(err, context.DeadlineExceeded) {
		t.Fatal("body timeout should preserve DeadlineExceeded")
	}
}
