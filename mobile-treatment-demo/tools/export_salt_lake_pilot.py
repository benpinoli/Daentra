"""Export the pinned Salt Lake walking and transit inventory for the public planner."""

import argparse
import json
from hashlib import sha256
from pathlib import Path

COVERAGE_DIGEST = "f2d764bda79fb1f0f6010791f0daae5b1487209d7780660d439a472656d70f1a"


def canonical(document):
    return json.dumps(document, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def browser_inventory(coverage, program):
    digest = sha256(canonical(coverage)).hexdigest()
    if digest != COVERAGE_DIGEST:
        raise ValueError("The coverage file does not match the pinned Salt Lake inventory.")
    date_indices = {date: index for index, date in enumerate(coverage["dates"])}

    def shifts(key):
        return [
            {"day": date_indices[shift["date"]], "site": shift["site"],
             "start": shift["start"], "end": shift["end"]}
            for shift in program[key]
        ]

    return {
        "version": 1,
        "coverageDigest": digest,
        "dates": coverage["dates"],
        "timezone": coverage["timezone"],
        "grid": coverage["grid"],
        "travelMinutes": coverage["travel_minutes"],
        "sites": coverage["sites"],
        "points": [
            [*origin["point"], origin["without_vehicle"], origin["households"]]
            for origin in coverage["origins"]
        ],
        "known": coverage["known_origins"],
        "profiles": [
            [date_indices[profile["date"]], profile["site"], profile["masks"]]
            for profile in coverage["profiles"]
        ],
        "candidate": shifts("candidate_hours"),
        "fixed": shifts("fixed"),
        "baseline": shifts("published"),
        "sources": coverage["sources"],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("coverage", type=Path)
    parser.add_argument("program", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    coverage = json.loads(args.coverage.read_bytes())
    program = json.loads(args.program.read_bytes())
    args.output.write_bytes(canonical(browser_inventory(coverage, program)) + b"\n")


if __name__ == "__main__":
    main()
