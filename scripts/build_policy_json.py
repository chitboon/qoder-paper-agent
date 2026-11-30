#!/usr/bin/env python3
"""Regenerate policy/risk_policy.json from the YAML.

The cloud runtime that executes the nightly cycle has no PyYAML, and the single
source of truth is YAML. The mirror is the bridge — and it is only safe because
`policy._from_mirror` refuses to use a mirror whose recorded source hash does not
match the YAML on disk. Run this after EVERY edit to risk_policy.yaml, and never
edit the JSON directly.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agent import policy  # noqa: E402


def main() -> int:
    sha = policy.write_mirror(policy.POLICY_PATH, policy.MIRROR_PATH)
    print("wrote %s from %s (source sha %s)"
          % (policy.MIRROR_PATH, policy.POLICY_PATH, sha[:16]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
