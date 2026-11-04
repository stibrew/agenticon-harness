"""Makes tools/ importable: python3 -m unittest discover -s tests -t .

The suite must not depend on the caller's environment: a maintenance session
runs with HARNESS_MAINTENANCE=1, which lifts the template write guard, and the
guard tests would then fail. Each test that needs maintenance mode passes it
explicitly (maintenance=True) or sets the variable itself.
"""
import os
import sys

os.environ.pop('HARNESS_MAINTENANCE', None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.realpath(__file__))), 'tools'))
