"""Steltic HR steel engine (AISC 360/341/358, ASCE 7-22). The modules also import flat (`import engine3d`) once this
directory is on sys.path. A regular package (RF-24): with a namespace package, an editable install of another
revision merged its directory into steel_engine.__path__, so a module deleted in this revision could load silently
from the other checkout."""
