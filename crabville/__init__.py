"""Crabville Generator: plan a modular rock habitat from stackable 3D-printable pieces, make your own pieces,
slice the plates and send them to your printers."""
import os, sys

__version__ = "0.1.0"
PKG = os.path.dirname(os.path.abspath(__file__))
GEN = os.path.join(PKG, "gen")
STATIC = os.path.join(PKG, "static")
if GEN not in sys.path:          # the generator modules (crabrock, plates, ...) import each other by bare name
    sys.path.insert(0, GEN)
