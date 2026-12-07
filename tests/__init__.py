"""Makes tools/ importable: python3 -m unittest discover -s tests -t ."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
    os.path.realpath(__file__))), 'tools'))
