import argparse
import json
import pathlib

import pulseResearch as research
import pulseSelectiveRules as rules


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--history', required=True, type=pathlib.Path)
    parser.add_argument('--output', required=True, type=pathlib.Path)
    options = parser.parse_args()
    research.rules = rules
    histories, failures = research.loadHistory(options.history, rules.assets, '2024-12-01', '2026-12-29')
    if len(histories) < 20:
        raise RuntimeError(f'Insufficient complete asset histories: {len(histories)}; {failures}')
    policy = research.selectPolicy(histories, failures, '2025-01-01', '2025-07-01', '2026-01-01', '2026-12-01')
    chosen = {asset: histories[asset] for asset in policy['assets']}
    policy['decemberForward'] = research.evaluate(chosen, policy['parameters'], '2026-12-01', '2026-12-29', rules.normalHalfSpread)
    policy['decemberForwardStress'] = research.evaluate(chosen, policy['parameters'], '2026-12-01', '2026-12-29', rules.stressHalfSpread)
    policy['note'] = 'December was reserved from the first pulse experiment; all selection uses 2025 only.'
    options.output.parent.mkdir(parents=True, exist_ok=True)
    options.output.write_text(json.dumps(policy, indent=2, allow_nan=False) + '\n')
    print(json.dumps({key: value for key, value in policy.items() if key != 'configurations'}, indent=2), flush=True)


if __name__ == '__main__':
    main()
