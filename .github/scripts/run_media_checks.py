"""CI's Ubuntu media baseline: run discovery once and require real FFmpeg controls."""
import sys
import unittest


# Keep this ID in sync if the end-to-end native/duplicated FPS control is renamed.
REQUIRED_CONTROL = "test_fps_demo.FpsDemo.test_actual_controls_and_default_cleanup"


class ControlResult(unittest.TextTestResult):
    control_passed = False

    def addSuccess(self, test):
        super().addSuccess(test)
        if test.id() == REQUIRED_CONTROL:
            self.control_passed = True


def main():
    suite = unittest.defaultTestLoader.discover("tests")
    result = unittest.TextTestRunner(verbosity=2, resultclass=ControlResult).run(suite)
    if result.skipped:
        print(f"Media CI requires zero skips; {len(result.skipped)} skipped (reasons above).",
              file=sys.stderr)
    if not result.control_passed:
        print(f"Required FFmpeg control did not pass: {REQUIRED_CONTROL}", file=sys.stderr)
    return int(not (result.wasSuccessful() and not result.skipped and result.control_passed))


if __name__ == "__main__":
    sys.exit(main())
