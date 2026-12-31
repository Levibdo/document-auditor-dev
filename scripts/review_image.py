"""Fail closed on incomplete image reports or blocking vulnerabilities."""
import json
import sys
from collections import Counter
from pathlib import Path


def review(report: dict, expected_os: str = "alpine") -> dict:
    if report.get("SchemaVersion") != 2 or not isinstance(report.get("Results"), list):
        raise ValueError("missing or unsupported Trivy report")
    if report.get("Metadata", {}).get("OS", {}).get("Family") != expected_os:
        raise ValueError("Expected OS detection missing")
    results = report["Results"]
    if not any(r.get("Class") == "os-pkgs" and r.get("Packages") for r in results):
        raise ValueError("OS package inventory missing")
    if not any(r.get("Class") == "lang-pkgs" and r.get("Packages") for r in results):
        raise ValueError("language package inventory missing")
    packages = [p for r in results for p in (r.get("Packages") or [])]
    names = {p.get("Name") for p in packages}
    if not {"libseccomp", "pypdf"} <= names:
        raise ValueError("Required runtime package inventory missing")
    counts = Counter()
    blocking = []
    high_unfixed = []
    for result in results:
        for v in result.get("Vulnerabilities") or []:
            severity = v["Severity"]
            counts[severity] += 1
            item = {k: v.get(k, "") for k in
                    ("VulnerabilityID", "PkgName", "InstalledVersion", "FixedVersion", "Severity")}
            if severity in {"CRITICAL", "UNKNOWN"} or (severity == "HIGH" and v.get("FixedVersion")):
                blocking.append(item)
            elif severity == "HIGH":
                high_unfixed.append(item)
    return {"counts": dict(counts), "blocking": blocking, "high_unfixed_review": high_unfixed,
            "package_count": len(packages),
            "license_metadata": [{"name": p.get("Name"), "version": p.get("Version"),
                                  "licenses": p.get("Licenses") or []} for p in packages]}


def main() -> None:
    report = json.loads(Path(sys.argv[1]).read_text())
    result = review(report)
    Path(sys.argv[2]).write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))
    if result["blocking"] or result["high_unfixed_review"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
