"""Makes tools/ importable: python3 -m unittest discover -s tests -t ."""
import os
import sys

REPO = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(REPO, 'tools'))
sys.path.insert(1, REPO)  # extensions/
