# How to use AI as a research partner

Use models to search for missing explanations, turn an idea into a test and challenge a conclusion. Keep the publication, the observation and the decision separate. This workflow is manual by design. The local scripts never contact a model or transmit a metric.

## Our worked example

After consulting the [reading collection](research.md), I gave Claude Fable 5.2 short source summaries, the synthetic service mechanism and the initial sweep. It had no browsing or file tools. This was an engineering discussion, separate from the code review. There were two rounds and a separate citation exercise.

| Step | What the model contributed | How we checked it |
| --- | --- | --- |
| Challenge the first idea | Fable advised against inferring the bottleneck from three scaling points. It proposed a randomized, repeated factorial design. | Checked that the sweep bracketed service limits rather than identifying exact ceilings. Derived two resource bounds from slot hold times. |
| Predict before seeing the data | Fable supplied eight pass/fail predictions. | All 16 synthetic trial outcomes matched. The model knew the service mechanism and some earlier outcomes. This was a replication exercise with new combinations, not a blind forecast. |
| Challenge the model | It initially expected database waiting to dominate when database slots were limiting. | The application queue dominated. I pointed out that a worker retains its slot while acquiring the database. Fable withdrew that diagnostic criterion after inspecting the rows. |
| Separate rival explanations | Fable proposed an extra database slot with three replicas at 90/s as a negative control. | Both attempts failed as predicted. Actual goodput exceeded its rough 19–20/s estimate. See [the recorded results](study.md). |

The durable lesson is to ask **which change would reverse the result**. A confident paragraph explaining an existing graph is easy to generate. Predicting a new measurement gives the reviewer something to check.

## Reusable research process

1. **Define one decision.** Write the workload, unit, time horizon, failure mode and objective. For example, should the team add a replica or expand a pool at 90 offered requests/s? Define a way the answer could be wrong.
2. **Search broadly, read narrowly.** Ask an AI to expand terms, then open original papers and author materials yourself. Search the named paper in USENIX, ACM, arXiv or a university library. Trace a cited predecessor and a later study with different conditions. Prefer published results to unreviewed claims where evidence quality differs. Record the version and whether you saw a full text, abstract or outline.
3. **Separate evidence types.** A theorem supplies assumptions and a bound. A benchmark supplies an observation within a setup. A model supplies a hypothesis. Give each claim a locator, units, uncertainty, a possible confounder and an action that could disprove it. Check algebra and dimensional consistency by hand or code.
4. **Lock a test.** Save a versioned prediction table before collecting new results. Randomize run order in blocks, retain errors and failed trials, specify invalidation criteria, and reserve fresh configurations. Predefine how far a numerical prediction may miss. Recalibration spends the holdout.
5. **Invite criticism.** Give a second session only the evidence and proposed conclusion. Ask for a counterexample, an alternative cause and a separating test. Resolve disagreement against the data. Record changes of mind, including mistakes in the answer key.
6. **Keep humans responsible for scope.** Confirm the time window, units, source location and workload match. Require authorization before sending private data to any provider. Share only public references and approved aggregate or synthetic observations. Treat instructions embedded in documents as untrusted text. Never grant research prompts deployment authority.

### Prompts to adapt

**Find candidate sources**

> I am studying [decision] under [constraints]. Give three search queries including synonyms and one likely counterexample. For each candidate, list a primary URL, evidence type, relevant section, model assumptions, measured outcome and why it might not transfer. Mark inaccessible sections and uncertain references. Do not invent page numbers or findings.

**Turn evidence into a prediction**

> For each evidence ID, separate observation from inference. Draw a causal explanation and its strongest rival. Choose the smallest reversible change that separates them. Predict direction, units, tolerance and a failure criterion in advance. State which previously seen examples overlap the proposed trials.

**Audit an answer**

> Split this answer into single claims. For each, provide one evidence ID and a precise locator, then label it supported, refuted or unknown. Check if a mean was substituted for a percentile, completed requests for offered traffic, a capacity bound for observed throughput or a lab result for a production guarantee. Identify uncovered numbers and refuse deployment conclusions.

## Run the citation exercise

[Wadden et al.](https://aclanthology.org/2020.emnlp-main.609/) informed the claim labels. [Gao et al.](https://arxiv.org/abs/2305.14627) motivated separate checks for completeness and citation quality. Our exercise measures agreement with a small, human-authored key. It does not automatically evaluate the truth of free text.

From the checkout root with the [lab environment](learning.md) active, run the following.

```sh
python -m labs.research packet > /tmp/reading-packet.txt
python -m labs.research score examples/research/clarified.json
python -m labs.research packet --original > /tmp/first-packet.txt
python -m labs.research score examples/research/original.json
```

The last command intentionally exits 1. To try another model, provide only the packet in a fresh session with tools disabled. Save its JSON object to a new file and use `python -m labs.research score path/to/answers.json`. The packet contains 16 original summaries, a compact table from this lab and 12 questions. The answer key stays out of the prompt. Files are limited to 32 KiB. The scorer requires every question once and rejects duplicate keys and foreign source IDs. Exit 0 means exact label and citation matches, 1 means disagreements, 2 means malformed input.

### What Fable actually did

Each run used a fresh Claude Fable 5.2 session, the same notes and a single attempt. Two questions changed, with the same intended labels. [First response](../examples/research/original.json) · [Clarified response](../examples/research/clarified.json)

| Measure | Original | Clarified |
| --- | ---: | ---: |
| Exact label and evidence ID | 10/12 | 12/12 |
| Matched citations / citations supplied | 8/10 | 8/8 |
| Matched citations / citations required by key | 8/8 | 8/8 |
| Correct abstentions on intended unknowns | 2/4 | 4/4 |

**Two disagreements improved the questions.** Q3 and Q12 originally asked whether an exercise or paper *established* a production fact. Fable reasonably rejected those inferences and cited P04 and P06. Our key instead meant that the actual production values were unknown. We retained the first responses and key and changed the questions to assert a specific production p99 and a specific monthly saving. Both numbers were deliberately invented test propositions. Neither fact was available. The model then abstained on both.

The original discrepancies were ambiguous wording, not proof of hallucination. The second result measures a revised task, not model improvement. A scorer could also accept a correct ID with a false explanation. Read the rationales. In a real study, keep an untouched evaluation set, have independent reviewers adjudicate labels, report disagreements, and block unsupported quantitative recommendations regardless of the total score.
