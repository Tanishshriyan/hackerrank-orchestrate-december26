"""Generate the scored campaign plans from the supplied kickoff inputs."""

from pathlib import Path

from engine import ROOT, Store, write_output, write_records


if __name__ == "__main__":
    store = Store(ROOT)
    output = ROOT / "output.csv"
    records = write_output(store, output)
    try:
        from ai_reasoning import Reasoner
        reasoner = Reasoner(ROOT)
        if reasoner.enabled:
            records = reasoner.enhance(store, records)
            write_records(output, records)
            reasoner.write_usage(ROOT / "code" / "evaluation" / "usage_report.md")
            print(f"AI reasoning enabled: provider={reasoner.provider} model={reasoner.model}")
        else:
            print("AI reasoning unavailable or disabled; deterministic baseline retained")
    except Exception as exc:
        print(f"AI layer unavailable; deterministic baseline retained ({type(exc).__name__})")
    print(f"wrote {output} with {len(store.requests)} records")
