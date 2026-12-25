package main

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/hex"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestRunEmitsOnlyTheCompletePlan(t *testing.T) {
	const scenario = `{"schema":"1.0","model":"worker.v1","arrival_jobs_s":60,"backlog_jobs":6000,"drain_seconds":300,"usable_jobs_s_per_worker":10}`
	const answer = `{"schema":"1.0","model":"worker.v1","unit":"worker","total_units":8,"status":"unverified",
"details":{"required_jobs_s":80,"capacity_jobs_s":80,"drain_seconds":300},
"constraints":[],"warnings":[],"trace":[],"cost_usd":null,"evidence":null,"evaluated_on":null}`
	s := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		input, _ := io.ReadAll(r.Body)
		if string(input) != scenario {
			t.Error("unexpected input")
		}
		w.Header().Set("Content-Type", "application/json")
		io.WriteString(w, answer)
	}))
	defer s.Close()
	t.Setenv("CAPACITY_URL", s.URL)
	var key [32]byte
	if _, err := rand.Read(key[:]); err != nil {
		t.Fatal(err)
	}
	t.Setenv("CAPACITY_API_KEY", hex.EncodeToString(key[:]))
	var output bytes.Buffer
	if err := run(context.Background(), strings.NewReader(scenario), &output); err != nil {
		t.Fatal(err)
	}
	if output.String() != answer {
		t.Fatal("response changed")
	}
	output.Reset()
	if err := run(context.Background(), strings.NewReader(scenario+strings.Repeat(" ", 32768)), &output); err == nil || output.Len() != 0 {
		t.Fatal("oversized input")
	}
	t.Setenv("CAPACITY_API_KEY", "")
	if err := run(context.Background(), strings.NewReader(scenario), &output); err == nil || output.Len() != 0 {
		t.Fatal("missing credentials")
	}
}
