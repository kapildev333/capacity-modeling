// Package client calls the private v1 capacity planner using the standard library.
package client

import (
	"bytes"
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"mime"
	"net"
	"net/http"
	"net/url"
	"strings"
	"time"
)

const MaxScenarioBytes = 32 << 10
const maxPlanBytes = 128 << 10

// Client is reusable by concurrent callers. Construct it with New.
type Client struct {
	// fmt can skip Format for unexported fields of an enclosing struct.
	// Keep both strings out of the fields it can print in that case.
	settings func() (endpoint, key string)
	http     *http.Client
}

// Format redacts direct diagnostics for both Client and *Client.
func (Client) Format(state fmt.State, _ rune) {
	io.WriteString(state, "client.Client{redacted}")
}

// HTTPError excludes the response body, credentials and URL.
type HTTPError struct{ StatusCode int }

func (e *HTTPError) Error() string { return fmt.Sprintf("planner returned HTTP %d", e.StatusCode) }

// New accepts an HTTPS origin, or http://127.0.0.1 for local development.
// No proxy, redirect, retry or environment-derived endpoint is used.
func New(origin, key string) (*Client, error) {
	u, err := url.Parse(origin)
	if err != nil || u.Hostname() == "" || u.User != nil ||
		strings.ContainsAny(origin, "?#") || (u.EscapedPath() != "" && u.EscapedPath() != "/") ||
		(u.Scheme != "https" && !(u.Scheme == "http" && u.Hostname() == "127.0.0.1")) {
		return nil, errors.New("use an HTTPS origin or http://127.0.0.1 with an optional port")
	}
	badKey := errors.New("invalid CAPACITY_API_KEY")
	if len(key) < 32 || len(key) > 4096 {
		return nil, badKey
	}
	distinct := make(map[rune]bool)
	for _, c := range key {
		if c < '!' || c > '~' {
			return nil, badKey
		}
		distinct[c] = true
	}
	if len(distinct) < 8 {
		return nil, badKey
	}

	u.Path = "/v1/plans"
	transport := &http.Transport{
		DialContext:            (&net.Dialer{Timeout: 3 * time.Second}).DialContext,
		TLSClientConfig:        &tls.Config{MinVersion: tls.VersionTLS12},
		TLSHandshakeTimeout:    4 * time.Second,
		ResponseHeaderTimeout:  5 * time.Second,
		IdleConnTimeout:        30 * time.Second,
		MaxResponseHeaderBytes: 32 << 10,
		DisableCompression:     true,
	}
	endpoint := u.String()
	return &Client{settings: func() (string, string) { return endpoint, key }, http: &http.Client{
		Transport: transport, Timeout: 10 * time.Second,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}}, nil
}

func (c *Client) CloseIdleConnections() { c.http.CloseIdleConnections() }

// Preserve standard cancellation signals without returning transport details.
func requestError(ctx context.Context, err error) error {
	if ctx.Err() != nil {
		return ctx.Err()
	}
	if errors.Is(err, context.Canceled) {
		return context.Canceled
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return context.DeadlineExceeded
	}
	return errors.New("planner request failed")
}

// Plan submits one complete scenario. A valid infeasible result is a successful call.
func (c *Client) Plan(ctx context.Context, scenario []byte) (*Plan, error) {
	if len(scenario) > MaxScenarioBytes {
		return nil, errors.New("scenario exceeds 32 KiB")
	}
	var input struct{ Schema, Model string }
	if !unambiguous(scenario) || json.Unmarshal(scenario, &input) != nil ||
		input.Schema != "1.0" || (input.Model != "http.v1" && input.Model != "worker.v1") {
		return nil, errors.New("expected one v1 HTTP or worker scenario")
	}
	endpoint, key := c.settings()
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(scenario))
	if err != nil {
		return nil, errors.New("invalid planner request")
	}
	req.Header.Set("Authorization", "Bearer "+key)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json")
	res, err := c.http.Do(req)
	if err != nil {
		return nil, requestError(ctx, err)
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		return nil, &HTTPError{res.StatusCode}
	}
	media, _, err := mime.ParseMediaType(res.Header.Get("Content-Type"))
	if err != nil || media != "application/json" {
		return nil, errInvalidPlan
	}
	data, err := io.ReadAll(io.LimitReader(res.Body, maxPlanBytes+1))
	if err != nil {
		return nil, requestError(ctx, err)
	}
	if len(data) > maxPlanBytes {
		return nil, errInvalidPlan
	}
	return decodePlan(data, input.Model)
}
