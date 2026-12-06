"""Tests for fan curve interpolation and evaluation."""
from fanmanager.ctrl.curve_engine import CurvePoint, interpolate


class TestInterpolate:
    def test_below_range(self):
        points = [CurvePoint(temp=30, pwm_pct=20), CurvePoint(temp=70, pwm_pct=80)]
        assert interpolate(points, 20) == 20

    def test_above_range(self):
        points = [CurvePoint(temp=30, pwm_pct=20), CurvePoint(temp=70, pwm_pct=80)]
        assert interpolate(points, 90) == 80

    def test_exact_point(self):
        points = [CurvePoint(temp=30, pwm_pct=20), CurvePoint(temp=70, pwm_pct=80)]
        assert interpolate(points, 30) == 20

    def test_midpoint(self):
        points = [CurvePoint(temp=30, pwm_pct=20), CurvePoint(temp=70, pwm_pct=80)]
        result = interpolate(points, 50)
        assert result == 50.0

    def test_quarter_point(self):
        points = [CurvePoint(temp=30, pwm_pct=20), CurvePoint(temp=70, pwm_pct=80)]
        result = interpolate(points, 40)
        assert result == 35.0

    def test_multiple_segments(self):
        points = [
            CurvePoint(temp=30, pwm_pct=20),
            CurvePoint(temp=50, pwm_pct=50),
            CurvePoint(temp=80, pwm_pct=90),
        ]
        assert interpolate(points, 40) == 35.0
        assert interpolate(points, 65) == 70.0

    def test_empty_points_fail_safe(self):
        # No curve defined must never mean "slow": fail safe to full speed.
        assert interpolate([], 50) == 100.0

    def test_unsorted_input(self):
        points = [CurvePoint(temp=70, pwm_pct=80), CurvePoint(temp=30, pwm_pct=20)]
        result = interpolate(points, 50)
        assert result == 50.0

    def test_same_temp_different_pwm(self):
        """Edge case: two points at same temperature."""
        points = [CurvePoint(temp=50, pwm_pct=50), CurvePoint(temp=50, pwm_pct=60)]
        result = interpolate(points, 50)
        # Should handle division by zero gracefully
        assert 50 <= result <= 60


class TestSilentCurve:
    def test_silent_curve_values(self):
        points = [
            CurvePoint(temp=30, pwm_pct=20),
            CurvePoint(temp=50, pwm_pct=35),
            CurvePoint(temp=70, pwm_pct=50),
            CurvePoint(temp=85, pwm_pct=70),
        ]
        assert interpolate(points, 25) == 20
        assert interpolate(points, 40) == 27.5
        assert interpolate(points, 95) == 70


class TestBalancedCurve:
    def test_balanced_curve_values(self):
        points = [
            CurvePoint(temp=30, pwm_pct=25),
            CurvePoint(temp=50, pwm_pct=50),
            CurvePoint(temp=70, pwm_pct=70),
            CurvePoint(temp=85, pwm_pct=90),
        ]
        assert interpolate(points, 40) == 37.5
        assert interpolate(points, 60) == 60.0