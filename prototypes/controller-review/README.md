# Controller review (prototype)

A rough prototype, not a product. It is not part of agent-trace, and nothing here is ready for real books.

An AI agent does a bank reconciliation: it explains every line on the bank statement. agent-trace records what the agent did. This page puts the two together, for the person who has to sign.

Open [demo/real-run.html](demo/real-run.html) after downloading it. No install is needed.

## What the page shows

- **Needs an answer.** Lines the agent could not settle, with the question to ask and a place to keep the answer.
- **Look at these.** Lines where a simple check found something.
- **Nothing stood out.** Everything else, with the documents the agent never fully saw at the top.
- **The proof.** The document itself, with a tick on each line that came back to the agent.
- **How the agent did the work.** Its steps in plain words, with the exact command one click away.

## The demo

The company, Pebble Chairs, is made up. So are its 135 bank lines and 130 invoices.

| Page | What it is |
|---|---|
| [demo/real-run.html](demo/real-run.html) | A real, recorded Claude Code run. It caught every trap we hid in the files |
| [demo/with-planted-mistakes.html](demo/with-planted-mistakes.html) | The same run, with nine mistakes that we put in the sheet. The page flags eight |

In the real run, Claude marked 128 lines ready from a document. For 118 of them, it was never shown the whole document. It printed all invoices at once, the output was too long, and it got only the first 2 KB. A script did the matching.

## Which part needs the recording

| Check | Needs the recording |
|---|---|
| Was the agent shown this document, all of it, some of it or none | Yes |
| The steps in plain words | Yes |
| The amount is not on the document | No |
| The bank and the document differ | No |
| One invoice is used for two payments | No |
| The document has an unusual line that the agent did not mention | No |
| The sheet has every bank line once, with the right amount | No |

All eight planted mistakes were flagged by checks that do not need the recording. We wrote both the mistakes and the checks, so eight of nine says little about real books.

## Try it

From the root of the repository, with agent-trace installed and its Claude Code hooks set up:

```bash
python3 prototypes/controller-review/make_books.py /tmp/pebble
```

```bash
printf 'capture:\n  tool_output_chars: 100000\n' > /tmp/pebble/.agent-strace.yaml
```

The second command keeps long results whole. Without it the recording is cut at 1,000 characters, and the page says "unknown" more often.

Start Claude Code in `/tmp/pebble`, paste [prompt.txt](prompt.txt), and wait for `reconciliation.csv`. Then:

```bash
python3 prototypes/controller-review/review.py /tmp/pebble --out review.html
```

Run the tests:

```bash
python3 -m unittest discover -s prototypes/controller-review
```

## Limits

- It knows one job (a bank reconciliation), one sheet layout and text files. It cannot read PDF or Excel files.
- "Shown" means the text came back to the agent. It does not mean the agent understood it.
- "Script only" means a command named the file or its folder. The script may have skipped the file.
- The unusual-line check compares words with the other files in the folder. It needs at least ten, and a real folder with many layouts would raise more false alarms.
- Decisions stay in the browser. They are not proof of who signed.
- The page holds the full text of the documents. Treat it like the books.
