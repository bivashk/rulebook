# Reviewing a real collection

1. Choose an institute, programs and a narrow topic scope. Inventory the official regulation and every relevant later circular. Record a coverage cutoff; one downloaded PDF does not establish amendment completeness.
2. Preserve each PDF and record its hash, official URL, title, stated issue date and physical PDF page numbers. Never infer an issue or effective date from an upload filename.
3. Assign stable clause keys, such as `attendance.threshold`. Copy complete supporting passages, including conditions and exceptions. Review keywords aid discovery without changing the quote.
4. Establish program and admission-batch scope from primary evidence. Create separate records for separately named programs. `ALL` must not substitute for uncertain scope.
5. Establish calendar effective dates from an explicit order or supporting academic-calendar evidence. Starts are inclusive; ends are exclusive. Batch 2022 alone is `[2022, 2023)`. Keep `observed` or `unknown` precision when the start cannot be established.
6. Review amendment wording clause by clause. A narrower amendment must fit within the original program/cohort scope. If notices disagree without a clear relationship, retain the conflict.
7. Record the actual reviewer's name/role, review date and supporting effective-date evidence. Automatically extracted metadata is not human reviewed. A reviewer on an unknown-date rule does not make its date exact.
8. Import the manifest, then check historical, current, batch-boundary and missing-evidence questions. Hash, quote and interval validation do not replace semantic review.
9. Have another person inspect disputed interpretations before a pilot. Changed snapshots require new corpus/source/rule IDs, while identical PDF bytes still deduplicate.

The supplied NIT PDF is summarized and labeled by academic session. Its metadata remains unreviewed. Its coverage note must not be changed to claim current applicability without the amendment audit and date evidence.

The generated `manifest.schema.json` describes all fields. `examples/demo.json` shows date/cohort scopes and amendment links, explicitly using synthetic rules. `examples/nit-rourkela.json` shows a real hash-pinned source with uncertain effective dates.

The collection note should state the topic scope, audited source inventory, coverage cutoff and outstanding gaps. The interface displays this note alongside the result.
