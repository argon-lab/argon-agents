"""Packaging checks that need no Argon stack."""

from importlib.resources import files


def test_package_ships_py_typed_marker():
    # PEP 561: without this file type checkers ignore the package annotations.
    assert files("argon_agents").joinpath("py.typed").is_file()
