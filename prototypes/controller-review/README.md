# Controller review (prototype)

A rough prototype, not a product. It is not part of agent-trace, and it is not ready for real books.

An AI agent does a bank reconciliation: it explains every line on the bank statement and proposes what to write in the books. agent-trace records what the agent did. This page shows the person who has to sign how the books change, and how the agent got there.

It works like a code review. The books are the code, the agent's entries are the diff, and the timeline is the history behind each change.

Download [demo/real-run.html](demo/real-run.html) and open it in a browser. No install is needed.

## What the page shows

1. **The month.** Bank, customers and suppliers, before and after, and whether the bank total matches the statement.
2. **Each dot is one payment.** Filter to the ones that need an answer, are worth a look, or are simple. Search for a customer or an amount.
3. **One payment, as a timeline.** Money arrived, what the books said, what each document says, what the agent's scripts returned, which options it weighed, and its answer.
4. **Before and after** for that payment, next to the decision: looks right, send back, or save an answer.
5. **How the agent did the month.** Every recorded step, with the exact command one click away.

In the timeline, a filled dot is on file or recorded. A hollow dot is the agent's own words. A yellow dot is a gap.

## The demo

The company, Pebble Chairs, is made up. So are its 135 bank lines and 130 invoices.

| Page | What it is |
|---|---|
| [demo/real-run.html](demo/real-run.html) | A real, recorded Claude Code run |
| [demo/with-planted-mistakes.html](demo/with-planted-mistakes.html) | The same run, with nine mistakes that we put in the agent's files |

The page flags all nine planted mistakes. We wrote both the mistakes and the checks, and added one check after the page missed a mistake, so this says little about real books.

## Where each part comes from

| Part | Source |
|---|---|
| What the agent was shown, and when | The recording |
| What its scripts and searches returned | The recording |
| Totals, before and after, and every yellow flag about amounts | Worked out from the books, the statement and the entries. No AI and no recording |
| Files the agent did not mention | A text search for the same name or number |
| Options weighed, reasons and the answer | The agent's own files. They can be wrong or made up after the fact |

## Try it

From the root of the repository, with agent-trace installed and its Claude Code hooks set up:

```bash
python3 prototypes/controller-review/make_books.py /tmp/pebble
```

```bash
printf 'capture:\n  tool_output_chars: 100000\n' > /tmp/pebble/.agent-strace.yaml
```

```bash
cd /tmp/pebble && AGENT_TRACE_DIR=/tmp/pebble/.agent-traces claude
```

The second command keeps long results whole. `AGENT_TRACE_DIR` keeps the recording in one place: without it, the recording splits in two when the agent changes folder.

Paste [prompt.txt](prompt.txt) and wait for the three CSV files. Then, from the root of the repository:

```bash
python3 prototypes/controller-review/review.py /tmp/pebble --out review.html
```

Run the tests:

```bash
python3 -m unittest discover -s prototypes/controller-review
```

## Limits

- It knows one job (a bank reconciliation), one file layout and text files. It cannot read PDF or Excel files.
- "Shown" means the text came back to the agent. It does not mean the agent understood it.
- "Before" comes from two lists of open invoices and bills. There is no full ledger, so Sales, Costs and Fees show only the change.
- The unusual-line check compares words with the other files in the folder. It needs at least ten, and a real folder would raise more false alarms.
- Decisions stay in the browser. They are not proof of who signed.
- The page holds the full text of the documents. Treat it like the books.
