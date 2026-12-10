import numpy as np
import pytest

from supply_optimizer.data import Case


@pytest.fixture
def small_case():
    """An oracle with demand (2, 4) and production possible only in week 1."""
    return Case(
        demand=np.array([[[2., 4.]]]),
        capacity=np.array([[6., 0.]]),
        hours=np.array([[1.]]),
        production_cost=np.array([[2.]]),
        freight=np.array([[1.]]),
        holding=np.array([1.]),
        penalty=np.array([10.]),
        activation=np.array([[4.]]),
        storage=np.array([10.]),
        initial_stock=np.zeros((1, 1)),
        incumbent=np.array([0]),
    )
