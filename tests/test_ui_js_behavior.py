"""Executable Node checks for GUI ODT/MR JavaScript behavior.

Runs the real functions extracted from templates/gui.html against a minimal
DOM stub.  Skipped when Node is not installed.
"""
import os
import shutil
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HARNESS = os.path.join(ROOT, 'tests', 'js', 'odt_ui_harness.js')
HTML = os.path.join(ROOT, 'templates', 'gui.html')
NODE = shutil.which('node')


@unittest.skipUnless(NODE, 'node not available')
class GuiOdtJsBehavior(unittest.TestCase):
    def test_odt_mr_javascript_behavior(self):
        proc = subprocess.run(
            [NODE, HARNESS, HTML], cwd=ROOT,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stdout)
        self.assertIn('OK 6 GUI ODT/MR JS behavior groups passed', proc.stdout)


if __name__ == '__main__':
    unittest.main(verbosity=2)
