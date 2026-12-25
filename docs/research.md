# Capacity research field guide

**When adding replicas fails, which resource should we change next?** Start with the worked [experiment](study.md), use the [interactive lab](../labs/research.html) offline, then ask a model to defend its answer with the [AI research exercise](ai-research.md).

This is a selected collection of **ten papers and six books**. The links lead to publishers, author sites, proceedings or legitimate open copies. Each entry tells you which part was consulted. The notes are original summaries and exercises. An abstract supports a description of the authors’ proposal, while reproducing its empirical results requires the methods and data. A contents page is a reading pointer only. Check editions before citing page numbers.

| Question | Read first | What to produce |
| --- | --- | --- |
| Why can the same average load feel slower? | P01, B01, B02 | A mean-delay calculation with its stability boundary |
| Why did adding a replica fail? | P02, P03, B03, B04 | A controlled intervention and a counterexample |
| What happens to latency across services? | P04, P05, B05 | A dependency trace and a retry budget |
| Can yesterday's evidence support tomorrow's peak? | B06, P06, P07, P08 | A time-split backtest and a list of conditions outside scope |
| How can we use AI without losing the evidence? | P09, P10 | Claim-level citations, counterarguments and explicit unknowns |

## I. Queues, delays and variability

### P01 · Little’s law
[John D. C. Little, A Proof for the Queuing Formula L = λW (1961)](https://bpb-us-e1.wpmucdn.com/sites.mit.edu/dist/9/2055/files/2020/05/ContentServer.pdf) · Operations Research, 9(3), 383–387. Original article, theorem and assumptions.

For a stable observation boundary, average occupancy equals long-run throughput times mean residence time. The original proof specifies stationarity, finite means and ergodicity conditions. A percentile cannot replace the mean. At 200 completions/s and 0.15 s average response, expect 30 requests in flight. To estimate queue length only, substitute mean time waiting before service and count just waiting work. A short window with a growing backlog needs explicit accounting for arrivals, completions and work left over.

### B01 · Why the second moment matters
[Richard Larson and Amedeo Odoni, Urban Operations Research (1981)](https://web.mit.edu/urban_or_book/www/book/chapter4/4.7.html) · MIT online book, §4.7, equations 4.78–4.82 and discussion. [Edition information](https://web.mit.edu/urban_or_book/www/book/index.html).

For a stable, first-come-first-served M/G/1 queue with Poisson arrivals, independent identically distributed service times, finite second moment and unlimited waiting space, the Pollaczek–Khinchine mean wait is **λ E[S²] / (2(1−ρ))**, where ρ = λ E[S]. With mean service 100 ms and 8 arrivals/s, constant service gives 200 ms of mean waiting. Exponential service with that same mean doubles it to 400 ms. Add 100 ms for total mean response. This formula does not establish p95 or describe the lab’s constant-rate arrivals, cancellations and multiple slots.

### B02 · From one server to a fleet
[Mor Harchol-Balter, Performance Modeling and Design of Computer Systems (2013)](https://www.cs.cmu.edu/~harchol/PerformanceModeling/book.html) · Cambridge. Author’s contents and course guide, especially chapters 14, 15, 23 and 24. Reading pointer, no full-text claim.

Read the shared-queue M/M/k model before the chapter on provisioning. Then compare a common queue with individually assigned queues. **Exercise:** four jobs arrive together at two idle workers. The first job takes 100 ms and three take 10 ms each. Assign jobs alternately to separate queues, then replay a shared queue. The third job starts at 100 ms under alternating assignment and at 10 ms under a shared queue. Identical worker count and total work can hide a different wait distribution.

## II. Experimental design and scaling

### P02 · Choose the right load generator
[Bianca Schroeder, Adam Wierman and Mor Harchol-Balter, Open Versus Closed: A Cautionary Tale (2006)](https://www.usenix.org/legacy/event/nsdi06/tech/full_papers/schroeder/schroeder_html/) · NSDI. Full paper, introduction and experimental principles.

In a closed workload, completion and think time govern the next request. An open workload schedules arrivals independently of prior completions. Slower responses can therefore reduce offered traffic in a closed test. Choose the generator that models the user population. The local k6 lab uses open arrivals, but its virtual-user supply can still run out. Record actual sends and reject drops. Neither test style automatically models a real deployment.

### P03 · When a scaling curve bends
[Neil Gunther, A General Theory of Computational Scalability Based on Rational Functions](https://arxiv.org/pdf/0808.1431) · arXiv:0808.1431, preprint. Full text, §2.3, equation 5.

Relative throughput C(n) = n / [1 + σ(n−1) + κn(n−1)] allows linear scaling, a plateau from contention and declining throughput from a growing coordination cost. For σ = 0.05 and κ = 0.001, ten units give about 6.49 times baseline. The parameters do not identify the physical resource that causes the bend. Fitting a free baseline and two shape parameters to three measured levels leaves no residual degrees of freedom. Our pass/fail sweep does not even measure exact ceilings. Collect more levels and hold back points before using such a fit.

### B03 · Design a discriminating experiment
[Raj Jain, The Art of Computer Systems Performance Analysis (1991)](https://www.cse.wustl.edu/~jain/iucee/index.html) · Wiley. Author’s course outline and companion materials on experimental design and comparing systems. Reading pointer.

Vary two resources together to find an interaction. Hold request cost fixed, change replicas and database slots, repeat each combination in shuffled order and compare the effect of a replica **within** each database setting. If that effect changes with the number of database slots, one average improvement figure hides the decision. Two short repeats reveal gross differences. They provide little evidence about variation over days.

### B04 · Measure the resource, its queue and its errors
[Brendan Gregg, Systems Performance: Enterprise and the Cloud, 2nd ed. (2020)](https://www.brendangregg.com/systems-performance-2nd-edition-book.html) · Author’s overview, chapters 2 and 12, and [USE method article](https://www.brendangregg.com/usemethod.html).

For each resource, distinguish utilization, saturation and errors. In the lab, record occupied time, wait to obtain the resource and request failures. A long queue in front of application workers can reflect a slower resource farther downstream because each waiting worker retains its slot. Change the suspected resource alone while holding the rest fixed. Per-request tracing would reveal more than separate averages.

## III. Dependencies and failures

### P04 · Tail latency under fan-out
[Jeffrey Dean and Luiz André Barroso, The Tail at Scale (2013)](https://research.google/pubs/the-tail-at-scale/) · Communications of the ACM, 56, 74–80. Author-hosted abstract on latency variability at scale.

If a request waits for every branch, a single slow branch can delay it. **Our probability exercise:** with independent equal branch miss probabilities p, the chance of at least one miss among n branches is 1−(1−p)ⁿ. At 1% and 100 branches it is about 63.4%. Without independence and with equal marginals the possible range is p through min(1, np). Perfectly synchronized misses give 1%. Neither case gives the parent’s p99 in milliseconds. Quorums, shared deadlines and serial work change the question.

### P05 · Read traces along the critical path
[Zhizhou Zhang et al., CRISP: Critical Path Analysis of Large-Scale Microservice Architectures (2022)](https://www.usenix.org/conference/atc22/presentation/zhang-zhizhou) · USENIX ATC. Proceedings abstract and publication record.

CRISP analyzes critical paths across RPC traces to find optimization opportunities. For parallel branches of 80 ms and 50 ms followed by a 20 ms join, a simple all-branches request takes 100 ms. Saving 30 ms on the 50 ms branch alone leaves that total unchanged. Measure overlapping spans for the same request. Adding service percentiles across unrelated requests cannot recreate a trace.

### B05 · Retry amplification
[Google, Site Reliability Engineering (2016)](https://sre.google/sre-book/addressing-cascading-failures/) · Chapter 22, full online chapter, queue management, retries and deadlines.

When multiple layers retry independently, downstream attempt counts can multiply. With one retry at each of three layers the worst case is eight attempts per original request if every layer exhausts its allowance. This is an upper bound for that retry policy, not an expected multiplier. Check attempts per original request, timeouts and retry budgets. Apply the measured amplification once in the HTTP planner. Count attempts that expire after consuming resources.

## IV. Forecasts and adaptive control

### B06 · Evaluate predictions in time order
[Rob J. Hyndman and George Athanasopoulos, Forecasting: Principles and Practice, 3rd ed.](https://otexts.com/fpp3/toolbox.html) · Open online chapter 5, especially §§5.5 and 5.10.

Move the forecast origin forward in time. At each step, train on observations already available, predict the next period and save the error before refitting. Random train/test splits can leak future information. Compare the project’s four-week trend rule with a last-week baseline. Report the largest underprediction alongside average absolute error. An observed maximum error does not guarantee a future bound. A special launch or deployment shift needs a separate scenario.

### P06 · Diagnose contention before recommending action
[Haoran Qiu et al., FIRM (2020)](https://www.usenix.org/conference/osdi20/presentation/qiu) · OSDI. Proceedings abstract, reported microservice benchmark evaluation.

FIRM uses telemetry and learning to locate resource contention and guide allocation. A useful offline adaptation is to rank suspect resources, state a measurable prediction for each and test one intervention. The local experiment provides a controlled example. The paper’s benchmark improvements are specific to its setting. The project does not run FIRM or infer that the same improvement transfers.

### P07 · What a learned controller must survive
[Haoran Qiu et al., AWARE (2023)](https://www.usenix.org/conference/atc23/presentation/qiu-haoran) · USENIX ATC. Proceedings abstract, deployment challenges for reinforcement learning.

The authors investigate the gap between learned autoscaling policies and production operation. Start with a replay where an agent proposes a replica count but cannot change the service. Score missed objectives, resource cost and churn against the current policy. A policy evaluated only on yesterday’s regime has uncertain behavior after a shift. Counterfactual results need a simulator or controlled replay, since logs show only the action actually taken.

### P08 · Test an operating range
[Divyanshu Saxena et al., Towards Performance Robustness for Microservices (2026)](https://www.usenix.org/conference/nsdi26/presentation/saxena) · NSDI. Proceedings abstract, performance robustness certificates and Galileo.

The authors propose request-type-specific statistical tail bounds under perturbations and use them to guide controller decisions. For a smaller first step, vary routing skew, retry traffic and shared contention while keeping the build and request class fixed. Record the range that was actually tested. The planner’s operator-supplied evidence is not a statistical certificate. An observed passing point cannot cover an untested combination.

## V. AI-assisted evidence review

### P09 · Classify individual scientific claims
[David Wadden et al., Fact or Fiction: Verifying Scientific Claims (2020)](https://aclanthology.org/2020.emnlp-main.609/) · EMNLP. ACL abstract on the SciFact task.

The task ties scientific claims to supporting or refuting abstracts and the rationale for the decision. Apply that structure to one proposition at a time. A related title is insufficient. When the evidence speaks only to a synthetic service, an assertion about a production fleet remains unknown. Our small engineering exercise borrows this structure and does not reproduce the SciFact benchmark.

### P10 · Check whether citations do their job
[Tianyu Gao et al., Enabling Large Language Models to Generate Text with Citations (2023)](https://arxiv.org/abs/2305.14627) · ALCE paper, abstract and evaluation summary.

Check whether each cited passage actually supports the sentence and whether every factual claim needing evidence has it. A fluent answer can be incomplete on either dimension. The exercise checks labels and approved evidence IDs for a fixed set of claims. A human still inspects whether the explanation follows from the passage, the source is appropriate and every number is defensible. A high score is a regression check for this packet only.
