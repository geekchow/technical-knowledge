"""Bounded repair loop with three terminal states, stall detection and
version-aware verification. Deterministic stand-ins replace the model."""
from dataclasses import dataclass, field

CORPUS = {"doc-17:p4": "Revenue grew 12% in 2025.", "doc-23:p9": "Churn fell to 3%."}

@dataclass
class Verdict:
    defects: list = field(default_factory=list)
    blocked: bool = False
    @property
    def passed(self): return not self.defects and not self.blocked

def evaluate(draft):                      # mechanical check: does each cited passage exist?
    defects = [{"claim": c, "code": "MISSING_SOURCE", "action": "retrieve evidence or remove claim"}
               for c, src in draft["claims"].items() if src not in CORPUS]
    blocked = any(src == "NEEDS_ACCESS" for src in draft["claims"].values())
    return Verdict(defects, blocked)

def make_generator(can_fix):
    """Fake worker: repairs a defect only if `can_fix` says it can."""
    def generate(task, previous, feedback):
        draft = {"claims": dict(previous["claims"] if previous else task["claims"]),
                 "version": (previous["version"] + 1) if previous else 1}
        for d in feedback or []:
            if can_fix(d["claim"]): draft["claims"][d["claim"]] = "doc-23:p9"
        return draft
    return generate

def run_worker(task, generate, max_attempts=3):
    previous = feedback = None
    seen = set()
    for _ in range(max_attempts):
        draft = generate(task, previous, feedback)
        v = evaluate(draft)
        if v.passed:  return {"status": "ready", "artifact": draft}
        if v.blocked: return {"status": "blocked", "feedback": v.defects}
        key = frozenset(d["claim"] for d in v.defects)
        if key in seen:                     # same defects again, no progress: stop early
            return {"status": "exhausted", "reason": "stalled", "feedback": v.defects}
        seen.add(key)
        previous, feedback = draft, v.defects
    return {"status": "exhausted", "reason": "budget", "feedback": v.defects}

task = {"claims": {"claim-01": "doc-17:p4", "claim-04": "doc-99:p1", "claim-09": "doc-88:p2"}}
r = run_worker(task, make_generator(lambda c: True))
print("fixable  ->", r["status"], "version", r["artifact"]["version"])
r = run_worker(task, make_generator(lambda c: c == "claim-04"))
print("one stuck ->", r["status"], r["reason"], [d["claim"] for d in r["feedback"]])
r = run_worker({"claims": {"claim-02": "NEEDS_ACCESS"}}, make_generator(lambda c: True))
print("no access ->", r["status"])

# Version-aware approval: a green check on brief-v2 must not approve brief-v3.
verdicts = {("brief", 2): {"supporting": "v1", "counter": "v1", "passed": True}}
def approvable(name, version, inputs):
    v = verdicts.get((name, version))
    return bool(v and v["passed"] and all(v[k] == inputs[k] for k in inputs))
print("v2 with v1 inputs:", approvable("brief", 2, {"supporting": "v1", "counter": "v1"}))
print("v2 after supporting->v2:", approvable("brief", 2, {"supporting": "v2", "counter": "v1"}))
print("v3 never verified:", approvable("brief", 3, {"supporting": "v2", "counter": "v1"}))
