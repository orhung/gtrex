# Repair, review and calibration

Contents: what repair does; the four guards; the repair record; a review
queue; labelling and calibration; what to tell the developer.

Repair is off in the wiring unless the developer turns it on. `Verifier` and
`gtrex verify` never repair.

## What repair does

A `Repairer` (or `gtrex repair`) takes a quotation that failed verification,
or that is grounded only at an unsound tier, and looks for the best-matching
source span by local alignment:

```
verify -> [fragment salvage, opt-in] -> locate a span -> threshold -> four guards -> verify the span
```

- `substitute` (the mode of `DEFAULT`) stores the source's own characters.
- `annotate` keeps the model's wording and attaches the located span.
- `off` only verifies.

A quotation already grounded at a sound tier needs no repair. In
`substitute` mode it is stored as the source's characters: the action is
`accepted` when they equal the quotation, `normalized` when they differ in
whitespace, typography or case (a sound tier past `exact`).

The threshold: a span must score at least the threshold. With none set,
repair uses `DEFAULT_REPAIR_THRESHOLD`, 0.65, which was hand-picked for an
earlier pipeline and never calibrated; a `Repairer` then emits
`DefaultThresholdWarning`. Each result records `threshold` and
`threshold_source`.

## The four guards

A span that reaches the threshold goes through four guards in this order.
The first that fails rejects the repair, and `stage` names it:

| Order | `stage` | Refuses the span when |
|---|---|---|
| 1 | `numeric_guard` | it lacks a figure or scale word of the quotation, reorders the figures, or has another sign next to a figure |
| 2 | `polarity_guard` | watched negation or modal words differ, a negative word stands just before the span, or direction words are missing or reordered |
| 3 | `span_guard` | the alignment covers too little of the quotation (`min_repair_coverage`, 0.7), or the span is much longer (`max_source_expansion`, 1.5) |
| 4 | `boundary_guard` | the span starts or ends inside a word or number |

The guards read English number conventions and 55 English watched words.
They are partial checks: they block common edits that change the meaning,
and they do not show that the stored span says what the model's quotation
said. Other stages that reject: `verify` (a degenerate quotation, or a
failed one under repair mode `off`), `alignment` (no span reaches the
threshold) and `post_verify` (the span did not verify).

## The repair record

`gtrex repair -o` writes each record with `claim` set to the stored text
when the record is accepted, and these fields under `gtrex`:

| Field | Meaning |
|---|---|
| `claim_original` | the model's wording, always kept |
| `action` | `accepted`, `normalized`, `salvaged`, `substituted`, `annotated` or `rejected` |
| `stage` | the stage that decided |
| `accepted` | the record is kept |
| `grounded` | the kept text verifies (an annotation is accepted and not grounded) |
| `changed` | the kept text differs from the model's wording |
| `before`, `after` | certificates of the quotation as given and of the stored text |
| `alignment` | the located span with its `score`, when the alignment ran |
| `threshold`, `threshold_source` | the threshold in force and where it came from |
| `changes` | with `--changes`: `class`, `added`, `dropped`, `replaced`, `interior_fill`, `numeric_punctuation_changed` |

A rejected record keeps its `claim` as given, with `accepted` false.

## A review queue

Send every `substituted` and `salvaged` record to review, and every rejected
record to the route the developer chose. Order the queue by the change
record: `mixed` and `interior_fill` first. The change record orders a review
and certifies nothing; `same_tokens` does not mean the meaning is unchanged.

<!-- example: review-queue -->
```python
from gtrex import Policy, Repairer, word_changes

source = ("The board met on Monday. The berth fee rose to 14 crowns in March. "
          "Pilots are not paid on feast days.")
policy = Policy(repair_threshold=0.8)    # chosen for this example; calibrate your own
repairer = Repairer(source, policy)
quotes = {
    "q1": "The berth fee rose to 14 crowns in March.",
    "q2": "The berth fee rose to 14 crowns March.",
    "q3": "The berth fee rose to 41 crowns in March.",
    "q4": "Pilots are paid on feast days.",
}
results = {key: repairer.repair(quote) for key, quote in quotes.items()}
assert {key: (r.action, r.stage) for key, r in results.items()} == {
    "q1": ("accepted", "verify"),
    "q2": ("substituted", "alignment"),
    "q3": ("rejected", "numeric_guard"),
    "q4": ("rejected", "polarity_guard"),
}

RANK = {"mixed": 0, "adds_only": 1, "drops_only": 2, "same_tokens": 3}
queue = []
for key, result in results.items():
    if result.action in ("substituted", "salvaged"):
        changes = word_changes(result.original, result.text)
        queue.append((RANK[changes["class"]] - changes["interior_fill"], key, changes))
queue.sort(key=lambda item: item[:2])
assert [(key, changes["added"]) for _, key, changes in queue] == [("q2", ["in"])]
assert results["q2"].original == quotes["q2"]          # the model's wording is kept
```

## Labelling and calibration

To calibrate, a person labels repairs from the developer's own data:

1. Run `gtrex repair` with the policy that will be used, on claims drawn
   from the documents the pipeline will process.
2. Take every record that has `gtrex.alignment`: it reached the alignment
   stage, whether it was substituted, fell below the threshold or was
   refused by a guard. Pick one per document, so the examples are
   independent. Draw the sample before you look at the actions, and do not
   filter by score or action.
3. A reader marks each example `faithful` true or false: does the located
   span, `gtrex.alignment.text`, say what the model's quotation,
   `gtrex.claim_original`, said? For a substituted record that span is the
   stored text. For a refused record it is the span the repair would have
   stored; the record's `claim` is still the model's wording.
4. Write one JSON line per example:

```jsonl
{"score": 0.9611, "faithful": true, "group": "minutes-03"}
```

`score` is `gtrex.alignment.score` at full precision, `group` names what
the example shares with others (the document). Then:

```bash
gtrex calibrate labelled.jsonl -o calibration.json
gtrex repair claims.jsonl -o repaired.jsonl --calibration calibration.json --changes
```

When the repair run of step 1 had policy options, pass the same options
(for example `--policy-file policy.json`) to both commands. The calibration
records the policy it is given. The labelled rows carry no fingerprint, so
gTrex cannot check that their scores came from that policy.

At the default `--alpha` and `--delta` (0.05 each), the risk test needs at
least 59 independent examples when none is unfaithful, and more when some
accepted examples are unfaithful. With fewer, or with repeated groups, the
risk calibration fails and `gtrex calibrate` says on standard error what was
missing (exit status 1). A coverage threshold alone is not a risk
calibration, and `gtrex repair --calibration` refuses it.

The guarantee bounds P(score >= threshold and the repair is unfaithful) for
claims like the labelled ones at the alignment stage. It does not cover
claims accepted at verification, and it holds only when the examples are
independent draws from the claims that will be repaired.

## What to tell the developer

- Repair is off until they turn it on.
- The default threshold 0.65 was never calibrated.
- A repair can change what the quotation says; repaired records need review
  before they count as evidence.
- The model's wording stays in `claim_original`; the pipeline must keep it.
- Calibration needs labelled examples from their own documents: 59 or more
  independent ones at the default settings.
