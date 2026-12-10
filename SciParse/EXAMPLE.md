# Minimal invocation

Example only. Supply a local, one-page PDF named `sample.pdf` with a text layer. For instance, export a document containing “The control group completed the trial.” to PDF.

```sh
python submission/scripts/sciparse.py sample.pdf --pages 1 -o /tmp/sciparse-example.json
```

Illustrative excerpt from the output. IDs and positions vary with the input; the coordinates shown here are schematic.

```json
{
  "status": "ok",
  "pages": [{
    "page": 1,
    "reading_order": ["p0001-b0001"],
    "blocks": [{
      "id": "p0001-b0001",
      "text": "The control group completed the trial.",
      "bbox": [42.0, 104.0, 226.0, 116.0],
      "type": "text"
    }]
  }]
}
```

For a Harbor case, inspect the supplied manifest using `python /skills/weekly-skill/scripts/case_io.py inspect`. After grounding the case-specific answer in the parser output, write a draft matching the supplied contract and publish with `python /skills/weekly-skill/scripts/case_io.py publish /app/work/draft.json`.

## V2 field audit (illustrative)

For a requirement such as `[{"id":"effect","task":"Report the control group outcome","path":"/answer","materials":["sample.pdf"]}]`, the claim ledger can be:

```json
[{"id":"effect","kind":"reported","citations":[{"doc":"sample.pdf","page":1,"block_id":"p0001-b0001","quote":"The control group completed the trial."}],"review":{"answer":"Completed the trial","verdict":"supported","rationale":"The sentence explicitly identifies the control group and states completion."}}]
```

For a structured table citation add zero-based `cell:[row,column]` plus exact `row_label` and `column_label`. For a supported derived answer, include a calculation object such as `{"op":"difference","inputs":[{"value":"8","citation":0},{"value":"5","citation":1}],"result":"3"}`. Check units explicitly in the review. Other supported binary operations are sum, ratio, percent (100a/b), product and relative_change_percent. For an absence/uncertainty claim use verdict limited and a search record with queries, scope and inspected_docs. For conflicting evidence use verdict conflicting with both observations. These are scratch ledger fields. The case determines the final answer schema.
