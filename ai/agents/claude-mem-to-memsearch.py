"""Migrate claude-mem observations + session summaries into memsearch daily files.

Companion to ./claude-mem-to-memsearch-migration.zh.md.
Edit MAP for your own projects first, then:

Usage: python3 claude-mem-to-memsearch.py [--write]   (dry run without --write)

Reads ~/.claude-mem/claude-mem.db read-only; appends to
<project>/.memsearch/memory/YYYY-MM-DD.md; idempotent (skips records whose
<!-- claude-mem obs:ID --> / summary:ID marker is already in the file).
"""
import sqlite3, os, json, sys, collections, datetime, subprocess

H = os.path.expanduser("~")
W = f"{H}/workspace"
DB = f"{H}/.claude-mem/claude-mem.db"

# claude-mem project -> directory where the memsearch plugin will look
# (git root if inside a repo, else the launch directory). Orphans whose
# folders no longer exist go to ~/workspace (which is the old ~/ML root).
MAP = {
    "a-market-skills": f"{W}/a-market-skills",
    "ai-power-dict": f"{W}/ai-power-dict",
    "geek-chow-skills": f"{W}/geek-chow-skills",
    "how-to-ai": f"{W}/how-to-ai",
    "ibkr-trading": f"{W}/ibkr-trading",
    "xdl": f"{W}/xdl",
    "technical-knowledge": f"{W}/technical-knowledge",
    "ai": f"{W}/technical-knowledge",          # was ~/ML/blogs/ai, now technical-knowledge/ai
    "": f"{W}/technical-knowledge",            # 1 summary from ML/blogs/ai
    "humanities": f"{W}/humanities",            # symlink -> iCloud humanities (git root)
    "aws-lambda": f"{W}/blogs/aws-lambda",
    "iOS-development": f"{W}/blogs/iOS-development",
    "mcp-explain": f"{W}/blogs/mcp-explain",
    "n8n-explain": f"{W}/blogs/n8n-explain",
    "deepseek-opensource": f"{W}/blogs/deepseek-opensource",
    "splunk-o11y-cloud": f"{W}/blogs/splunk-o11y-cloud",
    "blogs": f"{W}/blogs",
    "platform-hub-ios-lib": f"{W}/mobile/platform-hub-ios-lib",
    "calude-exported-data": f"{W}/archive/calude-exported-data",
    "cooking": f"{W}/cooking",
    "motion": f"{W}/motion",
    "math": f"{W}/math",
    "ML": W,
    "download": W,
    "finanical-politics": W,
    "ieee-chanllege": W,
    "work-notes": W,
    # "phil": skipped — single empty greeting summary
}


def jl(v):
    if not v:
        return []
    try:
        x = json.loads(v)
        return x if isinstance(x, list) else [str(x)]
    except Exception:
        return [v]


def local(epoch_ms):
    return datetime.datetime.fromtimestamp(epoch_ms / 1000)


def render_obs(r):
    t = local(r["created_at_epoch"])
    out = [f"### {t:%H:%M}",
           f"<!-- claude-mem obs:{r['id']} type:{r['type']} project:{r['project']} mem_session:{r['memory_session_id']} -->"]
    head = f"**[{r['type']}] {r['title'] or '(untitled)'}**"
    if r["subtitle"]:
        head += f" — {r['subtitle']}"
    out.append(head)
    if r["narrative"]:
        out.append(r["narrative"].strip())
    elif r["text"]:
        out.append(r["text"].strip())
    for f in jl(r["facts"]):
        out.append(f"- {f}")
    c = jl(r["concepts"])
    if c:
        out.append(f"Concepts: {', '.join(map(str, c))}")
    fm = jl(r["files_modified"])
    if fm:
        out.append(f"Files modified: {', '.join(map(str, fm))}")
    fr = jl(r["files_read"])
    if fr:
        out.append(f"Files read: {', '.join(map(str, fr))}")
    return t, f"claude-mem obs:{r['id']} ", "\n".join(out) + "\n"


def render_sum(r):
    t = local(r["created_at_epoch"])
    out = [f"### {t:%H:%M}",
           f"<!-- claude-mem summary:{r['id']} project:{r['project']} mem_session:{r['memory_session_id']} -->",
           "**Session summary**"]
    for k, label in [("request", "Request"), ("investigated", "Investigated"), ("learned", "Learned"),
                     ("completed", "Completed"), ("next_steps", "Next steps"), ("notes", "Notes")]:
        if r[k] and r[k].strip():
            out.append(f"- **{label}:** {r[k].strip()}")
    fe = jl(r["files_edited"])
    if fe:
        out.append(f"- **Files edited:** {', '.join(map(str, fe))}")
    return t, f"claude-mem summary:{r['id']} ", "\n".join(out) + "\n"


def main(write):
    db = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    # target -> date -> list of (time, session, marker, text)
    plan = collections.defaultdict(lambda: collections.defaultdict(list))
    skipped = collections.Counter()
    for table, fn in [("observations", render_obs), ("session_summaries", render_sum)]:
        for r in db.execute(f"select * from {table}"):
            tgt = MAP.get(r["project"])
            if tgt is None:
                skipped[(table, r["project"])] += 1
                continue
            t, marker, text = fn(r)
            plan[tgt][t.date().isoformat()].append((t, r["memory_session_id"], r["project"], marker, text))

    stats = []
    for tgt, days in sorted(plan.items()):
        mdir = os.path.join(tgt, ".memsearch", "memory")
        n_new = 0
        for day, items in sorted(days.items()):
            path = os.path.join(mdir, f"{day}.md")
            existing = open(path, encoding="utf-8").read() if os.path.exists(path) else ""
            items = [i for i in sorted(items, key=lambda x: x[0]) if i[3] not in existing]
            if not items:
                continue
            n_new += len(items)
            chunks, cur = [], None
            for t, sess, proj, marker, text in items:
                if sess != cur:
                    cur = sess
                    chunks.append(f"\n## Session {t:%H:%M} (imported from claude-mem · {proj or 'ai'})\n")
                chunks.append(text)
            if write:
                os.makedirs(mdir, exist_ok=True)
                with open(path, "a", encoding="utf-8") as f:
                    f.write("\n".join(chunks))
        stats.append((tgt, len(days), n_new))
    for tgt, nd, nn in stats:
        print(f"{nn:5} records  {nd:3} days  -> {tgt}")
    print("total records:", sum(s[2] for s in stats), "| skipped:", dict(skipped))
    return [s[0] for s in stats]


if __name__ == "__main__":
    write = "--write" in sys.argv
    targets = main(write)
    if write:
        with open("targets.txt", "w") as f:  # written to the current directory
            f.write("\n".join(targets) + "\n")
