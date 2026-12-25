# Why a fourth replica helped only after a database change

**Result.** At 60 requests/s, adding a fourth application slot left the service overloaded with a single database slot. Doubling database slots instead, with three application slots, turned both failures into passes. At 90/s those same three application slots became insufficient. The highest queue wait did not reliably identify which intervention would help.

[Explore the results offline](../labs/research.html) · [Factorial data](../labs/factorial.csv) · [Control data](../labs/control.csv) · [Source notes](research.md)

## 1. Predict before running

The existing [18-point sweep](../labs/curve.csv) sampled loads at 15, 35 and 60 requests/s. It showed a plateau in the **highest passing step** for two and three replicas. That observation is too coarse to estimate a scalability curve. A three-parameter fit to three levels would use all residual degrees of freedom. Even a good fit would not identify the limiting resource. See [Gunther, equation 5](https://arxiv.org/pdf/0808.1431).

After checking the literature, I asked Claude Fable 5.2 to challenge that fit and propose a competing experiment. It proposed varying both application and database capacity. We used the following service-demand argument to record the eight predictions in [factorial.py](../labs/factorial.py) before the sweep.

- An application slot is held for at least 20 ms of simulated work and 20 ms of database service per successful request. With R slots the ideal sustainable ceiling is 25R successful requests/s.
- A database slot can serve at most 50 successful requests/s in sustained operation. With D slots, the tighter resource bound is **min(25R, 50D)**.
- That bound rules out sustained success above it. Below it, success is a hypothesis. Scheduling overhead, queues and deadlines still matter. A single-process semaphore is a logical replica, not a Kubernetes pod.

## 2. Change one resource at a time within each comparison

The design crosses 2 replica counts × 2 database slot counts × 2 rates. Two blocks each contain every combination once, shuffled with seed 1729. Every row starts a fresh loopback service and k6 process. The [open generator](https://www.usenix.org/legacy/event/nsdi06/tech/full_papers/schroeder/schroeder_html/) offers a constant rate for four seconds with no warm-up. A 300 ms timeout covers the full service path. Pass requires client p95 ≤ 200 ms and errors below 0.5%. Dropped iterations, mismatches between sends and completions or more than one boundary iteration of schedule error invalidate a run.

The table shows the two observed client p95s, rounded to 0.1 ms. All 16 runs had zero dropped iterations and matched Fable’s recorded pass/fail predictions. Each p95 includes failed requests. Status also checks errors.

| Offered/s | Replicas | DB slots | Ideal ceiling/s | Prediction | Observed p95s in ms | Outcome |
| ---: | ---: | ---: | ---: | --- | --- | --- |
| 60 | 3 | 1 | 50 | Fail | 303.0 / 302.8 | 2 failures |
| 60 | 4 | 1 | 50 | Fail | 302.9 / 303.1 | 2 failures |
| 60 | 3 | 2 | 75 | Pass | 43.5 / 43.2 | 2 passes |
| 60 | 4 | 2 | 100 | Pass | 43.4 / 43.4 | 2 passes |
| 90 | 3 | 1 | 50 | Fail | 302.7 / 302.4 | 2 failures |
| 90 | 4 | 1 | 50 | Fail | 302.5 / 302.4 | 2 failures |
| 90 | 3 | 2 | 75 | Fail | 302.6 / 302.3 | 2 failures |
| 90 | 4 | 2 | 100 | Pass | 43.9 / 45.2 | 2 passes |

At 90/s, compare successful completions per observed second, or **goodput**. With one DB slot, adding a fourth replica moved average goodput from 6.05 to about 6.06. With two DB slots, it rose from 19.77 to 89.39. The difference between those improvements is about 69.6/s. That interaction belongs to this short, timeout-limited experiment. It is not an estimate of steady-state capacity or a confidence interval.

## 3. Challenge the explanation with Fable

Fable initially proposed rejecting the database explanation if waiting accumulated mostly at the application gate. In the three-replica, one-slot runs at 60/s, admission wait averaged about 218 ms while database acquisition took about 15 ms. Yet a database intervention reversed the result. Why?

A request waiting for a database slot retains one application slot. With three application slots and one database slot, only two other admitted requests can line up behind the database user. Further arrivals wait outside the application. The location of visible delay can differ from the resource limiting completions. This is the distinction between [resource saturation](https://www.brendangregg.com/usemethod.html) and [latency attribution along the request path](https://www.usenix.org/conference/atc22/presentation/zhang-zhizhou).

I sent the complete results and that objection back to Fable. It withdrew the queue-location test and proposed a **negative control**. If three replicas are already limiting at 90/s with two DB slots, a third DB slot should fail to rescue the service. Fable also estimated about 19–20 successful completions/s and 40% DB occupancy. We ran that configuration twice after the main experiment.

| Control at 90/s | Trial 1 | Trial 2 |
| --- | ---: | ---: |
| Successful completions/s | 21.24 | 20.48 |
| DB occupancy | 39.79% | 39.52% |
| Client p95 | 302.2 ms | 302.4 ms |
| Errors | 74.72% | 75.62% |
| Result | Fail | Fail |

The qualitative prediction held. Both goodput measurements were slightly above the proposed range. Greater database capacity reduced utilization without restoring the latency objective. This supports the replica-limit interpretation for this configuration. Other effects, including timeout cancellation and event-loop scheduling, still influence the magnitude.

## 4. Reproduce or falsify it

Use the [learning environment](learning.md) with k6 on PATH. The recorded run used k6 v2.4.0. Save new files to preserve the observations shipped here.

```sh
python -m labs.factorial > /tmp/capacity-factorial.csv
python -m labs.factorial --control > /tmp/capacity-control.csv
```

The script exits nonzero for invalid runs or harness errors. A failed service objective is a valid observation. `app_wait_ms` and `db_wait_ms` are arithmetic means across attempts reaching each gate. A cancelled wait contributes time until cancellation. The counters show each denominator. A zero with zero attempts means no observation. The client percentile and stage means measure different things. Never subtract them to estimate residual latency.

**Next experiment.** Repeat over longer windows with randomized service-time variation at the same mean. Record queue growth, cancellation and latency by request class. Freeze a predicted direction first. Keep a fresh load level hidden from calibration. These four-second trials share a host and known delay mechanism. They cannot satisfy the [production evidence requirements](evidence.md).
