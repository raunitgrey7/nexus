# Example files for the open pilot case format

Every value in these files is fictional ("robot R1"). They are meant for whoever writes a reader of
the format: one case that runs, and the cases a reader must refuse. Each refused file is the
reference case with one change, so the reason for the refusal is the only thing wrong with it.

`index.json` lists every file with what a reader is expected to do, the section of FORMAT.md the
rule comes from, the change made to the reference case, and the rule in one line.

| `expect` | What a reader does |
|---|---|
| `run` | Reads the file, runs it, and compares its forecast with the pilot block it carries. |
| `refuse` | Refuses to run the file. |
| `refuse_to_compare` | Runs the file, and refuses to compare its forecast with the pilot block. |
| `refuse_to_publish` | Runs the file with a key, and refuses to make a public output of it. |
| `accept_as_public` | Accepts the file as a sound public file. It cannot run it until the references are resolved. |
| `refuse_as_public` | Refuses the file as a public file: it is in its public shape and holds what a public file may not hold. This needs no key. |

`valid/fictional_case_public.json` is the public shape of the reference case: the values that came
by reference are dropped, the forecast is a summary over 20 seeds and the pilot block is kept. The
`refuse_as_public` files are that file with one change. `refused/02_unresolved_reference.json` is
the same public shape with no results at all.

The check behind `refuse_to_publish` looks for figures. A value written in letters or rounded
gets through it, so whoever writes a file stays responsible for its notes and names.
