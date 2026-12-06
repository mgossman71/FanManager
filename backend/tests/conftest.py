"""Shared test fixtures."""
import os
from pathlib import Path

import pytest

from fanmanager.hal.simulation.backend import SimulationBackend

FIXTURES = Path(__file__).parent / "fixtures" / "pve4"


@pytest.fixture
def sim_backend():
    return SimulationBackend(FIXTURES)


@pytest.fixture
def fixture_dir():
    return FIXTURES