import pytest

from app.vercmp import dpkg_compare, rpm_compare


@pytest.mark.parametrize("a,b,expected", [
    ("1.0", "1.0", 0), ("1.0", "1.1", -1), ("1.10", "1.9", 1), ("1.0~rc1", "1.0", -1), ("1.0", "1.0~rc1", 1),
    ("1:1.0", "2.0", 1), ("3.0.2-0ubuntu1.15", "3.0.2-0ubuntu1.14", 1), ("3.0.2-0ubuntu1.9", "3.0.2-0ubuntu1.10", -1),
    ("2.35-0ubuntu3.6", "2.35-0ubuntu3.10", -1), ("1.2.3", "1.2.3-0", 0), ("1.0+dfsg-1", "1.0-1", 1),
    ("7.81.0-1ubuntu1.15", "7.81.0-1ubuntu1.16", -1), ("1.0a", "1.0", 1), ("1.0~~", "1.0~", -1),
])
def test_dpkg(a, b, expected):
    assert dpkg_compare(a, b) == expected
    assert dpkg_compare(b, a) == -expected


@pytest.mark.parametrize("a,b,expected", [
    ("1.0-1", "1.0-1", 0), ("1.0-1", "1.0-2", -1), ("1:3.0.7-25.el9_3", "1:3.0.7-24.el9", 1),
    ("3.0.7-25.el9_3", "1:3.0.7-20.el9", -1), ("0:3.0.7-25.el9_3", "3.0.7-25.el9_3", 0), ("1.10-1", "1.9-1", 1),
    ("1.0~rc1-1", "1.0-1", -1), ("1.0^20230101-1", "1.0-1", 1), ("1.0a-1", "1.0-1", 1), ("1.0-1.el9", "1.0-1.el9_2", -1),
    ("2.17-326.el7_9", "2.17-326.el7_9.3", -1), ("5.14.0-362.8.1.el9_3", "5.14.0-362.24.1.el9_3", -1), ("1.0", "1.0-5", 0),
])
def test_rpm(a, b, expected):
    assert rpm_compare(a, b) == expected
    assert rpm_compare(b, a) == -expected
