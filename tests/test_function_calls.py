"""Tests of passing the values of nodes to functions."""

import functools

import pytest

from mne_nodes.backend.function_calls import call_function


def _wrapped(function):
    @functools.wraps(function)
    def wrapper(self, X, **kwargs):
        return function(self, X, **kwargs)

    return wrapper


class Estimator:
    """Estimator whose method is wrapped like those of scikit-learn."""

    @_wrapped
    def transform(self, epochs_data, scale=1):
        """Scale data."""
        return epochs_data * scale


def test_call_function():
    """Values are passed the way the function takes them."""
    assert call_function(Estimator().transform, {"epochs_data": 2, "scale": 3}) == 6

    def function(a, *args, b=0, **kwargs):
        return a, args, b, kwargs

    values = {"b": 1, "args": [2, 3], "a": 4, "kwargs": {"c": 5}}
    assert call_function(function, values) == (4, (2, 3), 1, {"c": 5})
    with pytest.raises(ValueError, match="Set b"):
        call_function(function, {"a": 1, "b": 2, "kwargs": {"b": 3}})
