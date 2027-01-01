#!/usr/bin/env python3
"""Entry point of nightly-newest-xcode-and-os.yml; newest_xcode_and_os/commands.py lists the commands."""
import os
import sys

# python3 -I leaves this folder off sys.path, and the package lives next to this script.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from newest_xcode_and_os.commands import main  # noqa: E402

sys.exit(main(sys.argv[1:]))
