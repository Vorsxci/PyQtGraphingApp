"""Entry script for PyInstaller (it needs a plain script, not ``-m graphsuite``)."""

from graphsuite.app import main

raise SystemExit(main())
