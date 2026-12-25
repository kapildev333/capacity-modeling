export type Model = "http.v1" | "worker.v1";
export interface Measurement {
  model: Model;
  profile: string;
  measured_on: string;
  expires_on: string;
  max_rate_per_unit: number;
  max_total_units: number;
  zones_tested?: number | null;
  zones_lost_tested?: number;
}
interface Inputs {
  schema: "1.0";
  evidence?: string | null;
  profile?: string | null;
  measurement?: Measurement | null;
  unit_hour_usd?: number | null;
  hours?: number;
}
export interface HttpScenario extends Inputs {
  model: "http.v1";
  peak_rps: number;
  tested_rps_per_pod: number;
  usable_fraction: number;
  zones: number;
  zones_lost: number;
  retry_multiplier?: number;
  skew_multiplier?: number;
  db_budget_qps?: number | null;
  queries_per_request?: number;
  pod_slots_per_zone?: number | null;
  db_pool_per_pod?: number | null;
  db_connection_budget?: number | null;
}
export interface WorkerScenario extends Inputs {
  model: "worker.v1";
  arrival_jobs_s: number;
  backlog_jobs: number;
  drain_seconds: number;
  usable_jobs_s_per_worker: number;
  worker_slots?: number | null;
}
export type Scenario = HttpScenario | WorkerScenario;
export interface Constraint {
  name: string;
  required: number;
  available: number | null;
  state: "pass" | "fail" | "unknown";
}
interface Result {
  schema: "1.0";
  status: "illustrative" | "unverified" | "infeasible" | "feasible";
  total_units: number;
  warnings: string[];
  trace: string[];
  constraints: Constraint[];
  evidence: string | null;
  evaluated_on: string | null;
  cost_usd: number | null;
}
export interface HttpPlan extends Result {
  model: "http.v1";
  unit: "pod";
  details: {
    effective_rps: number;
    usable_rps_per_pod: number;
    pods_per_zone: number;
    surviving_pods: number;
    surviving_capacity_rps: number;
    db_required_qps: number;
    peak_only_pods: number;
    reserve_pods: number;
    reserve_cost_usd: number | null;
  };
}
export interface WorkerPlan extends Result {
  model: "worker.v1";
  unit: "worker";
  details: { required_jobs_s: number; capacity_jobs_s: number; drain_seconds: number };
}
export type Plan = HttpPlan | WorkerPlan;
export interface PlanOptions {
  url?: string;
  apiKey?: string;
  timeoutMs?: number;
  signal?: AbortSignal;
}
export class CapacityError extends Error {
  readonly code: "config" | "input" | "network" | "timeout" | "aborted" | "http" | "response";
  readonly status?: number;
  constructor(code: CapacityError["code"], message: string, status?: number);
}
export function plan(scenario: HttpScenario, options?: PlanOptions): Promise<HttpPlan>;
export function plan(scenario: WorkerScenario, options?: PlanOptions): Promise<WorkerPlan>;
export function plan(scenario: Scenario | string, options?: PlanOptions): Promise<Plan>;
