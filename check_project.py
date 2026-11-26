"""Run this project's full unittest suite and published cycle request chains."""
import subprocess
import sys
import unittest


CYCLE_CASES = ('baseline', 'protected', 'lost-before', 'lost-after', 'fixed-pool')


def run_cycle_cases():
    """Exercise the published cycle request chains end to end."""
    failures = []
    for case in CYCLE_CASES:
        try:
            result = subprocess.run([sys.executable, '-B', 'cycle_case.py', case],
                                    capture_output=True, text=True, timeout=120)
        except subprocess.TimeoutExpired:
            failures.append((case, 'timed out'))
            continue
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip().splitlines()[-1:]
            failures.append((case, detail))
    return failures


def main():
    suite = unittest.defaultTestLoader.discover('tests', top_level_dir='.')
    if suite.countTestCases():
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    else:
        print('No tests discovered in tests/', file=sys.stderr)
        result = unittest.TestResult()
    cycle_failures = run_cycle_cases()
    for case, detail in cycle_failures:
        print(f'CYCLE_CASE_FAIL {case} {detail}')
    for status, failed_cases in (
        ('FAIL', (test for test, _ in result.failures)),
        ('ERROR', (test for test, _ in result.errors)),
        ('UNEXPECTED_SUCCESS', result.unexpectedSuccesses),
    ):
        for test in failed_cases:
            print(f'{status} {test.id()}')
    successful = result.testsRun > 0 and result.wasSuccessful() and not cycle_failures
    print(f'TEST SUMMARY total={result.testsRun} failures={len(result.failures)} '
          f'errors={len(result.errors)} skipped={len(result.skipped)} '
          f'expected_failures={len(result.expectedFailures)} '
          f'unexpected_successes={len(result.unexpectedSuccesses)} '
          f'cycle_cases={len(CYCLE_CASES) - len(cycle_failures)}/{len(CYCLE_CASES)} '
          f'result={"PASS" if successful else "FAIL"}')
    return 0 if successful else 1


if __name__ == '__main__':
    raise SystemExit(main())
