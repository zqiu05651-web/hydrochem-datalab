"""Verify a locally saved minimal package and its separate receipt. No project writes."""
import argparse
import json
from pathlib import Path
import sys

APP = Path(__file__).resolve().parent / 'app'
sys.path[:0] = [str(APP / 'hydrochem_datalab'), str(APP / 'interface')]
from batch5.verify_bundle import verify_bundle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('package', type=Path)
    parser.add_argument('receipt', type=Path)
    parser.add_argument('--sha256', required=True)
    parser.add_argument('--full-audit', type=Path)
    args = parser.parse_args()
    if len(args.sha256) != 64 or set(args.sha256.lower()) - set('0123456789abcdef'):
        parser.error('Expected a 64-character SHA-256')
    proof = verify_bundle(args.package, expected_package_sha=args.sha256.lower(),
                          receipt=json.loads(args.receipt.read_text('utf-8-sig')),
                          full_audit_path=args.full_audit, require_approved=True)
    print(json.dumps({k: proof[k] for k in ('package_sha256', 'files', 'numeric_payloads',
                     'publication', 'scientific_correctness')}, indent=2))


if __name__ == '__main__':
    main()
