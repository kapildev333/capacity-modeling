package client

import (
	"bytes"
	"encoding/json"
	"errors"
	"regexp"
	"time"
	"unicode/utf8"
)

// Plan contains the advisory result. Raw preserves the full response exactly,
// including additive fields unknown to this version.
type Plan struct {
	Schema      string                     `json:"schema"`
	Model       string                     `json:"model"`
	Status      string                     `json:"status"`
	TotalUnits  int64                      `json:"total_units"`
	Unit        string                     `json:"unit"`
	Details     map[string]json.RawMessage `json:"details"`
	Evidence    *string                    `json:"evidence"`
	EvaluatedOn *string                    `json:"evaluated_on"`
	Constraints []Constraint               `json:"constraints"`
	Trace       []string                   `json:"trace"`
	CostUSD     *float64                   `json:"cost_usd"`
	Warnings    []string                   `json:"warnings"`
	Raw         json.RawMessage            `json:"-"`
}

type Constraint struct {
	Name      string   `json:"name"`
	Required  float64  `json:"required"`
	Available *float64 `json:"available"`
	State     string   `json:"state"`
}

var errInvalidPlan = errors.New("invalid v1 planner response")
var fieldName = regexp.MustCompile(`^[a-z][a-z0-9_]*$`)

func (c *Constraint) UnmarshalJSON(raw []byte) error {
	type wire Constraint
	var fields map[string]json.RawMessage
	if json.Unmarshal(raw, (*wire)(c)) != nil || json.Unmarshal(raw, &fields) != nil ||
		fields["available"] == nil || fields["required"] == nil || string(fields["required"]) == "null" ||
		c.Name == "" || c.Required < 0 || (c.Available != nil && *c.Available < 0) ||
		(c.State != "pass" && c.State != "fail" && c.State != "unknown") {
		return errInvalidPlan
	}
	return nil
}

// encoding/json normally accepts duplicate and case-insensitive keys. The v1
// contract uses lowercase ASCII field names, including inside nested objects.
func unambiguous(data []byte) bool {
	if !utf8.Valid(data) || !json.Valid(data) {
		return false
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	var visit func(int) bool
	visit = func(depth int) bool {
		if depth > 32 {
			return false
		}
		token, err := dec.Token()
		if err != nil {
			return false
		}
		switch token {
		case json.Delim('{'):
			seen := map[string]bool{}
			for dec.More() {
				field, _ := dec.Token()
				k, ok := field.(string)
				if !ok || seen[k] || !fieldName.MatchString(k) {
					return false
				}
				seen[k] = true
				if !visit(depth + 1) {
					return false
				}
			}
		case json.Delim('['):
			for dec.More() {
				if !visit(depth + 1) {
					return false
				}
			}
		default:
			return true
		}
		_, err = dec.Token()
		return err == nil
	}
	return visit(0)
}

func (p *Plan) validDetails() bool {
	rates := []string{"required_jobs_s", "capacity_jobs_s", "drain_seconds"}
	if p.Model == "http.v1" {
		for _, k := range []string{"pods_per_zone", "surviving_pods", "peak_only_pods", "reserve_pods"} {
			var n *int64
			if json.Unmarshal(p.Details[k], &n) != nil || n == nil || *n < 0 {
				return false
			}
		}
		rates = []string{"effective_rps", "usable_rps_per_pod", "surviving_capacity_rps", "db_required_qps", "reserve_cost_usd"}
	}
	for _, k := range rates {
		var n *float64
		if json.Unmarshal(p.Details[k], &n) != nil || (n == nil && k != "reserve_cost_usd") || (n != nil && *n < 0) {
			return false
		}
	}
	return true
}

func decodePlan(data []byte, model string) (*Plan, error) {
	var p Plan
	var fields map[string]json.RawMessage
	if !unambiguous(data) || json.Unmarshal(data, &p) != nil || json.Unmarshal(data, &fields) != nil ||
		p.Schema != "1.0" || p.Model != model || (model == "http.v1" && p.Unit != "pod") ||
		(model == "worker.v1" && p.Unit != "worker") || p.TotalUnits < 0 ||
		p.Trace == nil || p.Warnings == nil || p.Constraints == nil || !p.validDetails() {
		return nil, errInvalidPlan
	}
	if len(fields["total_units"]) == 0 || string(fields["total_units"]) == "null" ||
		fields["evidence"] == nil || fields["evaluated_on"] == nil || fields["cost_usd"] == nil ||
		(p.CostUSD != nil && *p.CostUSD < 0) {
		return nil, errInvalidPlan
	}
	if p.EvaluatedOn != nil {
		if _, err := time.Parse("2006-01-02", *p.EvaluatedOn); err != nil {
			return nil, errInvalidPlan
		}
	}
	switch p.Status {
	case "illustrative", "unverified", "infeasible", "feasible":
	default:
		return nil, errInvalidPlan
	}
	for _, items := range [][]string{p.Warnings, p.Trace} {
		for _, text := range items {
			if text == "" {
				return nil, errInvalidPlan
			}
		}
	}
	p.Raw = data
	return &p, nil
}
